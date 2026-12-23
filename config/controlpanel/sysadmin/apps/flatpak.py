"""Flatpak through libflatpak (read-only here; removal runs the `flatpak` CLI in removal.py).

Two different questions, answered by two different calls, both proven against a scratch
installation with real uninstalls as the control (see dotfiles/controlpanel.md):

  * What will THIS uninstall remove?  preview_uninstall(): a Transaction whose `ready`
    handler returns False. libflatpak resolves the operations, then aborts with
    "Aborted by user" before touching anything.
  * What becomes unused AFTER it?     would_be_unused(): list_unused_refs_with_options()
    with the `exclude-refs` option. `set_include_unused_uninstall_ops()` looks like the
    answer but is not: in testing it did not report a runtime that the control uninstall
    then left unused.
"""
import configparser
import os

try:
    import gi
    gi.require_version("Flatpak", "1.0")
    from gi.repository import Flatpak, GLib
    AVAILABLE = True
except (ImportError, ValueError):
    Flatpak = GLib = None
    AVAILABLE = False


def installations():
    """[(scope, Installation)] for the installations that exist."""
    if not AVAILABLE:
        return []
    res = []
    for scope, make in (("system", Flatpak.Installation.new_system),
                        ("user", Flatpak.Installation.new_user)):
        try:
            res.append((scope, make(None)))
        except GLib.Error:
            pass
    return res


def _inst(scope):
    return dict(installations()).get(scope)


def _meta(ref):
    try:
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        cp.read_string(ref.load_metadata(None).get_data().decode(errors="replace"))
        return cp
    except (GLib.Error, configparser.Error, UnicodeError):
        return None


def installed():
    """Every installed ref, apps and runtimes, as plain dicts."""
    out = []
    for scope, inst in installations():
        try:
            refs = inst.list_installed_refs(None)
        except GLib.Error:
            continue
        for r in refs:
            kind = "app" if r.get_kind() == Flatpak.RefKind.APP else "runtime"
            meta = _meta(r) if kind == "app" else None
            runtime = None
            if meta is not None and meta.has_option("Application", "runtime"):
                runtime = meta.get("Application", "runtime")
            deploy = r.get_deploy_dir()
            try:
                when = int(os.stat(deploy).st_mtime) if deploy else None
            except OSError:
                when = None
            out.append({"ref": r.format_ref(), "id": r.get_name(), "kind": kind, "scope": scope,
                        "branch": r.get_branch(), "arch": r.get_arch(), "origin": r.get_origin(),
                        "size": r.get_installed_size(), "commit": r.get_commit(),
                        "name": r.get_appdata_name(), "summary": r.get_appdata_summary(),
                        "version": r.get_appdata_version(), "runtime": runtime,
                        "deploy": deploy, "deployed_ts": when})
    return out


def unused(scope="system"):
    """Refs unused right now: libflatpak's answer to `flatpak uninstall --unused`."""
    inst = _inst(scope)
    if inst is None:
        return []
    return [r.format_ref() for r in inst.list_unused_refs(None, None)]


def would_be_unused(refs, scope="system"):
    """Refs that would be unused once `refs` are gone, not counting `refs` themselves.
    Read-only: flatpak treats the excluded refs as if they were no longer installed."""
    inst = _inst(scope)
    if inst is None:
        return None
    opts = GLib.Variant("a{sv}", {"exclude-refs": GLib.Variant("as", list(refs))})
    found = inst.list_unused_refs_with_options(None, None, opts, None)
    return sorted(r.format_ref() for r in found if r.format_ref() not in refs)


def preview_uninstall(ref, scope="system"):
    """What uninstalling `ref` would remove (the app and its related refs, such as .Locale).
    Returns dict(ok, refs, error). Nothing is changed: the handler below is the only thing
    `ready` calls, and it always returns False, including when it fails part-way."""
    inst = _inst(scope)
    if inst is None:
        return {"ok": False, "refs": [], "error": f"no {scope} Flatpak installation"}
    ops, fired = [], []

    def ready(tx):
        fired.append(True)
        try:
            ops.extend((o.get_operation_type().value_nick, o.get_ref()) for o in tx.get_operations())
        except Exception:                        # noqa: BLE001 - an empty list fails the check below
            ops.append(("error", ""))
        return False                             # False = abort. Never return True from here.

    try:
        tx = Flatpak.Transaction.new_for_installation(inst, None)
        tx.set_no_interaction(True)
        tx.add_uninstall(ref)
        tx.connect("ready", ready)
        tx.run(None)
    except GLib.Error as e:
        aborted = e.matches(Flatpak.error_quark(), Flatpak.Error.ABORTED)
        if not (aborted and fired):
            return {"ok": False, "refs": [], "error": e.message}
        if any(kind != "uninstall" for kind, _ in ops):
            return {"ok": False, "refs": [], "error": f"unexpected operations: {ops}"}
        return {"ok": True, "refs": [r for _, r in ops], "error": ""}
    # run() returned normally: `ready` did not stop it. Must never happen; say so loudly.
    return {"ok": False, "refs": [], "error": "preview transaction was not aborted"}
