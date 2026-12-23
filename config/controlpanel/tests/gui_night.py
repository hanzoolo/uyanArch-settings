#!/usr/bin/env python3
"""Settings > Night light in the real Settings window under Xvfb. Run from ~/.config/controlpanel:

  xvfb-run -a -s "-screen 0 1400x900x24" env GDK_BACKEND=x11 python3 tests/gui_night.py [dir]

Sandboxed: the REAL waybar/scripts/nightlight.sh runs, but with the stubs from
tests/test_nightlight.py first on PATH (a fake hyprsunset kept in files; `hyprctl` passes
everything else through to the real one, read-only), NIGHTLIGHT_STATE in a temp dir and
XDG_RUNTIME_DIR in a temp dir (watcher pid/lock). WAYLAND_DISPLAY is unset, so no screen is
grabbed (the wallpaper stands in). At the end: the real state.json is byte-identical and the real
hyprsunset still shows what it showed before. With [dir], screenshots land there.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="cp-night-")
os.environ["NIGHTLIGHT_STATE"] = os.path.join(TMP, "state.json")   # before nightlight_model loads
from tests.test_nightlight import STUBS, REAL_STATE, md5  # noqa: E402

os.makedirs(os.path.join(TMP, "bin"))
for name, body in STUBS.items():
    if name == "hyprctl":                       # everything but hyprsunset -> the real one
        body = body.replace('[ "$1" = hyprsunset ] || exit 0',
                            '[ "$1" = version ] && exit 0  # the sandboxed runtime dir has no '
                            'Hyprland socket\n[ "$1" = hyprsunset ] || exec /usr/bin/hyprctl "$@"')
    p = os.path.join(TMP, "bin", name)
    with open(p, "w") as fh:
        fh.write(body)
    os.chmod(p, 0o755)
SIG = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "test-sig")
os.makedirs(os.path.join(TMP, "run", "hypr", SIG))
REAL_ENV = dict(os.environ)                   # the real session (runtime dir = real sockets)
REAL_K = subprocess.run(["/usr/bin/hyprctl", "hyprsunset", "temperature"], capture_output=True,
                        text=True, env=REAL_ENV).stdout.strip()
REAL_MD5 = md5(REAL_STATE)
os.environ.update(SB=TMP, PATH=f"{TMP}/bin:" + os.environ["PATH"],
                  NIGHTLIGHT_STATE=os.path.join(TMP, "state.json"),
                  XDG_RUNTIME_DIR=os.path.join(TMP, "run"), XDG_CACHE_HOME=os.path.join(TMP, "cache"),
                  GSK_RENDERER="cairo")
os.environ.pop("WAYLAND_DISPLAY", None)
OUT = sys.argv[1] if len(sys.argv) > 1 else None

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
import layers as L  # noqa: E402
import nightlight_model as NL  # noqa: E402
import schema as S  # noqa: E402
import app as A  # noqa: E402

assert NL.STATE.startswith(TMP), NL.STATE
if OUT:   # screenshots: the preview's still taken for real (read-only, in memory), as in normal use
    import preview_data as D  # noqa: E402

    def _grim(geometry=None, output=None, scale=None):
        cmd = ["grim", "-s", f"{scale or 0.5:g}"] + (["-o", output] if output else []) + ["-"]
        return subprocess.run(cmd, capture_output=True, env=REAL_ENV, timeout=5).stdout or None
    D.grim = _grim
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


def sun(key):
    try:
        with open(os.path.join(TMP, "sun", key)) as fh:
            return fh.read().strip()
    except OSError:
        return None


def saved():
    try:
        with open(NL.STATE) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


app = Gtk.Application(application_id="dev.test.cpnight")
state = {}


def run(_a):
    win = A.Window(app)
    win.set_default_size(1200, 760)
    win.present()
    state["win"] = win
    GLib.idle_add(test)


def test():
    win = state["win"]
    try:
        _test(win)
    finally:
        subprocess.run([NL.SCRIPT, "power", "off"], capture_output=True)
        d = saved()
        if d:
            d["schedule"] = "false"
            with open(NL.STATE, "w") as fh:
                json.dump(d, fh)
            subprocess.run([NL.SCRIPT, "apply"], capture_output=True)
        app.quit()


def _test(win):
    check("Night light is a page of the Display section",
          S.section_of("Night light") == "Display")
    fr = win.stack.get_child_by_name("Night light")
    check("page exists, wrapped in a PreviewFrame", isinstance(fr, L.PreviewFrame))
    win.stack.set_visible_child_name("Night light")
    pv = fr.preview
    check("preview starts and its read arrives", pump(lambda: pv.ready, 8))
    pump(secs=0.4)
    rows = fr.page.rows
    check("rows loaded (none failed)", all(r._ok for r in rows.values()),
          str([s for s, r in rows.items() if not r._ok]))
    check("defaults: off, Strong 3500 K, no schedule",
          (rows["nl_on"].value(), rows["nl_preset"].value(), rows["nl_warm_k"].value(),
           rows["nl_sched"].value()) == (False, "strong", 3500.0, False))
    check("schedule times greyed while the schedule is off",
          not rows["nl_on_at"].control.get_sensitive())
    errors = []
    for sid in rows:
        fr.point(sid)
        pump(secs=0.08)
        if "error" in pv.status.get_text().lower():
            errors.append(f"{sid}: {pv.status.get_text()}")
        if not pv.caption.get_text().strip():
            errors.append(f"{sid}: empty caption")
    check("pointing at every row draws without errors", not errors, "; ".join(errors[:3]))
    if OUT:
        fr.point("nl_warm_k")
        pump(secs=0.2)
        shot(win, os.path.join(OUT, "night-1-strength.png"))

    # switch on -> the (fake) daemon shows the saved warmth
    rows["nl_on"].control.set_active(True)
    check("switch on reaches hyprsunset (3500 K)",
          pump(lambda: sun("temperature") == "3500", 4), str(sun("temperature")))
    with open(os.path.join(TMP, "calls")) as fh:
        check("daemon started neutral (-t 6500 -i)", "hyprsunset -t 6500 -i" in fh.read())

    # preset Medium -> temperature row 4500, saved, screen follows
    rows["nl_preset"].control.set_selected([c[0] for c in rows["nl_preset"].st.choices].index("medium"))
    check("preset fills in the temperature row", pump(lambda: rows["nl_warm_k"].value() == 4500, 2))
    check("Medium saved and applied live",
          pump(lambda: saved().get("warm_k") == 4500 and sun("temperature") == "4500", 4),
          f"{saved()} {sun('temperature')}")
    # a number that is no preset -> Custom
    rows["nl_warm_k"].control.set_value(4200)
    check("own number shows Custom", pump(lambda: rows["nl_preset"].value() == "custom", 2))
    check("4200 K saved and applied", pump(lambda: sun("temperature") == "4200", 4))
    rows["nl_dim"].control.set_value(85)
    check("dimming applied live (gamma 85)", pump(lambda: sun("gamma") == "85", 4))
    check("status says applied", pump(lambda: "applied to the screen"
                                      in rows["nl_dim"].status.get_text(), 3),
          rows["nl_dim"].status.get_text())

    # hold to compare
    pump(lambda: pv.live.get("on"), 3)
    check("Compare is enabled while on", pv.cmp.get_sensitive())
    pv._peek(True)
    check("held: true colours", pump(lambda: sun("identity") == "true" and sun("gamma") == "100", 3))
    pv._peek(False)
    check("released: back to 4200 K / 85 %",
          pump(lambda: sun("identity") == "false" and sun("gamma") == "85", 3))

    # the same with REAL pointer input (XTest): GtkButton's own gesture claims the press, which
    # once left the compare gesture with no "released"
    import ctypes
    x11, xt = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    dpy = ctypes.c_void_p(x11.XOpenDisplay(None))
    ok, r = pv.cmp.compute_bounds(win)
    xt.XTestFakeMotionEvent(dpy, 0, int(r.get_x() + r.get_width() / 2),
                            int(r.get_y() + r.get_height() / 2), 0)
    x11.XFlush(dpy)
    pump(secs=0.3)
    xt.XTestFakeButtonEvent(dpy, 1, 1, 0)
    x11.XFlush(dpy)
    check("real press: true colours while held", pump(lambda: sun("identity") == "true", 3))
    pump(secs=0.5)
    check("still held: still true colours", sun("identity") == "true")
    xt.XTestFakeButtonEvent(dpy, 1, 0, 0)
    x11.XFlush(dpy)
    check("real release: back", pump(lambda: sun("identity") == "false" and sun("gamma") == "85", 3))

    # changed elsewhere (bar / popover / schedule) while the page is open -> rows follow
    pump(secs=1.2)                                  # past the "just edited" guard
    subprocess.run([NL.SCRIPT, "set", "3000"], capture_output=True)
    check("rows follow a change made elsewhere",
          pump(lambda: rows["nl_warm_k"].value() == 3000 and rows["nl_preset"].value() == "custom",
               5), f"{rows['nl_warm_k'].value()} {rows['nl_preset'].value()}")
    subprocess.run([NL.SCRIPT, "power", "off"], capture_output=True)
    check("switch follows an off made elsewhere", pump(lambda: rows["nl_on"].value() is False, 5))
    pump(secs=0.8)
    check("following wrote nothing back (still off, still 3000)",
          sun("identity") == "true" and saved().get("warm_k") == 3000)
    rows["nl_on"].control.set_active(True)          # and an edit right after still wins
    check("an edit after a sync still applies", pump(lambda: sun("temperature") == "3000"
                                                     and sun("identity") == "false", 4))
    pump(secs=2.5)
    check("…and the next poll does not undo it", rows["nl_on"].value() is True)

    # schedule
    rows["nl_sched"].control.set_active(True)
    pump(secs=0.1)
    check("times usable once the schedule is on", rows["nl_on_at"].control.get_sensitive())
    check("schedule starts the watcher", pump(lambda: NL.live().get("watcher"), 5))
    fr.point("nl_on_at")
    pump(secs=0.2)
    check("caption names the schedule", "On 9:00 PM → off 7:00 AM" in pv.caption.get_text(),
          pv.caption.get_text())
    if OUT:
        shot(win, os.path.join(OUT, "night-2-schedule.png"))
    rows["nl_sched"].control.set_active(False)
    check("schedule off stops the watcher", pump(lambda: not NL.live().get("watcher"), 5))

    # leaving the page
    pv._peek(True)
    win.stack.set_visible_child_name("Display")
    pump(secs=0.6)
    check("leaving: preview stopped, still dropped, compare undone",
          not pv.running and pv.screen is None and pump(lambda: sun("identity") == "false", 3))

    check("real state.json untouched", md5(REAL_STATE) == REAL_MD5)
    now_k = subprocess.run(["/usr/bin/hyprctl", "hyprsunset", "temperature"], capture_output=True,
                           text=True, env=REAL_ENV).stdout.strip()
    check("real hyprsunset untouched", now_k == REAL_K, f"{REAL_K} -> {now_k}")


app.connect("activate", run)
app.run([])
print("FAILED: " + ", ".join(fails) if fails else "all ok")
sys.exit(1 if fails else 0)
