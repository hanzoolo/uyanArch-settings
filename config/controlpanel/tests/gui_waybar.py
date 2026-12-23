#!/usr/bin/env python3
"""Settings > Waybar (look engine page) in the real Settings window under Xvfb. Run from
~/.config/controlpanel:

  xvfb-run -a -s "-screen 0 1400x900x24" env GDK_BACKEND=x11 python3 tests/gui_waybar.py [dir]

Sandboxed: WAYBAR_LOOK_STATE / WAYBAR_LOOK_DIR point bar-look.py at a temp copy of the state and
a temp output dir, and WAYBAR_LOOK_NO_RESTART stops it restarting Waybar -- so the one row write
this test makes (through the real Command backend) never touches the live bar. The live state,
look.jsonc and look.css are compared byte for byte at the end. With [dir], screenshots land there.
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["GSK_RENDERER"] = "cairo"
TMP = tempfile.mkdtemp(prefix="cp-waybar-")
LIVE_STATE = os.path.expanduser("~/.local/state/waybar-look/state.json")
SANDBOX_STATE = os.path.join(TMP, "state.json")
if os.path.isfile(LIVE_STATE):
    shutil.copy(LIVE_STATE, SANDBOX_STATE)
os.environ["WAYBAR_LOOK_STATE"] = SANDBOX_STATE
os.environ["WAYBAR_LOOK_DIR"] = TMP
os.environ["WAYBAR_LOOK_NO_RESTART"] = "1"
os.environ["XDG_CACHE_HOME"] = os.path.join(TMP, "cache")
OUT = sys.argv[1] if len(sys.argv) > 1 else None

WATCH = [LIVE_STATE] + [os.path.expanduser(f"~/.config/waybar/{f}")
                        for f in ("look.jsonc", "look.css", "config.jsonc", "style.css")]
BEFORE = {p: open(p, "rb").read() for p in WATCH if os.path.isfile(p)}

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
import layers as L  # noqa: E402
import schema as S  # noqa: E402
import app as A  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(cond=lambda: False, secs=0.5):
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


def shot(win, path):
    root = win.get_child()
    snap = Gtk.Snapshot()
    bg = Gdk.RGBA()
    bg.parse("#0f0f0f")
    snap.append_color(bg, Graphene.Rect().init(0, 0, root.get_width(), root.get_height()))
    win.snapshot_child(root, snap)
    node = snap.to_node()
    if node is not None:
        win.get_renderer().render_texture(
            node, Graphene.Rect().init(0, 0, root.get_width(), root.get_height())).save_to_png(path)


app = Gtk.Application(application_id="dev.test.cpwaybar")
state = {}


def run(_a):
    win = A.Window(app)
    win.set_default_size(1200, 760)
    win.present()
    state["win"] = win
    GLib.idle_add(test)


def test():
    win = state["win"]
    fr = win.stack.get_child_by_name("Waybar")
    check("Waybar page exists, wrapped in a PreviewFrame", isinstance(fr, L.PreviewFrame))
    win.stack.set_visible_child_name("Waybar")
    pv = fr.preview
    check("preview starts and its read arrives", pump(lambda: pv.ready, 6))
    pump(secs=0.4)
    rows = fr.page.rows
    check("rows loaded from bar-look.py (none disabled)",
          all(r.control.get_sensitive() for r in rows.values()),
          str([s for s, r in rows.items() if not r.control.get_sensitive()]))
    check("look row shows the state", rows["wb_look"].value() in ("pill", "islands", "classic"))
    errors = []
    for sid in rows:
        fr.point(sid)
        pump(secs=0.06)
        if "error" in pv.status.get_text().lower():
            errors.append(f"{sid}: {pv.status.get_text()}")
        if not pv.caption.get_text().strip():
            errors.append(f"{sid}: empty caption")
    check("pointing at every row draws without errors", not errors, "; ".join(errors[:3]))

    # live values through the preview only (nothing written)
    for look, word in (("islands", "island"), ("classic", "strip"), ("pill", "pill")):
        fr.point("wb_look")
        pv.update(dict(pv.values, wb_look=look))
        pump(secs=0.1)
        check(f"look '{look}' follows the value", word in pv.caption.get_text().lower(),
              pv.caption.get_text())
        if OUT:
            shot(win, os.path.join(OUT, f"waybar-{look}.png"))
    fr.point("wb_icon")
    pv.update(dict(pv.values, wb_icon=36.0, wb_height=38.0))
    check("an oversized ring is capped to fit", "capped" in pv.caption.get_text(),
          pv.caption.get_text())
    fr.point("wb_show_fan")
    pv.update(dict(pv.values, wb_show_fan=False))
    check("hiding an item shows in the caption", "hidden" in pv.caption.get_text())
    if OUT:
        fr.point("wb_spacing")
        pump(secs=0.3)
        shot(win, os.path.join(OUT, "waybar-spacing.png"))

    # one real write through the Command backend, into the SANDBOX
    S.find("wb_look").backend.set("classic")
    S.find("wb_size").backend.set("large")
    got = json.load(open(SANDBOX_STATE))
    check("a row write lands in the sandbox state", got["look"] == "classic"
          and got["height"] == 54, str(got)[:120])
    check("…and generates the sandbox look files",
          os.path.isfile(os.path.join(TMP, "look.jsonc"))
          and "bar-l" in open(os.path.join(TMP, "look.jsonc")).read())
    check("preset on_change fills the four numbers",
          S.find("wb_size").on_change("small", {}) ==
          {"wb_height": 38, "wb_font": 13, "wb_icon": 20, "wb_spacing": 12})
    check("editing a number reports Custom",
          S.find("wb_height").on_change(50, {"wb_size": "medium", "wb_height": 46, "wb_font": 14,
                                             "wb_icon": 24, "wb_spacing": 20}) ==
          {"wb_size": "custom"})

    win.stack.set_visible_child_name("Sound")
    pump(secs=0.3)
    check("leaving the page stops the preview", not pv.running)
    changed = [p for p, b in BEFORE.items() if open(p, "rb").read() != b]
    check("live state / look files untouched", not changed, str(changed))
    app.quit()
    return False


app.connect("activate", run)
app.run([])
shutil.rmtree(TMP, ignore_errors=True)
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
