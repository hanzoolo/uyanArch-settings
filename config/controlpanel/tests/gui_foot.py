#!/usr/bin/env python3
"""Drive the Terminal page under Xvfb against a temp copy of foot.ini (the live file and
controlpanel/backups/ are never touched). Run from ~/.config/controlpanel:

  env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE GDK_BACKEND=x11 \
      xvfb-run -a -s "-screen 0 1280x900x24" python3 tests/gui_foot.py [screenshot.png]

Edits go through the real widgets (set_value / set_selected / set_active fire the same signals a
user's edit does), then the 600 ms debounce, the backend write and foot --check-config.
"""
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["GSK_RENDERER"] = "cairo"
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import backends as B  # noqa: E402
import design  # noqa: E402
import schema as S  # noqa: E402
from app import Page  # noqa: E402

LIVE = os.path.join(os.path.expanduser("~"), ".config", "foot", "foot.ini")
TMP = tempfile.mkdtemp(prefix="foot-gui-")
INI = os.path.join(TMP, "foot.ini")
shutil.copy(LIVE, INI)
B.BACKUP_ROOT = os.path.join(TMP, "backups")
ORIG = open(INI, encoding="utf-8").read()

sections = dict(S.PAGES)["Terminal"]
for _sec, rows in sections:                       # repoint every backend at the temp copy
    for st in rows:
        for b in (st.backend, getattr(st.backend, "_key", None)):
            if b is not None:
                b.path, b.files = INI, (INI,)

fails = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(cond, secs=4.0):
    end = time.time() + secs
    ctx = GLib.MainContext.default()
    while time.time() < end:
        while ctx.pending():
            ctx.iteration(False)
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def text():
    return open(INI, encoding="utf-8").read()


win = Gtk.Window(title="foot-gui-test", default_width=900, default_height=1150)
win.add_css_class("cp")
prov = Gtk.CssProvider()
design.load(prov, os.path.join(HERE, "style.css"), "settings")
Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                          Gtk.STYLE_PROVIDER_PRIORITY_USER)
page = Page("Terminal", sections)
win.set_child(page)
win.present()
pump(lambda: False, 0.3)

r = page.rows
bad = [sid for sid, row in r.items() if row.st.kind != "button" and not row._ok]
check("all 13 setting rows + 2 buttons load", not bad and len(r) == 15,
      f"unavailable: {bad}, rows: {len(r)}")
check("values match the file", (r["tfont"].value(), r["tsize"].value(), r["talpha"].value(),
                                 r["tpadx"].value(), r["tcursor"].value(), r["tline"].value(),
                                 r["tblink"].value(), r["tscroll"].value())
      == ("JetBrainsMono Nerd Font", 8.0, 75.0, 20.0, "beam", 0.0, False, 10000.0),
      str([row.value() for row in r.values() if row.st.kind != "button"]))

r["tsize"].control.set_value(10.5)
check("size → font=…:size=10.5", pump(lambda: ":size=10.5\n" in text()))
r["talpha"].control.set_value(60)
check("opacity 60 % → alpha=0.6", pump(lambda: " alpha=0.6\n" in text()))
r["tcursor"].control.set_selected([v for v, _ in S.FOOT_CURSORS].index("block"))
check("cursor → style=block", pump(lambda: "\nstyle=block\n" in text()))
r["tblink"].control.set_active(True)
check("blink → yes", pump(lambda: "\nblink=yes\n" in text()))
r["tline"].control.set_value(12)
check("line height 12 uncomments the line", pump(lambda: "\nline-height=12\n" in text()))
check("status says new windows", pump(lambda: "opened from now on" in r["tline"].status.get_text()))
r["tpady"].control.set_value(6)
check("pad → 20x6", pump(lambda: "\npad=20x6\n" in text()))

page._revert(None)
check("Revert restores the file byte-for-byte", pump(lambda: text() == ORIG))
check("widgets re-read after Revert", r["tsize"].value() == 8.0 and r["tcursor"].value() == "beam")
check("live foot.ini untouched", open(LIVE, encoding="utf-8").read() == ORIG)

if len(sys.argv) > 1:
    pump(lambda: False, 0.3)
    paint = Gtk.WidgetPaintable.new(page)
    snap = Gtk.Snapshot()
    paint.snapshot(snap, page.get_width(), page.get_height())
    tex = win.get_native().get_renderer().render_texture(snap.to_node(), None)
    tex.save_to_png(sys.argv[1])
    print("screenshot:", sys.argv[1])

shutil.rmtree(TMP)
print(f"\n{'ALL PASSED' if not fails else 'FAILED: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
