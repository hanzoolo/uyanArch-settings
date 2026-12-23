#!/usr/bin/env python3
"""Layered headings on every settings page + the drawn previews on Display, Input and
Notifications, in the real Settings window under Xvfb. Run from ~/.config/controlpanel:

  xvfb-run -a -s "-screen 0 1400x900x24" env GDK_BACKEND=x11 python3 tests/gui_previews.py [dir]

The window goes to Xvfb (GDK_BACKEND=x11), never the desktop. FIXTURES=1 feeds the previews
made-up monitors / wallpaper / bar / screen instead of the real ones; without it they read the real
pieces read-only (hyprctl -j, awww query, grim) when this runs inside the session. No row is
edited: value changes go straight to preview.update(), so no config file is written, and the
files the previews read are compared byte for byte at the end. With [dir], screenshots land there.
"""
import glob
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["GSK_RENDERER"] = "cairo"
TMP = tempfile.mkdtemp(prefix="cp-previews-")
os.environ["XDG_CACHE_HOME"] = os.path.join(TMP, "cache")    # the Waybar snapshot cache
OUT = sys.argv[1] if len(sys.argv) > 1 else None

WATCH = [os.path.expanduser(p) for p in (
    "~/.config/mako/config", "~/.config/hypr/variables.conf", "~/.config/hypr/hyprland.conf",
    "~/.local/state/waybar-autohide/state.json", "~/.local/state/cursor-motion/state.json",
    "~/.config/waybar/config.jsonc", "~/.config/foot/foot.ini", "~/.config/hypr/hypridle.conf",
    "~/.config/hypr/hyprlock.conf")]
BEFORE = {p: open(p, "rb").read() for p in WATCH if os.path.isfile(p)}

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
import preview_data as D  # noqa: E402

if os.environ.get("FIXTURES"):
    import cairo
    wall = os.path.join(TMP, "wall.png")
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 640, 360)
    c = cairo.Context(s)
    g = cairo.LinearGradient(0, 0, 640, 360)
    g.add_color_stop_rgb(0, 0.2, 0.3, 0.6)
    g.add_color_stop_rgb(1, 0.6, 0.2, 0.4)
    c.set_source(g)
    c.paint()
    s.write_to_png(wall)
    D.monitors = lambda: [dict(D.FALLBACK_MONITOR, placeholder=False, description="fixture")]
    D.wallpapers = lambda: {"eDP-1": wall}
    D.grim = lambda **_k: open(wall, "rb").read()
    D.cursor_pos = lambda: (900, 500)
    D.waybar_snapshot = lambda: (None, "fixture: no bar")

import layers as L  # noqa: E402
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
    bg = Gdk.RGBA()
    bg.parse("#0f0f0f")                    # window.cp paints this itself; snapshot_child skips it
    snap.append_color(bg, Graphene.Rect().init(0, 0, root.get_width(), root.get_height()))
    win.snapshot_child(root, snap)
    node = snap.to_node()
    if node is not None:
        win.get_renderer().render_texture(
            node, Graphene.Rect().init(0, 0, root.get_width(), root.get_height())).save_to_png(path)


app = Gtk.Application(application_id="dev.test.cppreviews")
state = {}

GROUPS = {
    "Display": ["SCREENS"],
    "Waybar": ["LOOK", "CONTRAST", "SIZE", "TEXT", "SHOW ON THE BAR", "POSITION"],   # tab order
    "Input": ["POINTER", "KEYBOARD", "CURSOR"],
    "Notifications": ["BEHAVIOUR", "POSITION", "POPUP LOOK (ALL APPS)", "SOUNDS & APPS"],
    "Lock screen": ["LOOK (HYPRLOCK)"],
    "Sleep & lock": ["TIMERS"],
    "Performance": ["POWER"],
    "Date & time": ["TIME", "CLOCK FORMAT"],
    "Closing windows": ["SUPER+Q"],
    "Terminal": ["TERMINAL WINDOW (FOOT)"],
}
SHOTS = {"Display": ["profile"],
         "Input": ["cursize", "curzoom"],
         "Notifications": ["mpad", "manchor", "mwidth"]}


def run(_a):
    win = A.Window(app)
    win.set_default_size(1200, 760)
    win.present()
    state["win"] = win
    GLib.idle_add(test)


def frame_of(win, title):
    return win.stack.get_child_by_name(title)


