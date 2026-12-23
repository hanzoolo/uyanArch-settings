#!/usr/bin/env python3
"""The four pages added 2026-12-13 in the real Settings window under Xvfb: System › About and
Date & time, Apps › Default apps and Autostart. Run from ~/.config/controlpanel:

  xvfb-run -a -s "-screen 0 1600x1000x24" env GDK_BACKEND=x11 python3 tests/gui_apps_system.py [dir]

Sandboxed: XDG_CONFIG_HOME / XDG_DATA_HOME are forced to a temp dir before GLib starts (they are
already set in the session, so a `:-` default would hit the real ones), so Default apps writes a
sandbox mimeapps.list; Autostart is built on a sandbox hyprland.conf with a fake systemctl; the
time zone setter is a stub. The real files are compared byte for byte at the end.
"""
import hashlib
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="cp-apps-gui-")
REAL = [os.path.expanduser(p) for p in (
    "~/.config/mimeapps.list", "~/.config/hypr/hyprland.conf", "~/.config/waybar/scripts/phrase.sh",
    "~/.config/hypr/hyprlock.conf")] + [os.path.join(os.path.expanduser("~/.config/autostart"), f)
                                        for f in os.listdir(os.path.expanduser("~/.config/autostart"))]
MD5 = {p: hashlib.md5(open(p, "rb").read()).hexdigest() for p in REAL if os.path.isfile(p)}
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, "data")
os.makedirs(os.environ["XDG_CONFIG_HOME"])
shutil.copy(os.path.expanduser("~/.config/mimeapps.list"), os.path.join(TMP, "config"))
os.environ["GSK_RENDERER"] = "cairo"
OUT = sys.argv[1] if len(sys.argv) > 1 else None

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

assert GLib.get_user_config_dir() == os.path.join(TMP, "config"), "sandbox not in effect"
import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
import schema as S  # noqa: E402

S.find("locknow").cmd = ["true"]
import app as A  # noqa: E402
import pages_apps as PA  # noqa: E402
import pages_system as PS  # noqa: E402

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
    return cond()


def walk(w, pred, out=None):
    out = [] if out is None else out
    if pred(w):
        out.append(w)
    c = w.get_first_child()
    while c is not None:
        walk(c, pred, out)
        c = c.get_next_sibling()
    return out


def texts(w):
    return [x.get_text() for x in walk(w, lambda x: isinstance(x, Gtk.Label))]


def shot(win, name):
    if not OUT:
        return
    pump(secs=0.5)
    root = win.get_child()
    snap = Gtk.Snapshot()
    bg = Gdk.RGBA()
    bg.parse("#0f0f0f")
    snap.append_color(bg, Graphene.Rect().init(0, 0, root.get_width(), root.get_height()))
    win.snapshot_child(root, snap)
    win.get_renderer().render_texture(snap.to_node(), Graphene.Rect().init(
        0, 0, root.get_width(), root.get_height())).save_to_png(os.path.join(OUT, name + ".png"))


app = Gtk.Application(application_id="dev.test.cpappssystem")
state = {}


def run(_a):
    win = A.Window(app)
    win.set_default_size(1360, 820)
    win.present()
    state["win"] = win
    GLib.idle_add(test)


