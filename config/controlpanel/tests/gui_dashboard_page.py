#!/usr/bin/env python3
"""Drive Settings > Dashboard (layered headings, region colours, live screenshot preview) under
Xvfb, in the real Settings window with its own app id. Run from ~/.config/controlpanel:

  env -u HYPRLAND_INSTANCE_SIGNATURE -u WAYLAND_DISPLAY GDK_BACKEND=x11 \
      xvfb-run -a -s "-screen 0 1400x900x24" python3 tests/gui_dashboard_page.py [shot.png]

Safe by construction: dashboard.json is a temp copy (DASHBOARD_CONFIG), the task store is a temp
copy (XDG_DATA_HOME, assigned unconditionally: it is already set in this session), backups go to
a temp dir. The preview child (dash_preview.py) makes its own sandbox from those copies. The real
files are compared byte for byte at the end.
"""
import glob
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASKBAR = os.path.join(os.path.dirname(HERE), "taskbar")
REAL_DATA = os.path.join(os.path.expanduser("~/.local/share"), "taskbar")
REAL_CFG = os.path.join(TASKBAR, "dashboard.json")

TMP = tempfile.mkdtemp(prefix="dash-page-gui-")
os.makedirs(os.path.join(TMP, "data", "taskbar"))
for f in glob.glob(os.path.join(REAL_DATA, "*")):
    if os.path.isfile(f):
        shutil.copy2(f, os.path.join(TMP, "data", "taskbar"))
shutil.copy2(REAL_CFG, os.path.join(TMP, "dashboard.json"))
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, "data")
os.environ["DASHBOARD_CONFIG"] = os.path.join(TMP, "dashboard.json")
os.environ["XDG_CACHE_HOME"] = os.path.join(TMP, "cache")
os.environ["GSK_RENDERER"] = "cairo"
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
assert os.environ["XDG_DATA_HOME"].startswith(TMP)


def snapshot_real():
    out = {}
    for p in glob.glob(os.path.join(REAL_DATA, "*")) + [REAL_CFG]:
        if os.path.isfile(p):
            out[p] = (open(p, "rb").read(), os.stat(p).st_mtime_ns)
    return out


BEFORE = snapshot_real()

sys.path.insert(0, HERE)
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
import schema  # noqa: E402,F401  (puts taskbar/ on sys.path)
import dashboard_config as DC  # noqa: E402
assert DC.PATH == os.environ["DASHBOARD_CONFIG"]
import pages_dashboard as PDB  # noqa: E402
import app as A  # noqa: E402

PDB.STOP_AFTER_S = 1
fails = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(cond, secs=5.0):
    end = time.time() + secs
    ctx = GLib.MainContext.default()
    while time.time() < end:
        while ctx.pending():
            ctx.iteration(False)
        if cond():
            return True
        time.sleep(0.02)
    while ctx.pending():
        ctx.iteration(False)
    return cond()


def labels(widget, cls):
    out = []

    def walk(w):
        if isinstance(w, Gtk.Label) and w.has_css_class(cls):
            out.append(w.get_label())
        c = w.get_first_child()
        while c is not None:
            walk(c)
            c = c.get_next_sibling()
    walk(widget)
    return out


def shot(win, path):
    root = win.get_child()
    snap = Gtk.Snapshot()
    # the window paints its own background (window.cp) and snapshot_child leaves it out
    bg = Gdk.RGBA()
    bg.parse("#0f0f0f")
    snap.append_color(bg, Graphene.Rect().init(0, 0, root.get_width(), root.get_height()))
    win.snapshot_child(root, snap)
    node = snap.to_node()
    if node is None:
        return False
    tex = win.get_renderer().render_texture(
        node, Graphene.Rect().init(0, 0, root.get_width(), root.get_height()))
    tex.save_to_png(path)
    return True


app = Gtk.Application(application_id="dev.test.cpdashpage")
assert app.get_application_id() != "dev.controlpanel.Settings"
state = {}


def run(_a):
    win = A.Window(app)
    win.set_default_size(1200, 760)
    win.present()
    state["win"] = win
    GLib.idle_add(test)


