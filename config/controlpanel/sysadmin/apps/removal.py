"""Uninstalling: plan, preview, execute, always as three separate steps.

    plan(rec)              reads only. Says exactly what would happen, or why it cannot.
    fingerprint(plan)      identifies a plan. The confirmation is for THIS fingerprint.
    execute(plan, runner)  re-plans first and refuses if anything changed.

pacman is only ever called as `pacman -R` or `pacman -Rs` on the one target the dry run was
made for. No -d/-dd and no -c appear anywhere in this file. pacman's dependency check and
HoldPkg stay in charge; PROTECTED and the checks here only refuse more.

User data is not touched by any of this. trash_paths() is a separate, separately confirmed call.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading

from .. import _paths, packages
from .._run import env as run_env
from . import flatpak as FP
from . import storage

_NAME = re.compile(r"^[a-zA-Z0-9@._+][a-zA-Z0-9@._+-]*$")
_REF = re.compile(r"^(app|runtime)/[\w.-]+/[\w.-]+/[\w.+-]+$")


class Runner:
    """Runs one fixed argv, streaming output. Tests replace this class; nothing else in this
    module can start a process that changes the system."""

    def __init__(self):
        self.proc = None

    def run(self, argv, on_line=None, extra=None):
        lines = []
        try:
            self.proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         errors="replace", env=dict(run_env(), **(extra or {})),
                                         stdin=subprocess.DEVNULL)
            for ln in self.proc.stdout:
                ln = ln.rstrip()
                lines.append(ln)
                if on_line and ln:
                    on_line(ln)
            return self.proc.wait(), "\n".join(lines)
        except OSError as e:
            return -1, str(e)


def plan(rec, cat=None, running=None):
    """Dispatch on what actually owns the application."""
    via = rec["removable_via"]
    p = {"pacman": _plan_pacman, "flatpak": _plan_flatpak, "trash": _plan_appimage}.get(via)
    res = p(rec, cat) if p else _plan_none(rec)
    if rec.get("running") or running:
        res["concerns"].append(f"{rec['name']} is running. Close it first, or it may misbehave once its "
                               "files are gone.")
    res["fingerprint"] = fingerprint(res)
    return res


def _base(rec, via):
    return {"via": via, "target": rec["pkg"] or rec["ref"] or rec["path"], "name": rec["name"], "id": rec["id"],
            "supported": True, "blocked": [], "removes": [], "keeps": [], "protected": {}, "concerns": [],
            "recover": None, "recover_kind": "exact", "unused_after": [], "scope": rec["scope"],
            "error": ""}


def _plan_none(rec):
    p = _base(rec, None)
    p["supported"] = False
    p["guidance"] = rec["guidance"] or f"Managed by {rec['managed_by'] or 'nothing this app can verify'}."
    p["blocked"].append("No verified way to remove this from here.")
    return p


def _plan_pacman(rec, cat=None):
    name = rec["pkg"]
    p = _base(rec, "pacman")
    if not _NAME.match(name or ""):
        p["blocked"].append(f"invalid package name: {name!r}")
        return p
    idx = packages.index()
    if name not in idx:
        p["blocked"].append(f"{name} is no longer installed")
        return p
    prev = packages.removal_preview(name, with_deps=True)
    held = packages.hold_packages()
    p["versions"] = prev["versions"]
    if not prev["ok"]:
        lines = prev["error"].splitlines()
        more = f"\n…and {len(lines) - 6} more lines" if len(lines) > 6 else ""
        p["blocked"].append("pacman refused the dry run. It says:\n" + "\n".join(lines[:6]) + more)
        if prev["required_by"]:
            p["blocked"].insert(0, "Required by other packages: " + ", ".join(prev["required_by"][:12])
                                + (" …" if len(prev["required_by"]) > 12 else ""))
    removed = set(prev["packages"])
    total = 0
    for n in prev["packages"]:
        info = idx.get(n, {})
        sz = info.get("size_bytes")
        total += sz or 0
        p["removes"].append({"name": n, "version": prev["versions"].get(n), "size": sz, "target": n == name,
                             "explicit": info.get("explicit")})
    p["recover"] = total if prev["ok"] else None
    p["recover_kind"] = "exact" if prev["ok"] else "unknown"
    p["protected"] = dict(prev["protected"])
    for n in removed | {name}:
        if n in held:
            p["protected"][n] = "pacman HoldPkg"
    if p["protected"]:
        p["blocked"].append("Protected: " + ", ".join(f"{k} ({v})" for k, v in sorted(p["protected"].items())))

    seen = set()
    for dep in idx[name]["depends"]:
        for n in packages.satisfiers(dep, check=False)[:1]:
            if n in removed or n in seen:
                continue
            seen.add(n)
            others = [x for x in idx[n]["required_by"] if x not in removed and x != name]
            why = "explicitly installed" if idx[n]["explicit"] else \
                ("also needed by " + ", ".join(others[:3]) + (" …" if len(others) > 3 else "")) if others \
                else "kept by pacman"
            p["keeps"].append({"name": n, "why": why, "size": idx[n]["size_bytes"]})
    p["keeps"].sort(key=lambda k: k["name"])

    if idx[name]["optional_for"]:
        p["concerns"].append("Optional for: " + ", ".join(idx[name]["optional_for"][:8])
                             + ". Those keep working, with less functionality.")
    if rec["source"] != "pacman":
        p["concerns"].append("Not from the official repositories: getting it back means rebuilding it "
                             "(AUR) or finding the original package.")
    if len(removed) > 1:
        p["concerns"].append("Removes dependencies too: take a Timeshift snapshot first if unsure.")
    p["concerns"].append("Edited files under /etc are kept by pacman as .pacsave.")
    return p


def _plan_flatpak(rec, cat=None):
    p = _base(rec, "flatpak")
    ref = rec["ref"]
    if not _REF.match(ref or ""):
        p["blocked"].append(f"invalid Flatpak ref: {ref!r}")
        return p
    if not FP.AVAILABLE:
        p["blocked"].append("libflatpak is not available, so no preview can be made.")
        return p
    prev = FP.preview_uninstall(ref, rec["scope"])
    if not prev["ok"]:
        p["blocked"].append("Flatpak's preview failed: " + prev["error"])
        return p
    sizes = {f["ref"]: f for f in FP.installed()}
    total = 0
    for r in prev["refs"]:
        f = sizes.get(r, {})
        total += f.get("size") or 0
        p["removes"].append({"name": r, "version": f.get("version"), "size": f.get("size"), "target": r == ref,
                             "commit": f.get("commit")})
    p["recover"] = total
    try:
        for r in FP.would_be_unused(prev["refs"], rec["scope"]) or []:
            f = sizes.get(r, {})
            p["unused_after"].append({"name": r, "size": f.get("size"), "commit": f.get("commit")})
    except Exception as e:                       # noqa: BLE001 - only the optional extra is lost
        p["concerns"].append(f"Could not work out which runtimes would become unused: {e}")
    if rec["runtime"]:
        users = [r["name"] for r in (cat.records if cat else []) if r["runtime"] == rec["runtime"]
                 and r["id"] != rec["id"]]
        if users:
            p["keeps"].append({"name": "runtime/" + rec["runtime"], "why": "also used by " + ", ".join(users),
                               "size": None})
    p["concerns"].append("~/.var/app data is not removed by this step; review it separately.")
    return p


def _plan_appimage(rec, cat=None):
    from . import others
    p = _base(rec, "trash")
    path = rec["path"]
    if not path or not others.appimage_type(path):
        p["blocked"].append("This file is no longer a recognisable AppImage.")
        return p
    ok, why = storage.safe_leftover(path)
    if not ok:
        p["blocked"].append(f"Cannot be moved to the Trash from here: {why}")
    home_apps = os.path.join(_paths.data_home(), "applications")
    try:
        size = os.stat(path).st_size
    except OSError:
        size = None
    p["removes"].append({"name": path, "version": rec["version"], "size": size, "target": True})
    for x in rec["launchers"]:
        if x["path"].startswith(home_apps):
            p["removes"].append({"name": x["path"], "version": None, "size": None, "target": False})
    p["recover"] = size
    p["concerns"].append("Moved to the Trash, so the space comes back only when the Trash is emptied.")
    return p


def fingerprint(p):
    """Everything that makes this plan this plan. Versions and commits are part of it, so a
    package upgraded between preview and confirmation counts as a different plan."""
    core = {"via": p["via"], "target": p["target"], "scope": p.get("scope"),
            "removes": sorted((r["name"], r.get("version"), r.get("commit")) for r in p["removes"]),
            "unused": sorted(u["name"] for u in p["unused_after"]),
            "blocked": sorted(p["blocked"]), "protected": sorted(p["protected"])}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()


def result(status, message, **kw):
    return {"status": status, "message": message, **kw}


_exec_lock = threading.Lock()


def _classify_auth(rc):
    if rc == 126:
        return result("cancelled", "Authentication was cancelled. Nothing was removed.")
    if rc == 127:
        return result("denied", "Not authorised. Nothing was removed.")
    return None


def execute(confirmed, rec, cat=None, runner=None, on_line=None, remove_unused=False, snapshot=False):
    """Run a confirmed plan. Returns a result: status is one of ok / changed / blocked / locked /
    cancelled / denied / failed / partial. Nothing below runs unless the fresh plan matches."""
    if not _exec_lock.acquire(blocking=False):
        return result("blocked", "Another removal is already running.")
    try:
        return _execute(confirmed, rec, cat, runner or Runner(), on_line, remove_unused, snapshot)
    finally:
        _exec_lock.release()


def _execute(confirmed, rec, cat, runner, on_line, remove_unused, snapshot):
    say = on_line or (lambda _s: None)
    if not confirmed.get("supported"):
        return result("blocked", "This application has no verified removal path.")
    say("Checking the plan again…")
    fresh = plan(rec, cat)
    if fresh["fingerprint"] != confirmed["fingerprint"]:
        return result("changed", "The system changed since you confirmed this plan, so nothing was removed. "
                                 "Review the new plan.", plan=fresh)
    if fresh["blocked"]:
        return result("blocked", "\n".join(fresh["blocked"]))

    if fresh["via"] == "pacman":
        if packages.db_locked():
            return result("locked", "Another package operation is running (pacman's database is locked). "
                                    "Nothing was removed.")
        if snapshot:
            r = _snapshot(fresh, runner, say)
            if r:
                return r
        argv = ["pkexec", "pacman", "-Rs", "--noconfirm", "--", fresh["target"]]
        return _finish_pacman(rec, runner.run(argv, say))

    if fresh["via"] == "flatpak":
        scope = f"--{fresh['scope'] or 'system'}"
        # -y only. --noninteractive would also stop polkit asking for the password, and
        # uninstalling from the system installation needs it (auth_admin_keep).
        argv = ["flatpak", "uninstall", scope, "-y", fresh["target"]]
        rc, out = runner.run(argv, say)
        if rc != 0:
            return result("failed", _tail(out) or f"flatpak exited with {rc}", output=out)
        if remove_unused and fresh["unused_after"]:
            # Re-read rather than trust the plan: only what really is unused now, and was shown.
            shown = {u["name"] for u in fresh["unused_after"]}
            now = [r for r in FP.unused(fresh["scope"]) if r in shown] if FP.AVAILABLE else []
            if now:
                rc, out2 = runner.run(["flatpak", "uninstall", scope, "-y"] + now, say)
                if rc != 0:
                    return result("partial", f"{rec['name']} was removed, but its unused runtimes were not: "
                                             + (_tail(out2) or f"exit {rc}"), output=out2)
        return result("ok", f"{rec['name']} was removed.")

    if fresh["via"] == "trash":
        paths = [r["name"] for r in fresh["removes"]]
        done = trash_paths(paths, runner, say, base_check=False)
        bad = [d for d in done if not d["ok"]]
        if bad:
            return result("partial" if len(bad) < len(done) else "failed",
                          "; ".join(f"{d['path']}: {d['error']}" for d in bad), items=done)
        return result("ok", f"{rec['name']} was moved to the Trash.", items=done)
    return result("blocked", "Unknown removal method.")


def _snapshot(p, runner, say):
    say("Creating a Timeshift snapshot…")
    rc, out = runner.run(["pkexec", "timeshift", "--create", "--comments", f"Before removing {p['target']}",
                          "--scripted"], say)
    auth = _classify_auth(rc)
    if auth:
        auth["message"] = "Snapshot cancelled. Nothing was removed."
        return auth
    if rc != 0:
        return result("failed", "The snapshot failed, so nothing was removed: " + (_tail(out) or f"exit {rc}"))
    return None


def _finish_pacman(rec, res):
    rc, out = res
    packages.invalidate()
    auth = _classify_auth(rc)
    if auth:
        return auth
    if rc != 0:
        msg = _tail(out) or f"pacman exited with {rc}"
        if "unable to lock database" in out:
            return result("locked", "pacman's database is locked. Nothing was removed.", output=out)
        return result("failed", msg, output=out)
    if rec["pkg"] in packages.index():           # exit 0 is not proof
        return result("failed", "pacman reported success, but the package is still installed.", output=out)
    return result("ok", f"{rec['name']} was removed.", output=out)


def _tail(out):
    ls = [x for x in (out or "").splitlines() if x.strip()]
    return ls[-1] if ls else ""


def trash_paths(paths, runner=None, on_line=None, base_check=True):
    """Move each path to the Trash with `gio trash`, recoverably. Every path is re-validated
    here, whatever was shown earlier. One failure does not stop the others."""
    runner = runner or Runner()
    done = []
    gio = shutil.which("gio")
    for path in paths:
        if base_check:
            ok, why = storage.safe_leftover(path)
            if not ok:
                done.append({"path": path, "ok": False, "error": why})
                continue
        if not gio:
            done.append({"path": path, "ok": False, "error": "gio is not installed"})
            continue
        if on_line:
            on_line(f"Moving to Trash: {path}")
        rc, out = runner.run([gio, "trash", "--", path])
        if rc != 0:
            done.append({"path": path, "ok": False, "error": _tail(out) or f"gio exited with {rc}"})
        elif os.path.lexists(path):
            done.append({"path": path, "ok": False, "error": "still present after gio trash"})
        else:
            done.append({"path": path, "ok": True, "error": ""})
    storage.forget_measurements()
    return done
