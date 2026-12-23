#!/usr/bin/env python3
"""Drive the Display page's refresh-rate widget under Xvfb against a stub `monitor-rate`
(so no real monitor is touched). Run from ~/.config/controlpanel:

  env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE GDK_BACKEND=x11 \
      xvfb-run -a -s "-screen 0 1280x800x24" python3 tests/gui_refresh.py [screenshot.png]

Clicks are simulated by calling the same handlers the buttons use; dropdown choices by
set_selected(), which fires the same notify::selected a user's pick does.
"""
import json
import os
import stat
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="refresh-gui-")
STATE, LOG, FAIL = (os.path.join(TMP, n) for n in ("state.json", "log", "fail"))

STUB = f"""#!/usr/bin/env bash
# stub monitor-rate: state in {STATE}, calls logged to {LOG}
if [[ "$1" == --list ]]; then
  [[ -e "{FAIL}.list" ]] && {{ echo "hyprctl is not running" >&2; exit 1; }}
  cat "{STATE}"; exit 0
fi
echo "$*" >> "{LOG}"
[[ -e "{FAIL}" ]] && {{ echo "stub: mode rejected" >&2; exit 1; }}
args=("$@"); [[ "$1" == --try ]] && args=("${{args[@]:1}}")     # args: --monitor NAME HZ
jq -c --arg n "${{args[1]}}" --argjson hz "${{args[2]}}" 'map(if .name == $n then .current = $hz else . end)' "{STATE}" > "{STATE}.new" \\
  && mv "{STATE}.new" "{STATE}"
"""
STUB_PATH = os.path.join(TMP, "monitor-rate")
with open(STUB_PATH, "w") as f:
    f.write(STUB)
os.chmod(STUB_PATH, os.stat(STUB_PATH).st_mode | stat.S_IXUSR)
os.environ.update(CP_MONITOR_RATE=STUB_PATH, GSK_RENDERER="cairo")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import pages_display as PD  # noqa: E402

PD.KEEP_SECS = 2
PD.POLL_MS = 400

MONS = [{"name": "eDP-1", "description": "LG Display 0x061E", "current": 60, "mirror": False,
         "rates": [60, 144]},
        {"name": "HDMI-A-1", "description": "Media4 Inc N2455 Pro 0000000000000", "current": 60,
         "mirror": False, "rates": [50, 60, 75, 100]}]


def save(mons):
    with open(STATE, "w") as f:
        json.dump(mons, f)


def calls():
    try:
        with open(LOG) as f:
            return f.read().splitlines()
    except FileNotFoundError:
        return []


def pump(cond=lambda: False, secs=6.0):
    end = time.time() + secs
    ctx = GLib.MainContext.default()
    while time.time() < end:
        while ctx.iteration(False):
            pass
        if cond():
            return True
        time.sleep(0.01)
    return cond()


fails = []


def check(label, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + label + (f"  [{extra}]" if (extra and not ok) else ""))
    if not ok:
        fails.append(label)


def dd_label(row):
    return row["dd"].get_selected_item().get_string()


save(MONS)
css = Gtk.CssProvider()
css.load_from_path(os.path.join(HERE, "style.css"))
Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
dark = Gtk.CssProvider()    # the real window is dark; without this the panel's white-on-dark CSS vanishes
dark.load_from_string(".cp { background: #1a1b26; padding: 12px; }")
Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), dark, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
win = Gtk.Window(default_width=760, default_height=520)
frame = Gtk.Box()
frame.add_css_class("cp")
w = PD.RefreshRates(page=None)
frame.append(w)
win.set_child(frame)
win.present()

check("two monitor rows appear after mapping", pump(lambda: len(w._rows) == 2))
check("no apply call from construction / loading", calls() == [], str(calls()))
r_int, r_ext = w._rows
check("eDP-1 shows 60 Hz", dd_label(r_int) == "60 Hz", dd_label(r_int))
check("HDMI shows 60 Hz of 50/60/75/100", dd_label(r_ext) == "60 Hz" and r_ext["m"]["rates"] == [50, 60, 75, 100])
check("dropdowns enabled", r_int["dd"].get_sensitive() and r_ext["dd"].get_sensitive())
check("labels", PD.title_for("eDP-1") == "Laptop screen (eDP-1)")

# --- change + Keep
r_int["dd"].set_selected(1)
check("change applies 144 once", pump(lambda: calls() == ["--try --monitor eDP-1 144"]), str(calls()))
check("confirm strip shown", pump(lambda: w.strip.get_visible()))
check("all dropdowns locked while confirming", not r_int["dd"].get_sensitive() and not r_ext["dd"].get_sensitive())
w._on_keep(None)
check("Keep hides strip, unlocks, says ok",
      pump(lambda: not w.strip.get_visible() and r_ext["dd"].get_sensitive() and w.status.get_text().startswith("✓")),
      w.status.get_text())
pump(lambda: False, 0.6)
check("Keep saves with one more call and never reverts", pump(lambda: calls() == ["--try --monitor eDP-1 144", "--monitor eDP-1 144"]), str(calls()))
check("poll re-read shows 144", pump(lambda: len(w._rows) == 2 and dd_label(w._rows[0]) == "144 Hz"))
r_int, r_ext = w._rows

