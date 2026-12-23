#!/usr/bin/env python3
"""Drive the staged Terminal page (preview + Apply/Discard + design editors) under Xvfb against
temp copies of every file it touches. Run from ~/.config/controlpanel:

  env -u HYPRLAND_INSTANCE_SIGNATURE GDK_BACKEND=x11 \
      xvfb-run -a -s "-screen 0 1100x1300x24" python3 tests/gui_terminal.py [shot.png]

Safe by construction: fish design, abbreviations, fastfetch config, keybinds and foot.ini are
temp copies; backups go to a temp dir; the `hyprland` apply action (hyprctl reload) is stubbed.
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
import terminal_design as T  # noqa: E402
import schema as S  # noqa: E402
import pages_terminal as PT  # noqa: E402
from app import Page  # noqa: E402

TMP = tempfile.mkdtemp(prefix="term-gui-")
LIVE = {"DESIGN": T.DESIGN, "ABBRS": T.ABBRS, "FF": T.FF, "KEYS": T.KEYS, "FOOT": T.FOOT}
for name, src in LIVE.items():
    dst = os.path.join(TMP, os.path.basename(src))
    shutil.copy(src, dst)
    setattr(T, name, dst)
shutil.copytree(os.path.join(os.path.dirname(LIVE["FF"]), "logos"), os.path.join(TMP, "logos"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_terminal_design import shipped_box  # noqa: E402
shipped_box(T.FF)                                  # shipped lines, not the user's live colours
T.LOGOS = os.path.join(TMP, "logos")
B.BACKUP_ROOT = os.path.join(TMP, "backups")
B.ACTIONS["hyprland"] = lambda: "stub reload"
PT.DesignEditor.files = (T.DESIGN, T.ABBRS, T.FF, T.KEYS)
ORIG = {n: open(getattr(T, n), encoding="utf-8").read() for n in LIVE}
LIVE_MD5 = {p: open(p, "rb").read() for p in LIVE.values()}

sections = dict(S.PAGES)["Terminal"]
for _sec, rows in sections:                       # foot rows -> the temp foot.ini
    for st in rows:
        for b in (st.backend, getattr(st.backend, "_key", None)):
            if b is not None:
                b.path, b.files = T.FOOT, (T.FOOT,)

fails = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(cond, secs=5.0):
    end = time.time() + secs
    ctx = GLib.MainContext.default()
    while time.time() < end:
        while ctx.pending():
            ctx.iteration(False)
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def now(n):
    return open(getattr(T, n), encoding="utf-8").read()


def unchanged():
    return all(now(n) == ORIG[n] for n in LIVE)


win = Gtk.Window(title="term-gui-test", default_width=1000, default_height=1250)
win.add_css_class("cp")
prov = Gtk.CssProvider()
design.load(prov, os.path.join(HERE, "style.css"), "settings")
Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                          Gtk.STYLE_PROVIDER_PRIORITY_USER)
page = Page("Terminal", sections, PT.DesignEditor, staged=True)
frame = PT.TerminalFrame(page)
win.set_child(frame)
win.present()
ed, pv = page.header_w, frame.preview

check("page loads with nothing pending", pump(lambda: pv._body != "") and not page.pending)
check("preview shows the real prompt", "PREDATOR" in pv._body and os.environ.get("USER", "") in pv._body)
check("preview shows the info box", "kernel" in pv._body and "╭" in pv._body)
check("design files are in Revert's list", set(PT.DesignEditor.files) <= set(page.files))

# --- edits are held, the preview follows, no file changes
ed.entries["td_prompt_label"].set_text("ZZTOP")
check("prompt word staged", pump(lambda: "td.design" in page.pending))
check("preview shows ZZTOP", pump(lambda: "ZZTOP" in pv._body))
mem = next(i for i, l in enumerate(ed.fetch["lines"]) if l.get("id") == "mem")
row = ed.lines_box.get_first_child()
for _ in range(mem):
    row = row.get_next_sibling()
row.get_first_child().set_active(False)
check("mem line off staged", pump(lambda: "td.fetch" in page.pending))
check("preview drops the mem line", pump(lambda: " mem" not in pv._body))
ed._add_line()
check("own line shows in preview", pump(lambda: "SUPER+D dashboard" in pv._body))
ed._add_abbr()
last = ed.abbr_box.get_last_child()
we = last.get_first_child()
ee = we.get_next_sibling().get_next_sibling()
we.set_text("dash")
ee.set_text("~/.config/taskbar/dashboard --toggle")
check("short-word staged", pump(lambda: "td.abbrs" in page.pending))
ed.key_dd["$mainMod"].set_selected([v for v, _l in T.KEY_CHOICES].index("plain"))
check("key change staged", pump(lambda: "td.key.$mainMod" in page.pending))
ed.col_dd["td_c_path"].set_selected(T.COLOURS.index("brmagenta"))
check("prompt colour goes into the design draft",
      pump(lambda: ed.draft_design()["td_c_path"] == "brmagenta"))
check("preview draws the folder in bright magenta",
      pump(lambda: f'#{T.foot_palette()[13]}" weight="bold">~' in pv._body), pv._body[-400:])
page.rows["tsize"].control.set_value(11)
check("foot row staged", pump(lambda: "tsize" in page.pending))
check("strip names what changed", pump(lambda: frame.title.get_text() ==
      "Unsaved: prompt / startup, logo & info box, short-words, SUPER + Enter, text size"),
      frame.title.get_text())
check("strip uses the panel's primary button", frame.apply.has_css_class("primary")
      and frame.apply.get_visible() and frame.discard.get_visible()
      and not frame.keep_btn.get_visible())
check("no file written while editing", unchanged())

if len(sys.argv) > 1:                              # the preview with the edits, for the user
    pump(lambda: False, 0.6)
    paint = Gtk.WidgetPaintable.new(frame)
    snap = Gtk.Snapshot()
    paint.snapshot(snap, frame.get_width(), frame.get_height())
    tex = win.get_native().get_renderer().render_texture(snap.to_node(), None)
    tex.save_to_png(sys.argv[1])
    print("screenshot:", sys.argv[1])

# --- leaving with unsaved changes: asked inline in the strip, no dialog window
went = []
frame.ask_unsaved(lambda: went.append("continued"))
check("strip asks inline", frame.title.get_text() == "Save your terminal changes first?"
      and frame.keep_btn.get_visible() and frame.apply.get_label() == "Apply and continue"
      and not frame.hide_btn.get_visible())
frame._keep_editing()
check("Keep editing keeps the draft and drops the question",
      bool(page.pending) and frame.title.get_text().startswith("Unsaved:") and not went)

# --- Discard
frame._discard()
check("Discard empties the draft", not page.pending and unchanged())
check("Discard restores the widgets", ed.entries["td_prompt_label"].get_text() == "PREDATOR"
      and page.rows["tsize"].value() == 8.0)
check("preview back to PREDATOR", pump(lambda: "PREDATOR" in pv._body and "ZZTOP" not in pv._body))

# --- line colours: ●●● Colours button → popover with Icon / Label / Value pickers
kern = next(i for i, l in enumerate(ed.fetch["lines"]) if l.get("id") == "kernel")
row = ed.lines_box.get_first_child()
for _ in range(kern):
    row = row.get_next_sibling()
cbtn = row.get_first_child()
while cbtn is not None and not isinstance(cbtn, Gtk.MenuButton):
    cbtn = cbtn.get_next_sibling()
grid = cbtn.get_popover().get_child()
dds = {p: grid.get_child_at(1, r) for r, p in enumerate(T.PARTS)}
check("popover has Icon / Label / Value pickers",
      all(isinstance(d, Gtk.DropDown) for d in dds.values()))
check("built nothing pending", not page.pending)
vals = [v for v, _l in T.colour_choices("{$2}", "{$2}")]
check("kernel value picker shows the shipped colour",
      vals[dds["value"].get_selected()] == "{$2}")
red_hex = T.foot_palette()[9]
had_red = f"#{red_hex}" in pv._body
cbtn.popup()
dds["value"].set_selected(vals.index("brred"))
check("value colour staged", pump(lambda: "td.fetch" in page.pending))
check("draft holds the colour",
      ed.draft_fetch()["lines"][kern]["colours"] == {"icon": "{$2}", "label": "", "value": "brred"})
check("preview draws the kernel value in bright red",
      pump(lambda: f"#{red_hex}" in pv._body) and not had_red)
check("button dots follow", red_hex in cbtn.get_child().get_label())
check("still no file written", unchanged())
dots = __import__("re").findall(r'foreground="#([0-9a-f]{6})">●', cbtn.get_child().get_label())
check("Default label dot uses the key colour", dots[1:2] == [T.key_hex(T.foot_palette())], str(dots))
cbtn.popdown()
frame._discard()
# --- an off line can't be coloured (it isn't in the file, the colour could not be saved)
row = ed.lines_box.get_first_child()
for _ in range(next(i for i, l in enumerate(ed.fetch["lines"]) if l.get("id") == "mem")):
    row = row.get_next_sibling()
msw, mbtn = row.get_first_child(), row.get_first_child()
while not isinstance(mbtn, Gtk.MenuButton):
    mbtn = mbtn.get_next_sibling()
check("on line: colours button active", mbtn.get_sensitive())
msw.set_active(False)
check("off line: colours button greyed", not mbtn.get_sensitive()
      and "Turn the line on" in mbtn.get_tooltip_text())
msw.set_active(True)
check("on again: active", mbtn.get_sensitive())
frame._discard()
check("Discard drops the colour", not page.pending and unchanged()
      and ed.fetch["lines"][kern]["colours"]["value"] == "{$2}")

# --- Apply
ed.entries["td_prompt_label"].set_text("ARCH")
ed._add_line()
ed.key_dd["$mainMod SHIFT"].set_selected([v for v, _l in T.KEY_CHOICES].index("off"))
page.rows["talpha"].control.set_value(90)
pump(lambda: len(page.pending) == 4)
frame._apply()
check("Apply writes everything", pump(lambda: not page.pending))
check("design file: label", "set -g td_prompt_label 'ARCH'" in now("DESIGN"))
check("fastfetch: own line", "SUPER+D dashboard │" in now("FF"))
check("keybinds: SHIFT line off", "# bind = $mainMod SHIFT, Return" in now("KEYS"))
check("foot: alpha", " alpha=0.9\n" in now("FOOT"))
check("abbrs untouched (not edited this round)", now("ABBRS") == ORIG["ABBRS"])
check("status says saved", pump(lambda: frame.status.get_text().startswith("✓")))
check("widgets re-read after Apply", ed.entries["td_prompt_label"].get_text() == "ARCH")

check("no-change strip hides Apply / Discard", not frame.apply.get_visible()
      and frame.title.get_text() == "No unsaved changes")

# --- an edit made while Apply is still writing stays pending (not swallowed by the save)
ed.entries["td_prompt_label"].set_text("FIRST")
pump(lambda: "td.design" in page.pending)
slow_write, gate = page.pending["td.design"][0], []

def held_write():
    while not gate:
        time.sleep(0.02)
    slow_write()
page.pending["td.design"] = (held_write, "terminal")
frame._apply()
ed.entries["td_prompt_label"].set_text("SECOND")          # typed during the save
pump(lambda: page.pending.get("td.design", (None,))[0] is not held_write)
gate.append(1)
pump(lambda: not frame._saving)
check("edit during Apply stays pending", "td.design" in page.pending
      and ed.entries["td_prompt_label"].get_text() == "SECOND", str(list(page.pending)))
frame._apply()
check("…and saves on the next Apply", pump(lambda: "'SECOND'" in now("DESIGN") and not page.pending))

# --- Apply-and-continue from the inline question
ed.entries["td_prompt_label"].set_text("ARCH")
pump(lambda: "td.design" in page.pending)
frame.ask_unsaved(lambda: went.append("after-apply"))
frame._apply()
check("Apply and continue saves, then continues", pump(lambda: went == ["after-apply"])
      and not page.pending)
ed.entries["td_prompt_label"].set_text("GONE")
pump(lambda: "td.design" in page.pending)
frame.ask_unsaved(lambda: went.append("after-discard"))
frame._discard()
check("Discard and continue drops the draft, then continues",
      went[-1] == "after-discard" and not page.pending and "'ARCH'" in now("DESIGN"))

# --- a write that fails keeps the draft
ed.entries["td_prompt_label"].set_text("BROKEN")
pump(lambda: "td.design" in page.pending)
saved = T.DESIGN
T.DESIGN = os.path.join(TMP, "missing", "x.fish")      # the write will fail
frame._apply()
check("failed Apply keeps the change pending", pump(lambda: frame.status.get_text().startswith("✗"))
      and "td.design" in page.pending)
T.DESIGN = saved
frame._discard()

# --- Revert (session backups)
page._revert(None)
check("Revert restores every file byte-for-byte", pump(lambda: unchanged()),
      str([n for n in LIVE if now(n) != ORIG[n]]))
check("live files untouched", all(open(p, "rb").read() == b for p, b in LIVE_MD5.items()))

shutil.rmtree(TMP)
print(f"\n{'ALL PASSED' if not fails else 'FAILED: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