def test():
    win = state["win"]
    print("structure")
    for title, want in GROUPS.items():
        w = frame_of(win, title)
        page = getattr(w, "inner_page", w)
        got = labels(page, "dash-layer1")
        check(f"{title}: group headings {want}", got == want, str(got))
        rows = list(page.rows.values())
        check(f"{title}: every row has a group colour",
              all(any(r.has_css_class(c) for c in r.get_css_classes() if c.startswith("region-"))
                  for r in rows), "")
    for title in ("Display", "Notifications", "Closing windows"):
        page = frame_of(win, title).inner_page if hasattr(frame_of(win, title), "inner_page") \
            else frame_of(win, title)
        check(f"{title}: hand-built part placed under its group (not at the bottom)",
              page.extra_w is not None and page.extra_w.get_parent() is page.box
              and page.box.get_last_child() is not page.extra_w)

    for title in ("Display", "Input", "Notifications"):
        print(title)
        fr = frame_of(win, title)
        check("wrapped in a PreviewFrame", isinstance(fr, L.PreviewFrame))
        win.stack.set_visible_child_name(title)
        pump(lambda: fr.preview.running, 3)
        pv = fr.preview
        check("preview started when shown", pv.running)
        check("the real pieces arrive from the worker", pump(lambda: pv.ready, 5))
        pump(secs=0.3)
        check("values read from the rows", set(pv.values) >= set(
            sid for sid, r in fr.page.rows.items() if r.st.kind != "button"))
        missing = [sid for sid in fr.page.rows if sid not in pv.TARGETS]
        check("every row has a preview target or a 'not visual' note", not missing, str(missing))
        errors = []
        for sid in fr.page.rows:
            fr.point(sid)
            pump(secs=0.08)
            if "error" in pv.status.get_text().lower():
                errors.append(f"{sid}: {pv.status.get_text()}")
            if not pv.caption.get_text().strip():
                errors.append(f"{sid}: empty caption")
        check("pointing at every row draws without errors", not errors, "; ".join(errors[:3]))
        if OUT:
            for sid in SHOTS[title]:
                fr.point(sid)
                fr.page.reveal(sid)
                pump(secs=0.8)
                shot(win, os.path.join(OUT, f"{title}-{sid}.png"))
        # live values: change one through the preview (no row edit, nothing written)
        if title == "Notifications":
            fr.point("mwidth")
            pv.update(dict(pv.values, mwidth=520.0))
            check("width change shows in the caption", "520" in pv.caption.get_text(),
                  pv.caption.get_text())
            fr.point("mto")
            pv._play()
            check("▶ Play animates", pump(lambda: pv.play_t0 is not None, 0.3))
        if title == "Display":
            # the Waybar rows moved to the Waybar page (2026-12-13): the bar is drawn from their files
            check("Waybar position / auto-hide read from their files",
                  "barpos" not in fr.page.rows and {"barpos", "autohide"} <= set(pv.bar_vals),
                  str(pv.bar_vals))
            fr.point("barpos")
            pv.update(dict(pv.values, barpos="top"))
            check("bar position follows the value", "top" in pv.caption.get_text())
            fr.point("profile")
            pv.update(dict(pv.values, profile="extend-top"))
            check("profile follows the value", "above" in pv.caption.get_text().lower(),
                  pv.caption.get_text())
            if fr.page.extra_w is not None:
                fr.point("__refresh")
                check("refresh-rate part points the preview", pv.focus == "hz")
        if title == "Input":
            fr.point("cursize")
            pv.update(dict(pv.values, cursize=48.0))
            check("cursor size follows the value", "48 px" in pv.caption.get_text(),
                  pv.caption.get_text())
            fr.point("curpulse")
            pv.update(dict(pv.values, curpulse=True))
            sizes = set()
            for _ in range(25):
                sizes.add(pv._size())
                pump(secs=0.1)
            check("breathing animates the size", len(sizes) > 2, str(sizes))
            fr.point("msens")
            check("mouse rows say they are not visual", "Nothing to see" in pv.caption.get_text())
        win.stack.set_visible_child_name("Sound")
        pump(secs=0.3)
        check("leaving the page stops the preview and its timers",
              not pv.running and not pv._timers)

    # reads run in a worker: showing a page must not wait for them, and a read that lands after
    # the page was left is dropped (Input's screen still never outlives the visit)
    print("background reads")
    import threading
    fr = frame_of(win, "Input")
    pv = fr.preview
    orig_read = pv.read
    gate = threading.Event()

    def slow_read():
        gate.wait(5)
        return dict(orig_read(), screen=object())
    pv.read = slow_read
    t0 = time.perf_counter()
    win.stack.set_visible_child_name("Input")
    while not pv.running and time.perf_counter() - t0 < 3:
        GLib.MainContext.default().iteration(False)
    took = (time.perf_counter() - t0) * 1000
    check("showing the page does not wait for the reads", took < 100, f"{took:.0f} ms")
    check("status says it is reading", "Reading" in pv.status.get_text(), pv.status.get_text())
    win.stack.set_visible_child_name("Sound")
    pump(secs=0.3)
    gate.set()
    pump(secs=0.5)
    check("a read finishing after leaving is dropped", pv.screen is None and not pv.ready)
    pv.read = orig_read

    print("wallpaper copy")
    big = os.path.join(TMP, "big.png")
    import cairo
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 3000, 1700)
    cairo.Context(s).paint()
    s.write_to_png(big)
    small = D.wallpaper_small(big)
    check("a big wallpaper gets a screen-sized cached copy",
          small != big and small.startswith(D.CACHE) and os.path.isfile(small), str(small))
    check("the copy is reused", D.wallpaper_small(big) == small)
    check("a small wallpaper is used as it is",
          D.wallpaper_small(os.path.join(TMP, "wall.png")) in (os.path.join(TMP, "wall.png"),
                                                               None))

    after = {p: open(p, "rb").read() for p in BEFORE}
    changed = [os.path.basename(p) for p in BEFORE if after[p] != BEFORE[p]]
    check("no config file written", not changed, ", ".join(changed))
    win.close()
    app.quit()
    return False


app.connect("activate", run)
app.run([sys.argv[0]])
print("\nFAILED: " + ", ".join(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
