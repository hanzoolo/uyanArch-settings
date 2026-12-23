#!/usr/bin/env python3
"""Night light popover (hypr/panels/night.py) under Xvfb, sandboxed like tests/gui_night.py. Run from
~/.config/controlpanel:

  xvfb-run -a -s "-screen 0 1400x900x24" env GDK_BACKEND=x11 python3 tests/gui_night_popover.py [png]
"""
import json
import os
import subprocess
import sys
import tempfile
import time

CP = os.path.expanduser("~/.config/controlpanel")
PANELS = os.path.expanduser("~/.config/hypr/panels")
TMP = tempfile.mkdtemp(prefix="nl-pop-")
os.environ["NIGHTLIGHT_STATE"] = os.path.join(TMP, "state.json")
sys.path.insert(0, CP)
from tests.test_nightlight import STUBS, REAL_STATE, md5  # noqa: E402

os.makedirs(os.path.join(TMP, "bin"))
for name, body in STUBS.items():
    p = os.path.join(TMP, "bin", name)
    open(p, "w").write(body)
    os.chmod(p, 0o755)
REAL_ENV = dict(os.environ)
REAL_K = subprocess.run(["/usr/bin/hyprctl", "hyprsunset", "temperature"], capture_output=True,
                        text=True, env=REAL_ENV).stdout.strip()
REAL_MD5 = md5(REAL_STATE)
os.makedirs(os.path.join(TMP, "run", "hypr", "x"))
os.environ.update(SB=TMP, PATH=f"{TMP}/bin:" + os.environ["PATH"],
                  XDG_RUNTIME_DIR=os.path.join(TMP, "run"), HYPRLAND_INSTANCE_SIGNATURE="x",
                  GSK_RENDERER="cairo")
os.environ.pop("WAYLAND_DISPLAY", None)
sys.path.insert(0, PANELS)

import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402
import _panel  # noqa: E402
_panel._HAVE_LS = False
import night  # noqa: E402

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
        time.sleep(0.01)
    while ctx.pending():
        ctx.iteration(False)
    return cond()


def sun(key):
    try:
        return open(os.path.join(TMP, "sun", key)).read().strip()
    except OSError:
        return None


def saved():
    try:
        return json.load(open(os.path.join(TMP, "state.json")))
    except (OSError, ValueError):
        return {}


Gtk.init()
p = night.NightPanel()
p._build()
check("first load renders", pump(lambda: p.ui is not None and p.state_lbl.get_text(), 5))
check("off at first, Strong 3500 K",
      p.state_lbl.get_text().startswith("Off") and p.k_lbl.get_text() == "3500 K",
      f"{p.state_lbl.get_text()} / {p.k_lbl.get_text()}")

# a fast drag 5000 -> 3000 in 100 K steps, 10 ms apart: the last value must win
for k in range(5000, 2900, -100):
    p.k_scale.set_value(k)
    pump(secs=0.01)
check("drag ends on the last value", pump(lambda: sun("temperature") == "3000"
                                          and saved().get("warm_k") == 3000, 4),
      f"{sun('temperature')} {saved()}")
calls = [c for c in open(os.path.join(TMP, "calls")).read().splitlines() if "temperature 3" in c
         or "temperature 4" in c]
check("throttled (fewer calls than steps)", 0 < len(calls) < 21, str(len(calls)))
check("moving warmth turned it on", pump(lambda: p.toggle.widget.get_active(), 3))
check("state line follows", pump(lambda: p.state_lbl.get_text().startswith("On · 3000 K"), 3),
      p.state_lbl.get_text())

p.chips["medium"][0].emit("clicked")
check("preset Medium", pump(lambda: sun("temperature") == "4500", 3))
check("Medium chip bold", "<b>" in (p.chips["medium"][0].get_child().get_label() or ""))
p.dim_scale.set_value(80)
check("dim follows", pump(lambda: sun("gamma") == "80", 3))
pump(secs=1.7)            # past TOUCH_HOLD
p.toggle.widget.emit("state-set", False)
check("toggle off", pump(lambda: sun("identity") == "true" and sun("gamma") == "100", 4))
check("state line says off", pump(lambda: p.state_lbl.get_text().startswith("Off · turns on at 4500 K, 80 %"), 3),
      p.state_lbl.get_text())
check("schedule line", "No schedule" in p.sched_lbl.get_text())

if len(sys.argv) > 1:
    win = p.win
    win.set_default_size(400, 560)
    pump(secs=0.6)
    root = win.get_child()
    snap = Gtk.Snapshot()
    bg = Gdk.RGBA()
    bg.parse("#202020")
    w, h = root.get_width(), root.get_height()
    snap.append_color(bg, Graphene.Rect().init(0, 0, w, h))
    win.snapshot_child(root, snap)
    win.get_renderer().render_texture(snap.to_node(), Graphene.Rect().init(0, 0, w, h)).save_to_png(sys.argv[1])

check("real state.json untouched", md5(REAL_STATE) == REAL_MD5)
now_k = subprocess.run(["/usr/bin/hyprctl", "hyprsunset", "temperature"], capture_output=True,
                       text=True, env=REAL_ENV).stdout.strip()
check("real hyprsunset untouched", now_k == REAL_K, f"{REAL_K} -> {now_k}")
print("FAILED: " + ", ".join(fails) if fails else "all ok")
sys.exit(1 if fails else 0)