def test():
    win = state["win"]
    pump(secs=1.0)
    print("pages are in their sections")
    for page, sec in (("About", "System"), ("Date & time", "System"), ("Default apps", "Apps"),
                      ("Autostart", "Apps"), ("Fan", "Power")):
        check(f"{page} built, in {sec}", win.stack.get_child_by_name(page) is not None
              and S.section_of(page) == sec)

    print("About")
    win.open_page("About")
    about = win.stack.get_child_by_name("About")
    check("facts arrive", pump(lambda: bool(about.data), 10))
    t = " ".join(texts(about))
    check("shows CPU, kernel, boot mode", "CPU" in t and os.uname().release in t and "Boot mode" in t)
    shot(win, "about")

    print("Date & time")
    win.open_page("Date & time")
    page = win.stack.get_child_by_name("Date & time")
    page = getattr(page, "inner_page", page)
    hdr = page.header_w
    check("header clock ticks (12-hour)", pump(lambda: hdr.now.get_text().endswith(("AM", "PM")), 3),
          hdr.now.get_text())
    tz = page.extra_w
    check("zones listed, current selected", pump(lambda: len(tz.zones) > 300, 10)
          and tz.zones[tz.drop.get_selected()] == tz.current, f"{len(tz.zones)} {tz.current}")
    called = []
    tz.run_set = lambda z: (called.append(z), (0, "", ""))[1]
    other = "UTC" if tz.current != "UTC" else "Europe/Paris"
    tz.drop.set_selected(tz.zones.index(other))
    check("picking a zone calls set-timezone (stubbed)", pump(lambda: called == [other], 3), str(called))
    check("ntp + clock rows present", {"ntp", "clock24"} <= set(page.rows))
    check("clock24 reads the bar clock (phrase.sh)", page.rows["clock24"]._ok)
    ran = []
    real_actions = dict(B.ACTIONS)
    for k in list(B.ACTIONS):
        B.ACTIONS[k] = lambda k=k: ran.append(k) or "stub"
    page._revert(None)
    B.ACTIONS.update(real_actions)
    check("Revert with nothing changed restarts nothing (no Waybar restart)",
          ran == [] and page.note.get_text() == "nothing changed yet this session",
          f"{ran} {page.note.get_text()!r}")
    shot(win, "date-time")

    print("Default apps")
    win.open_page("Default apps")
    da = win.stack.get_child_by_name("Default apps")
    row = next((r for n, r in da.rows.items() if len([a for a in r["apps"] if a[2]]) >= 2), None)
    check("a row with two or more apps exists", row is not None)
    if row is not None:
        cur = row["drop"].get_selected()
        pick = next(i for i, a in enumerate(row["apps"]) if a[2] is not None and i != cur)
        row["drop"].set_selected(pick)
        pump(secs=0.4)
        mf = os.path.join(TMP, "config", "mimeapps.list")
        check("writes the sandbox mimeapps.list", row["apps"][pick][0] in open(mf).read(),
              row["apps"][pick][0])
        check("row says so", row["status"].get_text().startswith("✓"), row["status"].get_text())
    shot(win, "default-apps")

    print("Autostart")
    win.open_page("Autostart")
    au = win.stack.get_child_by_name("Autostart")
    check("real lists shown (read-only)", pump(lambda: bool(getattr(au, "switches", {})), 8))
    shot(win, "autostart")
    conf = os.path.join(TMP, "hyprland.conf")
    shutil.copy(os.path.expanduser("~/.config/hypr/hyprland.conf"), conf)
    with open(conf, "a") as fh:
        fh.write("exec-once = foo-daemon --flag\n")
    calls, opened = [], []

    def fake(*a):
        calls.append(a)
        return (0, "enabled\n", "") if a[0] == "is-enabled" else (0, "", "")
    units = os.path.join(TMP, "units")
    os.makedirs(units)
    with open(os.path.join(units, "x.service"), "w") as fh:
        fh.write("[Unit]\nDescription=X thing\n")
    sb = PA.AutostartPage(lambda k, t: opened.append((k, t)), hypr_conf=conf,
                          xdg=(os.path.join(TMP, "config", "autostart"), []), unit_dir=units,
                          systemctl=fake)
    holder = Gtk.Window(child=sb)
    holder.present()
    check("sandbox page lists", pump(lambda: ("hypr", "foo-daemon --flag") in getattr(sb, "switches", {}), 5))
    sw = sb.switches[("hypr", "foo-daemon --flag")]
    sw.set_active(False)
    check("switching off marks the line in the copy",
          pump(lambda: "# [off: Settings] exec-once = foo-daemon --flag" in open(conf).read(), 3))
    check("core switch is locked", not sb.switches[("hypr", "waybar")].get_sensitive())
    btn = [b for b in walk(sb, lambda w: isinstance(w, Gtk.Button)) if b.get_label() == "Its own switch ›"]
    check("managed lines point to their own switch", len(btn) >= 3)
    if btn:
        btn[0].emit("clicked")
        check("…and the button opens it", len(opened) == 1, str(opened))
    us = sb.switches[("unit", "x.service")]
    us.set_active(False)
    check("unit switch runs systemctl --user disable (fake)",
          pump(lambda: ("disable", "x.service") in calls, 3), str(calls))
    holder.destroy()

    print("side panel")
    win.open_page("Autostart")
    pump(secs=0.2)
    check("Apps side panel shown", win.side.get_visible() and win.side.get_visible_child_name() == "Apps")

    changed = [os.path.basename(p) for p, m in MD5.items()
               if hashlib.md5(open(p, "rb").read()).hexdigest() != m]
    check("no real file written", not changed, ", ".join(changed))
    win.close()
    app.quit()
    return False


app.connect("activate", run)
app.run([sys.argv[0]])
print("\nFAILED: " + ", ".join(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
