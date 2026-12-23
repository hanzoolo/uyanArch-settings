#!/usr/bin/env python3
"""Drive Settings > Closing windows under Xvfb against sandboxed close-rules.json /
seen.json (the live files are never touched). Run from ~/.config/controlpanel:

  env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE GDK_BACKEND=x11 \\
      xvfb-run -a -s "-screen 0 1280x900x24" python3 tests/gui_close.py [screenshot.png]

Dropdown picks use set_selected() (same notify::selected a user's pick fires); the
Revert button is driven through the page's own handler.
"""
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="close-gui-")
RULES, SEEN = os.path.join(TMP, "close-rules.json"), os.path.join(TMP, "seen.json")
os.environ.update(CLOSE_RULES_FILE=RULES, CLOSE_SEEN_FILE=SEEN, GSK_RENDERER="cairo")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)       # no live window list
# a desktop file whose name is case-sensitive (Test.CaseApp.desktop), found by the class
os.makedirs(os.path.join(TMP, "share", "applications"))
with open(os.path.join(TMP, "share", "applications", "Test.CaseApp.desktop"), "w") as f:
    f.write("[Desktop Entry]\nType=Application\nName=Case App\nExec=true\n")
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, "share")   # forced: never the real one

LIVE_RULES = os.path.expanduser("~/.config/hypr/close-rules.json")
LIVE_SEEN = os.path.expanduser("~/.local/state/close-confirm/seen.json")


def md5(p):
    import hashlib
    try:
        return hashlib.md5(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


live_before = (md5(LIVE_RULES), md5(LIVE_SEEN))

with open(RULES, "w") as f:
    json.dump({"default": "ask", "apps": {"obsidian": "close"}}, f)
now = time.time()
with open(SEEN, "w") as f:
    json.dump({"apps": {"floorp": {"name": "Floorp", "last": now - 120, "count": 3},
                        "obsidian": {"name": "Obsidian", "last": now - 7200, "count": 1},
                        "test.caseapp": {"class": "Test.CaseApp", "last": now - 90000, "count": 1}},
               "programs": {"btop": {"last": now - 30, "count": 2}}}, f)

import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import app as A  # noqa: E402
import pages_close as PC  # noqa: E402
import schema as S  # noqa: E402
import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")              # the page's Revert copies go here
assert PC.RULES == RULES and S.CLOSE_RULES == RULES, "sandbox path not picked up"
fails = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def rules():
    return json.load(open(RULES))


def rows(box):
    out, c = [], box.get_first_child()
    while c:
        if isinstance(c, PC.RuleRow):
            out.append(c)
        c = c.get_next_sibling()
    return out


def spin(ms=150):
    end = time.time() + ms / 1000
    ctx = GLib.MainContext.default()
    while time.time() < end:
        ctx.iteration(False)


sections = dict(S.PAGES)["Closing windows"]
page = A.Page("Closing windows", sections, extra=PC.CloseRules)
win = Gtk.Window(default_width=1000, default_height=880, child=page)
win.present()
spin(400)
cr = page.extra_w

# rows load from the file
check(page.rows["close_default"].value() == "ask", "default row reads ask")
check(page.rows["close_idle"].value() == "close", "idle row falls back to close")
check(page.rows["close_claude"].value() == "ask", "claude row falls back to ask")
apps = {r.key: r for r in rows(cr.app_list)}
progs = {r.key: r for r in rows(cr.prog_list)}
check(list(apps) == ["floorp", "obsidian", "test.caseapp"], f"apps ordered by last SUPER+Q: {list(apps)}")
title = apps["test.caseapp"].get_first_child().get_first_child().get_label()
check(title == "Case App", f"mixed-case class finds its desktop file: {title!r}")
check(list(progs) == ["btop"], "programs list from seen")
check(apps["obsidian"].drop.get_selected() == 2, "obsidian shows Close instantly")
check(apps["floorp"].drop.get_selected() == 0, "floorp follows the default")
check(rules() == {"default": "ask", "apps": {"obsidian": "close"}}, "building the page wrote nothing")

# a top row writes its key; the per-app dicts survive
page.rows["close_claude"].control.set_selected(1)
spin(1200)
check(rules().get("claude") == "close", "claude row writes close")
check(rules().get("apps") == {"obsidian": "close"}, "apps untouched by a top row")

# per-app / per-program picks
apps["floorp"].drop.set_selected(2)
spin()
check(rules()["apps"] == {"obsidian": "close", "floorp": "close"}, "floorp -> close")
apps["obsidian"].drop.set_selected(0)
spin()
check(rules()["apps"] == {"floorp": "close"}, "obsidian back to default removes its entry")
progs["btop"].drop.set_selected(1)
spin()
check(rules()["programs"] == {"btop": "ask"}, "btop -> ask")

# add by hand (class is lower-cased)
cr.app_entry.set_text("  Org.Gnome.Nautilus ")
cr.app_add.set_selected(0)
cr.app_entry.emit("activate")
spin(300)
check(rules()["apps"].get("org.gnome.nautilus") == "close", "added app by hand")
check("org.gnome.nautilus" in {r.key for r in rows(cr.app_list)}, "added app shows in the list")
cr.prog_entry.set_text("htop")
cr.prog_entry.emit("activate")
spin(300)
check(rules()["programs"].get("htop") == "close", "added program by hand")

# a write from elsewhere (the card's button) is not lost by the next panel write
d = rules()
d["apps"]["zathura"] = "close"
json.dump(d, open(RULES, "w"))
{r.key: r for r in rows(cr.prog_list)}["htop"].drop.set_selected(1)
spin()
check(rules()["apps"].get("zathura") == "close", "re-reads the file before writing")

if len(sys.argv) > 1:
    cr.reload()
    spin(400)
    snap = Gtk.Snapshot()
    Gtk.WidgetPaintable.new(page).snapshot(snap, page.get_width(), page.get_height())
    win.get_renderer().render_texture(snap.to_node(), None).save_to_png(sys.argv[1])
    print("screenshot", sys.argv[1])

# showing the page again rebuilds the lists (new SUPER+Q apps appear) without duplicates
d = json.load(open(SEEN))
d["apps"]["newapp"] = {"name": "New App", "last": time.time(), "count": 1}
json.dump(d, open(SEEN, "w"))
win.set_visible(False); spin(200); win.set_visible(True); spin(500)
keys_now = [r.key for r in rows(cr.app_list)]
want = set(PC._rule_map(rules(), "apps")) | set(json.load(open(SEEN))["apps"])
check(set(keys_now) == want and len(set(keys_now)) == len(keys_now) and keys_now[0] == "newapp",
      f"re-shown page = file contents, newest first, no duplicates: {keys_now}")

# Revert puts the file back as it was when the page first wrote it
page._revert(None)
spin(400)
check(rules() == {"default": "ask", "apps": {"obsidian": "close"}}, f"revert restores: {rules()}")
check({r.key: r.drop.get_selected() for r in rows(cr.app_list)}.get("obsidian") == 2,
      "list rebuilt after revert")

check((md5(LIVE_RULES), md5(LIVE_SEEN)) == live_before, "live files untouched")
print("FAILED:" if fails else "all passed", *fails, sep="\n  " if fails else "")
sys.exit(1 if fails else 0)