# --- Keep whose save fails: say so, don't pretend it is saved
r_ext["dd"].set_selected(2)
check("change pending before failing save", pump(lambda: w._pending is not None))
open(FAIL, "w").close()
w._on_keep(None)
check("failed save is reported", pump(lambda: w.status.get_text().startswith("✗") and "could not be saved" in w.status.get_text()), w.status.get_text())
check("failed save still clears pending + strip", w._pending is None and not w.strip.get_visible())
os.remove(FAIL)
w._building = False
pump(lambda: False, 0.1)
# put HDMI back on 60 (applied for real through the stub) for the next scenarios
import subprocess
subprocess.run([STUB_PATH, "--monitor", "HDMI-A-1", "60"], check=True)
w._last = None
check("poll shows HDMI back at 60", pump(lambda: len(w._rows) == 2 and dd_label(w._rows[1]) == "60 Hz"))
r_int, r_ext = w._rows
open(LOG, "w").close()

# --- change, ignore -> times out and reverts
r_ext["dd"].set_selected(3)
check("HDMI 100 applied", pump(lambda: calls()[-1:] == ["--try --monitor HDMI-A-1 100"]), str(calls()))
check("auto-revert after KEEP_SECS",
      pump(lambda: calls()[-1:] == ["--try --monitor HDMI-A-1 60"], 6), str(calls()))
check("revert restores dropdown, hides strip, unlocks",
      pump(lambda: not w.strip.get_visible() and dd_label(r_ext) == "60 Hz" and r_ext["dd"].get_sensitive()),
      f"{dd_label(r_ext)} strip={w.strip.get_visible()}")
check("revert status says so", "Went back to 60 Hz" in w.status.get_text(), w.status.get_text())

# --- explicit Revert button
r_ext["dd"].set_selected(2)
pump(lambda: w._pending is not None)
w.revert_btn.emit("clicked")
check("Revert button restores", pump(lambda: calls()[-1:] == ["--try --monitor HDMI-A-1 60"] and w._pending is None), str(calls()))
check("dropdown back on 60", dd_label(r_ext) == "60 Hz")

# --- failure: reset dropdown, show error, no confirmation strip
open(FAIL, "w").close()
n = len(calls())
r_ext["dd"].set_selected(2)
check("failed apply shows error", pump(lambda: w.status.get_text().startswith("✗") and "rejected" in w.status.get_text()), w.status.get_text())
check("failed apply resets dropdown, no strip, unlocked",
      dd_label(r_ext) == "60 Hz" and not w.strip.get_visible() and r_ext["dd"].get_sensitive())
check("failed apply made one call and no revert", len(calls()) == n + 1, str(calls()[n:]))
os.remove(FAIL)

# --- leaving the page with an unconfirmed change reverts it (synchronously)
r_ext["dd"].set_selected(2)        # 75 Hz
check("change pending before leaving the page", pump(lambda: w._pending is not None))
n = len(calls())
frame.set_visible(False)           # unmaps the widget, like switching sidebar pages / closing
pump(lambda: False, 0.2)
check("unmap reverts the unconfirmed change", calls()[n:] == ["--try --monitor HDMI-A-1 60"], str(calls()[n:]))
check("unmap clears pending + strip", w._pending is None and not w.strip.get_visible())
frame.set_visible(True)
pump(lambda: len(w._rows) == 2)
r_int, r_ext = w._rows

# --- mirroring / single-rate / monitor set change picked up by the poll
mons = json.loads(json.dumps(MONS))
mons[0]["current"] = 144
mons[1]["mirror"] = True
save(mons)
check("mirrored monitor row is locked",
      pump(lambda: len(w._rows) == 2 and not w._rows[1]["dd"].get_sensitive() and w._rows[0]["dd"].get_sensitive()))
save([mons[0]])
check("unplugged monitor row disappears", pump(lambda: len(w._rows) == 1))
save([dict(MONS[0], rates=[60])])
check("single-rate monitor is locked", pump(lambda: len(w._rows) == 1 and not w._rows[0]["dd"].get_sensitive()))
save([])
check("no monitors message", pump(lambda: len(w._rows) == 0 and w.list.get_first_child() is not None))

# --- script failing / garbage output
open(FAIL + ".list", "w").close()
check("--list failure shows 'unavailable'", pump(lambda: any(
    isinstance(c, Gtk.Label) and c.get_text().startswith("unavailable")
    for c in [w.list.get_first_child()] if c)), "")
os.remove(FAIL + ".list")
save(MONS)
check("recovers when the script works again", pump(lambda: len(w._rows) == 2))

# --- timers are cleaned up when unmapped
frame.set_visible(False)
pump(lambda: False, 0.1)
check("poll timer cancelled on unmap", w._poll == 0 and w._tick == 0)

if len(sys.argv) > 1:
    frame.set_visible(True)
    pump(lambda: len(w._rows) == 2)
    pump(lambda: False, 0.3)
    paint = Gtk.WidgetPaintable.new(frame)
    snap = Gtk.Snapshot()
    paint.snapshot(snap, frame.get_width(), frame.get_height())
    node = snap.to_node()
    tex = win.get_native().get_renderer().render_texture(node, None)
    tex.save_to_png(sys.argv[1])
    print("screenshot:", sys.argv[1])

print(f"\n{'ALL PASSED' if not fails else 'FAILED: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
