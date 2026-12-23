"""systemd units, system and user. Read via `systemctl show` (machine-readable properties)
rather than scraping the pretty `status` output."""
import os
import re

from ._run import run


def _sc(user):
    return ["systemctl", "--user"] if user else ["systemctl"]


def list_services(user=False):
    """Installed service units with active state, enabled state and description."""
    rc, out, _ = run(_sc(user) + ["list-units", "--type=service", "--all", "--no-legend",
                                  "--plain", "--no-pager"])
    units = {}
    for ln in out.splitlines():
        parts = ln.split(None, 4)
        if len(parts) >= 4 and parts[0].endswith(".service"):
            units[parts[0]] = {"unit": parts[0], "load": parts[1], "active": parts[2],
                               "sub": parts[3], "desc": parts[4] if len(parts) > 4 else ""}
    rc, out, _ = run(_sc(user) + ["list-unit-files", "--type=service", "--no-legend",
                                  "--plain", "--no-pager"])
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[0].endswith(".service") and "@." not in parts[0]:
            u = units.setdefault(parts[0], {"unit": parts[0], "load": "not-loaded",
                                            "active": "inactive", "sub": "dead", "desc": ""})
            u["enabled"] = parts[1]
    for u in units.values():
        u.setdefault("enabled", "n/a")
        u["user"] = user
    return sorted(units.values(), key=lambda u: u["unit"])


_PROPS = ("Id,Description,LoadState,ActiveState,SubState,UnitFileState,FragmentPath,"
          "MainPID,MemoryCurrent,WantedBy,Wants,Requires,After,ExecStart,TriggeredBy,"
          "Documentation,ActiveEnterTimestamp").split(",")


def explain(unit, user=False):
    """Everything needed to judge an unfamiliar unit BEFORE acting on it: what it is,
    which package shipped its file (or 'no package owns it'), what starts it, last log."""
    rc, out, _ = run(_sc(user) + ["show", unit, "-p", ",".join(_PROPS)])
    d = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
    frag = d.get("FragmentPath", "")
    pkg = None
    if frag:
        rc2, o2, _ = run(["pacman", "-Qqo", frag])
        pkg = o2.strip() if rc2 == 0 else None
    rc3, log, _ = run(_sc(user) + ["status", unit, "--no-pager", "-n", "6", "-l"])
    d["package"] = pkg
    d["owned"] = bool(pkg)
    d["recent_log"] = log.strip()
    d["user"] = user
    return d


def failed():
    return {"system": [u["unit"] for u in list_services(False) if u["active"] == "failed"],
            "user": [u["unit"] for u in list_services(True) if u["active"] == "failed"]}