def test():
    win = state["win"]
    frame = win.stack.get_child_by_name("Dashboard")
    page = frame.inner_page
    print("structure")
    check("Dashboard page is wrapped in DashboardFrame", isinstance(frame, PDB.DashboardFrame))
    l1 = labels(page, "dash-layer1")
    # tabs (2026-12-13): Personal performance and System health each open with OVERVIEW PAGE
    check("page headings in dashboard order", l1 == ["WHOLE DASHBOARD", "OVERVIEW PAGE",
                                                      "OVERVIEW PAGE", "TASKS & POMODORO PAGE",
                                                      "NOTE GRAPH PAGE"],
          str(l1))
    l2 = labels(page, "dash-layer2")
    check("region headings: left side, then right side", l2 == ["Personal performance",
                                                               "System health"], str(l2))
    for sid, reg in (("dash_text", "whole"), ("show_notes", "personal"), ("show_cpu", "system"),
                     ("show_claude_rings", "claude"), ("show_apps", "apps"),
                     ("dash_graph_recent", "graph")):
        check(f"{sid} row is region-{reg}", page.rows[sid].has_css_class(f"region-{reg}"))
    check("hand-built pages keep their own look",
          not labels(win.stack.get_child_by_name("Sound"), "dash-layer1"))

    print("preview")
    win.stack.set_visible_child_name("Dashboard")
    ok = pump(lambda: frame.cache.get(("overview", "system")) is not None, 40)
    check("first screenshot arrives", ok, frame.preview.status.get_text())
    if not ok:
        return finish()
    res = frame.cache[("overview", "system")]
    check("screenshot file exists", os.path.isfile(res["png"]))
    check("screenshot is 1920x1032", res["size"] == [1920, 1032], str(res["size"]))
    child_pid = frame.proc.proc.pid

    frame.point("show_notes")
    check("pointing at Notes outlines a part", frame.preview._rect("show_notes") is not None)
    check("caption names the row", "Notes" in frame.preview.caption.get_text())
    check("zoom shown for a part", frame.preview.zoom.get_visible())
    frame.point("dash_text")
    check("whole-window setting: no zoom", not frame.preview.zoom.get_visible())

    frame.point("show_claude_week")
    ok = pump(lambda: frame.cache.get(("overview", "claude")) is not None, 20)
    check("pointing at a CLAUDE row renders the CLAUDE view", ok)
    check("CLAUDE part outlined", frame.preview._rect("show_claude_week") is not None)
    check("view buttons follow", frame.preview.view_btns["claude"].get_active())

    frame.point("dash_graph_stale")
    ok = pump(lambda: frame.cache.get(("graph", None)) is not None, 30)
    check("pointing at a Note graph row renders that page", ok)

    print("live changes")
    frame.point("show_cpu")
    pump(lambda: frame.cache.get(("overview", "system")) is not None, 10)
    check("CPU graph outlined while shown", frame.preview._rect("show_cpu") is not None)
    row = page.rows["show_cpu"]
    row.control.set_active(False)
    ok = pump(lambda: DC.load()["show_cpu"] is False, 5)
    check("switch saved to the sandbox dashboard.json", ok)
    ok = pump(lambda: (frame.cache.get(("overview", "system")) or {}).get("bounds", {})
              .get("show_cpu", 1) is None, 20)
    check("re-render shows the CPU graph hidden", ok)
    check("caption says hidden", "Hidden" in frame.preview.caption.get_text())
    row.control.set_active(True)
    pump(lambda: DC.load()["show_cpu"] is True, 5)

    page.rows["dash_text"].control.set_selected(2)            # Large
    ok = pump(lambda: DC.load()["text_size"] == "large", 5)
    check("text size saved", ok)
    ok = pump(lambda: frame.proc.alive() and frame.proc.started_cfg.get("text_size") == "large"
              and frame.cache.get(frame._key()) is not None, 40)
    check("text size restarts the preview and renders again", ok)
    check("old child process gone", pump(lambda: not os.path.exists(f"/proc/{child_pid}"), 5))
    page.rows["dash_text"].control.set_selected(1)
    pump(lambda: DC.load()["text_size"] == "normal", 5)

    print("click to jump")
    pump(lambda: frame.cache.get(frame._key()) is not None, 40)
    frame.want(page="overview", view="system")
    pump(lambda: frame.cache.get(("overview", "system")) is not None, 40)
    r = frame.preview._rect("show_routine")
    if r:
        k = frame.preview.thumb.get_width() / 1920
        frame.preview._clicked(None, 1, (r[0] + r[2] / 2) * k, (r[1] + r[3] / 2) * k)
        check("click on the routine picks its setting", frame.preview.focus_sid == "show_routine")
    else:
        check("routine visible for the click test", False)

    if len(sys.argv) > 1:
        frame.point("show_claude_rings")
        pump(lambda: frame.cache.get(("overview", "claude")) is not None, 20)
        page.reveal("show_claude_rings")
        pump(lambda: False, 1.0)
        check("window screenshot saved", shot(win, sys.argv[1]))
        frame.point("show_focus_charts")
        pump(lambda: frame.cache.get(("overview", "system")) is not None, 20)
        page.reveal("show_focus_charts")
        pump(lambda: False, 1.0)
        shot(win, sys.argv[1].replace(".png", "-2.png"))
        frame.point("dash_autostart")
        page.get_vadjustment().set_value(0)
        pump(lambda: False, 1.0)
        shot(win, sys.argv[1].replace(".png", "-3.png"))

    print("lifecycle")
    pid = frame.proc.proc.pid
    win.stack.set_visible_child_name("Display")
    ok = pump(lambda: not frame.proc.alive(), 3 + PDB.STOP_AFTER_S)
    check("leaving the page stops the preview", ok)
    check("child process gone", pump(lambda: not os.path.exists(f"/proc/{pid}"), 5))
    run_dir = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
    check("its sandbox is removed", pump(lambda: not glob.glob(
        os.path.join(run_dir, f"cp-dash-preview-{pid}-*")), 5))
    return finish()


def finish():
    after = snapshot_real()
    changed = [p for p in BEFORE if after.get(p, (None,))[0] != BEFORE[p][0]]
    check("real task data and dashboard.json unchanged", not changed,
          ", ".join(f"{os.path.basename(p)} (mtime {'moved' if after[p][1] != BEFORE[p][1] else 'same'})"
                    for p in changed))
    state["win"].close()
    app.quit()
    return False


app.connect("activate", run)
app.run([sys.argv[0]])
shutil.rmtree(TMP, ignore_errors=True)
print("\nFAILED: " + ", ".join(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
