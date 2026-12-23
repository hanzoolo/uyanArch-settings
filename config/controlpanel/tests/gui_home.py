#!/usr/bin/env python3
"""Home screen + navigation of the real Settings window under Xvfb (2026-12-13): user card,
the terminal-style info box, 3-column tiles, Back / breadcrumb / Esc chain, old page names, tabs, the "More
options" drawers and search landing on rows inside them. Run from ~/.config/controlpanel:

  xvfb-run -a -s "-screen 0 1400x900x24" env GDK_BACKEND=x11 python3 tests/gui_home.py [dir]

The window goes to Xvfb (GDK_BACKEND=x11) under its own app id, never the live Settings. No row
is edited and Lock now is never pressed (its command is swapped for `true`); the files the rows
read are compared byte for byte at the end. With [dir], screenshots land there.
"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["GSK_RENDERER"] = "cairo"
TMP = tempfile.mkdtemp(prefix="cp-home-")
OUT = sys.argv[1] if len(sys.argv) > 1 else None

WATCH = [os.path.expanduser(p) for p in (
    "~/.config/mako/config", "~/.config/hypr/variables.conf", "~/.config/hypr/hyprland.conf",
    "~/.local/state/waybar-autohide/state.json", "~/.local/state/cursor-motion/state.json",
    "~/.config/foot/foot.ini", "~/.config/hypr/hypridle.conf", "~/.config/hypr/hyprlock.conf",
    "~/.config/taskbar/dashboard.json", "~/.local/state/waybar-look/state.json",
    "~/.local/state/nightlight/state.json")]
BEFORE = {p: open(p, "rb").read() for p in WATCH if os.path.isfile(p)}

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
import schema as S  # noqa: E402

S.find("locknow").cmd = ["true"]          # the quick action must never lock the real screen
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


def walk(w, pred, out):
    if pred(w):
        out.append(w)
    c = w.get_first_child()
    while c is not None:
        walk(c, pred, out)
        c = c.get_next_sibling()
    return out


def shot(win, name):
    if not OUT:
        return
    pump(secs=0.4)
    root = win.get_child()
    snap = Gtk.Snapshot()
    bg = Gdk.RGBA()
    bg.parse("#0f0f0f")
    snap.append_color(bg, Graphene.Rect().init(0, 0, root.get_width(), root.get_height()))
    win.snapshot_child(root, snap)
    node = snap.to_node()
    win.get_renderer().render_texture(
        node, Graphene.Rect().init(0, 0, root.get_width(), root.get_height())).save_to_png(
        os.path.join(OUT, name + ".png"))


def crumbs(win):
    return [w.get_label() for w in walk(win.crumbs, lambda w: isinstance(w, (Gtk.Label, Gtk.Button))
                                        and not w.has_css_class("crumb-sep")
                                        and w.get_parent() is win.crumbs, [])]


def key(win, kv, state=0):
    return win._key(None, kv, 0, state)


def inner(win, name):
    w = win.stack.get_child_by_name(name)
    return getattr(w, "inner_page", w)


def visible(win):
    return win.stack.get_visible_child_name()


app = Gtk.Application(application_id="dev.test.cphome")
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
    print("home")
    check("opens on Home", visible(win) == S.HOME_PAGE, visible(win))
    check("no Back on Home", not win.back_btn.get_visible())
    check("breadcrumb is 'Settings' on Home", crumbs(win) == ["Settings"], str(crumbs(win)))
    tiles = walk(win.home, lambda w: w.has_css_class("home-tile"), [])
    names = [t.page_name for t in tiles]
    check("one tile per section, in order, no 'Other'", names == S.SECTION_NAMES, str(names))
    check("no group headings on Home", not walk(win.home, lambda w: w.has_css_class("home-group"), []))
    check("every section's pages exist", all(win.stack.get_child_by_name(p)
                                            for sec in names for p in S.section_pages(sec)))
    check("side panel hidden on Home", not win.side.get_visible())
    check("card headers and page buttons take keyboard focus",
          all(t.head.get_focusable() and all(b.get_focusable() for _p, b in t.subs) for t in tiles))
    check("each card lists its section's pages, in order",
          all([p for p, _b in t.subs] == S.section_pages(t.page_name) for t in tiles),
          str({t.page_name: [p for p, _b in t.subs] for t in tiles}))
    import pages_home as PH
    import terminal_design as T
    want = [ln["id"] for ln in T.read_fetch()["lines"] if ln.get("kind") == "builtin" and ln.get("on")]
    check("info box = the terminal's lines, in order, + look",
          [i for i in win.home.info_ids] == want + ["look"], str(win.home.info_ids))
    info = win.home.info
    check("info values filled in by the worker",
          pump(lambda: all(lab.get_text() != "…" for lab, _c in info.values()), 8),
          str({k: lab.get_text() for k, (lab, _c) in info.items()}))
    print("    info:", {k: lab.get_text() for k, (lab, _c) in info.items()})
    check("kernel row shows the kernel", info["kernel"][0].get_text() == os.uname().release)
    check("value colours follow the terminal (cyan kernel)",
          info["kernel"][1] == T.colour_hex("cyan", T.foot_palette(), T.read_constants())
          or win.home.info_ids[0] != "kernel", str(info["kernel"][1]))
    check("no status chips left", not hasattr(win.home, "chips")
          and not walk(win.home, lambda w: w.has_css_class("home-chip"), []))
    pump(secs=0.3)
    widths = [t.get_width() for t in tiles]
    grid = win.home.grid
    flow_w = grid.get_width()
    cols = {grid.query_child(t)[0] for t in tiles}
    check("three cards per row, equal, about a third of the width",
          cols == {0, 1, 2} and len(set(widths)) == 1 and 0.28 < widths[0] / flow_w < 0.34,
          f"{widths[:3]} of {flow_w}")
    heights = [t.get_height() for t in tiles]
    scroller_h = win.home.get_height()
    bottom = tiles[-1].translate_coordinates(win.home, 0, tiles[-1].get_height())
    check("no scrolling needed at 1360×820", win.home.get_vadjustment().get_upper()
          <= win.home.get_vadjustment().get_page_size() + 1,
          f"{win.home.get_vadjustment().get_upper()} > {win.home.get_vadjustment().get_page_size()}")
    check("cards fill the window: equal heights, last row ends near the bottom",
          max(heights) - min(heights) <= 1 and bottom is not None and 0 <= scroller_h - bottom[1] < 60,
          f"heights {set(heights)}, bottom {bottom and round(bottom[1])} of {scroller_h}")
    import subprocess
    up = subprocess.run(["uptime", "-p"], capture_output=True, text=True).stdout.strip()
    mine = PH._uptime()                               # same minute, or the minute just turned
    check("uptime worded like `uptime -p`", up == "up " + mine or mine.split()[1:] == up.split()[2:]
          or pump(lambda: "up " + PH._uptime() == up, 0.1), f"{mine!r} vs {up!r}")
    check("avatar area has a picture or initials", win.home.avatar.get_first_child() is not None)
    shot(win, "home")

    print("tile -> section, side panel, back, breadcrumb")
    tiles[0].head.emit("clicked")                          # Display
    pump(secs=0.3)
    check("Display tile opens its first page (Screens)", visible(win) == "Display", visible(win))
    check("side panel shows the Display section", win.side.get_visible()
          and win.side.get_visible_child_name() == "Display")
    rows = walk(win.side.get_visible_child(), lambda w: isinstance(w, Gtk.ListBoxRow), [])
    check("side panel lists the section's pages", [r.page_name for r in rows]
          == S.section_pages("Display"), str([r.page_name for r in rows]))
    check("current page selected in the side panel", rows[0].is_selected())
    check("breadcrumb Home › Display › Screens", crumbs(win) == ["Home", "Display", "Screens"],
          str(crumbs(win)))
    shot(win, "display-screens")
    rows[1].get_parent().emit("row-activated", rows[1])   # Night light
    pump(secs=0.3)
    check("side-panel row switches page", visible(win) == "Night light" and rows[1].is_selected())
    check("Back shown on a page", win.back_btn.get_visible())
    tiles[4].head.emit("clicked")                          # Power
    pump(secs=0.3)
    check("Power tile opens Sleep & lock", visible(win) == "Sleep & lock", visible(win))
    check("breadcrumb Home › Power › Sleep & lock",
          crumbs(win) == ["Home", "Power", "Sleep & lock"], str(crumbs(win)))
    win.back_btn.emit("clicked")
    pump(secs=0.3)
    check("Back returns Home", visible(win) == S.HOME_PAGE)
    fan = dict(tiles[4].subs)["Fan"]
    fan.emit("clicked")                                    # a page button on a card
    pump(secs=0.3)
    check("a card's page button opens that page directly",
          visible(win) == "Fan" and crumbs(win) == ["Home", "Power", "Fan"], str(crumbs(win)))
    win.go_home()
    pump(secs=0.2)
    win.open_page("Updates")
    pump(secs=0.2)
    grp = [w for w in walk(win.crumbs, lambda w: isinstance(w, Gtk.Button), []) if w.get_label() == "System"]
    check("section crumb is a button", len(grp) == 1)
    if grp:
        grp[0].emit("clicked")
        pump(secs=0.3)
        check("section crumb opens the section's first page", visible(win) == S.first_page("System"))

    print("keys")
    win.open_page("Input")
    pump(secs=0.2)
    key(win, Gdk.KEY_Escape)
    pump(secs=0.2)
    check("Esc on a page goes Home (window stays)", visible(win) == S.HOME_PAGE and win.get_visible())
    win.open_page("Display")
    key(win, Gdk.KEY_Left, Gdk.ModifierType.ALT_MASK)
    pump(secs=0.2)
    check("Alt+Left goes back", visible(win) == S.HOME_PAGE)

    print("old names, sections and tabs")
    for old, page in (("Fan", "Fan"), ("Lock & screen-off", "Sleep & lock"),
                      ("Power & sleep", "Sleep & lock"), ("Power & cooling", "Performance"),
                      ("Audio", "Sound"), ("Storage", S.APPS_PAGE), ("System", "About"),
                      ("Apps", "Terminal"), ("Devices & network", "Input")):
        win.open_page(old)
        pump(secs=0.2)
        check(f"--page {old!r} -> {page}", visible(win) == page, visible(win))
    for page, n in (("Waybar", 4), ("Dashboard", 4)):
        p = inner(win, page)
        tabs = []
        c = p.tab_stack.get_first_child() if p.tab_stack else None
        while c is not None:
            tabs.append(p.tab_stack.get_page(c).get_name())
            c = c.get_next_sibling()
        check(f"{page}: {n} tabs", len(tabs) == n and tabs == [t for t, _ in S.PAGE_TABS[page]],
              str(tabs))
    win.open_page("Fan")
    pump(secs=0.3)
    check("Fan is its own page with the NBFC panel",
          bool(walk(win.stack.get_child_by_name("Fan"), lambda w: type(w).__name__ == "FanPanel", [])))
    shot(win, "power-fan")
    pw = inner(win, "Performance")
    win.open_page("Performance")
    pump(secs=0.3)
    check("live meters head the Performance page", pw.header_w is not None
          and type(pw.header_w).__name__ == "Monitor")
    shot(win, "power-performance")

    print("more options")
    wb = inner(win, "Waybar")
    rev, btn = wb._drawer_of["wb_solid"]
    check("Contrast drawer closed with a count", not rev.get_reveal_child()
          and btn.get_label() == "More options (4)", btn.get_label())
    check("plain rows stay outside drawers", "wb_faded" not in wb._drawer_of
          and wb.rows["wb_faded"].get_parent() is not rev.get_child())
    btn.emit("clicked")
    pump(secs=0.1)
    check("button opens the drawer", rev.get_reveal_child() and btn.get_label() == "Fewer options")
    btn.emit("clicked")
    check("and closes it", not rev.get_reveal_child())

    print("search / --find landing")
    win.open_page(S.HOME_PAGE)
    win.find_setting("autohide")
    pump(lambda: wb.rows["autohide"].control.has_focus(), 3)
    check("--find autohide: Waybar › Position, row focused",
          visible(win) == "Waybar" and wb.tab_stack.get_visible_child_name() == "Position"
          and wb.rows["autohide"].control.has_focus())
    shot(win, "waybar-position")
    ls = inner(win, "Lock screen")
    win.find_setting("blurp")
    pump(lambda: ls.rows["blurp"].get_mapped(), 3)
    check("advanced row: drawer opened and row shown", visible(win) == "Lock screen"
          and ls._drawer_of["blurp"][0].get_reveal_child() and ls.rows["blurp"].get_mapped())
    shot(win, "lock-screen-more")
    win.search.set_text("blur passes")
    pump(lambda: visible(win) == A.SEARCH_PAGE, 2)
    check("typing a search shows results", visible(win) == A.SEARCH_PAGE)
    check("breadcrumb Home › Search", crumbs(win) == ["Home", "Search"], str(crumbs(win)))
    key(win, Gdk.KEY_Escape)
    pump(lambda: visible(win) == "Lock screen", 2)
    check("Esc clears the search, back to the page", visible(win) == "Lock screen", visible(win))

    print("card")
    win.open_page(S.HOME_PAGE)
    win.home.id_btn.emit("clicked")
    pump(secs=0.2)
    check("card opens Profile", visible(win) == S.PROFILE_PAGE)
    check("Profile breadcrumb", crumbs(win) == ["Home", "Account", "Profile"], str(crumbs(win)))
    win.open_page(S.HOME_PAGE)
    win._snapshot()
    pump(secs=0.5)
    check("Take snapshot opens Snapshots (creates nothing)", visible(win) == "Snapshots")

    print("unsaved Terminal")
    term = win.stack.get_child_by_name("Terminal")
    win.open_page("Terminal")
    pump(secs=0.2)
    term.inner_page.pending["__test__"] = (lambda: None, None)
    win.go_home()
    pump(secs=0.3)
    check("leaving a dirty Terminal stays and asks", visible(win) == "Terminal")
    term.inner_page.pending.clear()
    term.inner_page.draft_changed()
    win.go_home()
    pump(secs=0.3)
    check("clean Terminal lets you go Home", visible(win) == S.HOME_PAGE, visible(win))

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
