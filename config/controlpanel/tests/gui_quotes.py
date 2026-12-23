#!/usr/bin/env python3
"""Drive Settings > Quotes under Xvfb against a sandboxed quotes.txt + state.json (the live
files are never touched; md5-checked). Run from ~/.config/controlpanel:

  env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE GDK_BACKEND=x11 \\
      xvfb-run -a -s "-screen 0 1280x900x24" python3 tests/gui_quotes.py [screenshot.png]
"""
import glob
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="quotes-gui-")
QFILE, QSTATE = os.path.join(TMP, "quotes.txt"), os.path.join(TMP, "state.json")
os.environ.update(QUOTES_FILE=QFILE, QUOTES_STATE=QSTATE, GSK_RENDERER="cairo",
                  XDG_DATA_HOME=os.path.join(TMP, "share"))   # forced: never the real one
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)

LIVE = [os.path.expanduser("~/.local/share/waybar/quotes.txt"),
        os.path.expanduser("~/.local/state/quotes/state.json")]


def md5(p):
    try:
        return hashlib.md5(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


live_before = [md5(p) for p in LIVE]
with open(QFILE, "w") as f:
    f.write("First one\n\n  Second one  \nThird one\n")

import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import app as A  # noqa: E402
import backends as B  # noqa: E402
import pages_quotes as PQ  # noqa: E402
import schema as S  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
assert PQ.QUOTES == QFILE and S.QUOTES_STATE == QSTATE, "sandbox path not picked up"
QUOTE_SH = os.path.join(B.CONF, "waybar", "scripts", "quote.sh")
fails = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def spin(ms=150):
    end = time.time() + ms / 1000
    ctx = GLib.MainContext.default()
    while time.time() < end:
        ctx.iteration(False)


def lines():
    return open(QFILE).read().splitlines()


def state():
    try:
        return json.load(open(QSTATE))
    except (OSError, ValueError):
        return {}


sections = dict(S.PAGES)["Quotes"]
page = A.Page("Quotes", sections, extra=PQ.QuoteEditor, extra_at=S.EXTRA_AT["Quotes"])
win = Gtk.Window(default_width=1000, default_height=880, child=page)
win.present()
spin(400)
ed = page.extra_w

check(isinstance(ed, PQ.QuoteEditor), "editor placed on the page")
check([r.saved for r in ed.rows] == ["First one", "Second one", "Third one"], "list read, blanks/space cleaned")
check(ed.count.get_label() == "3 QUOTES", f"count label: {ed.count.get_label()}")
check(lines() == ["First one", "", "  Second one  ", "Third one"], "building wrote nothing")
check(page.rows["quotes_bar"].value() == "auto", "bar row defaults to auto")
check(page.rows["quotes_lock"].value() is True, "lock row defaults on")

# where-rows write the state file the scripts read
page.rows["quotes_bar"].control.set_selected(2)
page.rows["quotes_lock"].control.set_active(False)
spin(1200)
check(state().get("bar") == "never", f"bar -> never: {state()}")
check(state().get("lock") == "false", "lock -> false")
env = dict(os.environ)
out = subprocess.run([QUOTE_SH, "lock"], capture_output=True, text=True, env=env).stdout
check(out == "\n", f"quote.sh lock prints an empty line when off: {out!r}")
r = subprocess.run([QUOTE_SH, "enabled", "bar"], env=env)
check(r.returncode == 1, "quote.sh: bar off with 'never'")

# add
ed.add_entry.set_text("  A brand new one ")
ed.add_entry.emit("activate")
spin(300)
check(lines() == ["First one", "Second one", "Third one", "A brand new one"], f"added: {lines()}")
check(len(glob.glob(QFILE + ".bak-*")) == 1, "first change backed the file up (sandbox copy)")
ed.add_entry.set_text("Third one")
ed.add_entry.emit("activate")
spin(200)
check(lines().count("Third one") == 1 and "already" in ed.status.get_label(), "duplicate refused")

# edit in place, then empty a row = removed
ed.rows[0].entry.set_text("First one, edited")
ed.rows[0].entry.emit("activate")
spin(200)
check(lines()[0] == "First one, edited", "edit saved on Enter")
ed.rows[1].entry.set_text("   ")
ed.save_edits()
spin(200)
check("Second one" not in lines() and len(ed.rows) == 3, f"emptied row removed: {lines()}")

# remove button
ed.remove(ed.rows[-1])
spin(200)
check(lines() == ["First one, edited", "Third one"], f"removed: {lines()}")
check(ed.count.get_label() == "2 QUOTES", "count follows")

# from a file: add (deduped), then replace
src = os.path.join(TMP, "more.txt")
with open(src, "w") as f:
    f.write("Third one\nFrom file A\n\nFrom file B\n")
ed.offer_file(src)
spin(200)
check(ed.sure.get_visible() and ed.yes.has_focus(), "confirm strip shown, Replace focused (Enter)")
ed._apply_file(replace=False)
spin(200)
check(lines() == ["First one, edited", "Third one", "From file A", "From file B"], f"extended: {lines()}")
ed.offer_file(src)
ed._apply_file(replace=True)
spin(200)
check(lines() == ["Third one", "From file A", "From file B"], f"replaced: {lines()}")
check([r.saved for r in ed.rows] == lines(), "list rebuilt from the file")
check(not ed.sure.get_visible(), "confirm strip closed")
empty = os.path.join(TMP, "empty.txt")
open(empty, "w").close()
ed.offer_file(empty)
check(not ed.sure.get_visible() and "no quotes" in ed.status.get_label(), "empty file refused")

# an outside edit shows after Reload
with open(QFILE, "a") as f:
    f.write("Typed in an editor\n")
ed.reload()
check(ed.rows[-1].saved == "Typed in an editor", "reload picks up outside edits")

# list height: a long list must not be squeezed to one row by the page's own scroller
# (a viewport gives its child the MINIMUM height once the page overflows)
spin(200)
few_h, few_list = ed.scroll.get_height(), ed.listbox.get_height()
check(abs(few_h - few_list) <= 4, f"short list not padded: scroll {few_h} vs list {few_list}")
with open(QFILE, "w") as f:
    f.write("".join(f"Long list quote number {i}\n" for i in range(86)))
ed.reload()
spin(400)
check(ed.scroll.get_height() >= 400, f"86 quotes: list shows ~10 rows ({ed.scroll.get_height()} px)")

# an empty / new file: the count still says so
open(QFILE, "w").close()
ed2 = PQ.QuoteEditor(page)
check(ed2.count.get_label() == "NO QUOTES YET" and not ed2.rows, f"empty list label: {ed2.count.get_label()!r}")
ed2.add_entry.set_text("Only one")
ed2.add_entry.emit("activate")
spin(200)
check(lines() == ["Only one"] and ed2.count.get_label() == "1 QUOTE", "add to an empty list")

# search finds the page
hits = S.search("quote")
check(any(h.page == "Quotes" for h in hits), f"search 'quote' finds Quotes ({len(hits)} hits)")

if len(sys.argv) > 1:
    spin(300)
    snap = Gtk.Snapshot()
    paintable = Gtk.WidgetPaintable.new(win)
    paintable.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is not None:
        tex = win.get_native().get_renderer().render_texture(node, None)
        tex.save_to_png(sys.argv[1])
        print("screenshot:", sys.argv[1])

check([md5(p) for p in LIVE] == live_before, "live quotes.txt / state.json untouched")
win.destroy()
print("FAILED:" if fails else "ALL OK", *fails, sep="\n  ")
sys.exit(1 if fails else 0)
