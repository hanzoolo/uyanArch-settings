"""Settings → Terminal: a live mini preview, an Apply / Discard bar, and the startup-design
editors (logo + info box, prompt, command short-words, terminal keys).

The page is staged (app.Page(staged=True)): nothing is written while you edit. Every change is
held in page.pending, the preview re-renders from the draft, and Apply writes it all
(terminal_design.py for the design files, backends for the foot rows). Discard re-reads the files.

The preview is the real thing: fastfetch and fish_prompt run on draft copies of the files
(terminal_design.render_*), and the ANSI they print is drawn in foot's font, size, padding,
opacity and the active look's palette, over the current wallpaper.
"""

import copy
import os
import re
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

import backends as B  # noqa: E402
import preview_data as D  # noqa: E402
import terminal_design as T  # noqa: E402

PT_PX = 96 / 72              # GTK draws 1 pt as 96/72 px at scale 1
CURSOR_GLYPH = {"beam": "▏", "block": "█", "underline": "▁", "hollow": "▯"}


def _rgba(hexstr, alpha=1.0):
    c = Gdk.RGBA()
    c.parse("#" + hexstr)
    c.alpha = alpha
    return c


def _current_wallpaper():
    """Path awww shows on the first output (same query as looks.current_wallpaper), as the
    screen-sized cached copy (preview_data.wallpaper_small): the CSS backdrop decoded the full
    image (341 ms for 4625x2600) on the GTK thread at every redraw of the preview. Called from
    the preview's worker thread."""
    try:
        out = subprocess.run(["awww", "query"], capture_output=True, text=True, timeout=3).stdout
        m = re.search(r"image: (\S.*)", out)
        return D.wallpaper_small(m.group(1).strip()) if m else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _setting(label, hint="", control=None):
    """A row that looks like app.Row: label + hint on the left, control on the right."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    box.add_css_class("setting")
    top = Gtk.Box(spacing=12)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
    lab = Gtk.Label(label=label, xalign=0, wrap=True)
    lab.add_css_class("setting-label")
    text.append(lab)
    if hint:
        h = Gtk.Label(label=hint, xalign=0, wrap=True)
        h.add_css_class("hint")
        text.append(h)
    top.append(text)
    if control is not None:
        control.set_valign(Gtk.Align.CENTER)
        top.append(control)
    box.append(top)
    return box


def _section(title):
    t = Gtk.Label(label=title.upper(), xalign=0)
    t.add_css_class("section-title")
    return t


def _clear(box):
    child = box.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def _icon_button(icon, tip, cb):
    b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER)
    b.add_css_class("flat")
    b.connect("clicked", lambda _b: cb())
    return b


# =============================================================================== preview
class TerminalPreview(Gtk.Box):
    """A terminal-shaped card showing the draft: fastfetch + prompt + cursor."""

    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.page = page
        self._timer, self._gen, self._blink, self._blink_on = 0, 0, 0, True
        self.prov = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER + 5)
        self.backdrop = Gtk.Box(halign=Gtk.Align.START)
        self.backdrop.add_css_class("td-backdrop")
        self.card = Gtk.Box()
        self.card.add_css_class("td-card")
        # a Label, not a TextView: a TextView outside a scrollable asks for zero width
        self.view = Gtk.Label(xalign=0, yalign=0, use_markup=True, selectable=False)
        self.view.add_css_class("td-text")
        self._body, self._cursor, self._wrap = "", ("█", "ffffff"), ("", "")
        self.card.append(self.view)
        self.backdrop.append(self.card)
        # fills the page width; scrolls sideways only when a big font makes the card wider
        # (never widens the Settings window)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                    vscrollbar_policy=Gtk.PolicyType.NEVER,
                                    propagate_natural_height=True, hexpand=True,
                                    child=self.backdrop)
        self.append(scroll)
        self.note = Gtk.Label(xalign=0, wrap=True)
        self.note.add_css_class("hint")
        self.append(self.note)
        page.draft_listeners.append(self.refresh)
        self.connect("map", lambda *_: self._start_blink())
        self.connect("unmap", lambda *_: self._stop_blink())
        self.refresh()

    # -- gather the draft (GTK thread) -------------------------------------------------
    def _row(self, sid, default):
        r = self.page.rows.get(sid)
        try:
            return r.value() if r is not None and r._ok else default
        except Exception:
            return default

    def refresh(self):
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(250, self._render)

    def _render(self):
        self._timer = 0
        ed = self.page.header_w
        if ed is None:
            return False
        look = {
            "font": self._row("tfont", "monospace"), "size": float(self._row("tsize", 10)),
            "letter": float(self._row("tletter", 0)), "line": float(self._row("tline", 0)),
            "bold": self._row("tbold", "no"), "alpha": float(self._row("talpha", 100)) / 100,
            "padx": int(self._row("tpadx", 10)), "pady": int(self._row("tpady", 10)),
            "cursor": self._row("tcursor", "block"), "blink": bool(self._row("tblink", False)),
        }
        design, fetch = ed.draft_design(), ed.draft_fetch()
        self._gen += 1
        gen = self._gen

        def work():
            pal = T.foot_palette()
            wall = _current_wallpaper()
            try:
                prompt = T.render_prompt(design)
                box = ""
                if design.get("td_show_box", "yes") != "no" and fetch is not None:
                    box = T.render_fetch_output(T.render_fetch(fetch))
                err = ""
            except Exception as e:  # never break the page over a preview
                prompt, box, err = "", "", f"preview failed: {e}"
            GLib.idle_add(self._show, gen, look, pal, wall, box, prompt, err)

        threading.Thread(target=work, daemon=True).start()
        return False

    # -- draw (GTK thread) --------------------------------------------------------------
    @staticmethod
    def _span(text, fg, bold, pal, bold_bright):
        if isinstance(fg, int) and bold and bold_bright and fg < 8:
            fg += 8
        hexc = pal["foreground"] if fg is None else (fg if isinstance(fg, str) else T.colour_256(fg, pal))
        w = ' weight="bold"' if bold else ""
        return f'<span foreground="#{hexc}"{w}>{GLib.markup_escape_text(text)}</span>'

    def _compose(self):
        glyph, colour = self._cursor
        alpha = "100%" if self._blink_on else "0%"
        cur = (f'<span foreground="#{colour}" fgalpha="{alpha}">'
               f'{GLib.markup_escape_text(glyph)}</span>')
        self.view.set_markup(self._wrap[0] + self._body + cur + self._wrap[1])

    def _show(self, gen, look, pal, wall, box, prompt, err):
        if gen != self._gen:
            return False                       # a newer draft is already rendering
        fam = look["font"].replace('"', "")
        bg = _rgba(pal["background"], look["alpha"])
        css = (f".td-card {{ background-color: rgba({int(bg.red*255)},{int(bg.green*255)},"
               f"{int(bg.blue*255)},{bg.alpha:.2f}); padding: {look['pady']}px {look['padx']}px;"
               f" border-radius: 6px; }}\n"
               f".td-card .td-text {{ background: transparent;"
               f" color: #{pal['foreground']}; font-family: \"{fam}\", monospace;"
               f" font-size: {look['size']:g}pt; }}\n"
               ".td-backdrop { padding: 18px; border-radius: 8px; background-color: #222; }\n")
        if wall and os.path.isfile(wall):
            css += (f".td-backdrop {{ background-image: url(\"{GLib.filename_to_uri(wall, None)}\");"
                    " background-size: cover; background-position: center; }\n")
        self.prov.load_from_string(css)

        bold_bright = look["bold"] in ("yes", "palette-based")
        self._body = "".join(self._span(t, fg, b, pal, bold_bright)
                             for t, fg, b in T.parse_ansi(box) + T.parse_ansi(prompt))
        self._cursor = (CURSOR_GLYPH.get(look["cursor"], "█"), pal["foreground"])

        # spacing knobs on everything: letter spacing in Pango units, line height as a factor
        attrs = [f'letter_spacing="{int(look["letter"] * PT_PX * Pango.SCALE)}"']
        if look["line"] > 0:
            fd = Pango.FontDescription.from_string(f"{fam} {look['size']:g}")
            m = self.view.get_pango_context().get_metrics(fd, None)
            natural = (m.get_ascent() + m.get_descent()) / Pango.SCALE
            if natural > 0:
                attrs.append(f'line_height="{(look["line"] * PT_PX) / natural:.3f}"')
        self._wrap = (f"<span {' '.join(attrs)}>", "</span>")

        self._blinking = look["blink"]
        self._blink_on = True
        self._compose()
        self.note.set_text(err or "Live preview of a new terminal window with these settings "
                                  "(your look's colours, real fastfetch and prompt output).")
        return False

    def _start_blink(self):
        if not self._blink:
            self._blink = GLib.timeout_add(500, self._tick)

    def _stop_blink(self):
        if self._blink:
            GLib.source_remove(self._blink)
            self._blink = 0

    def _tick(self):
        if getattr(self, "_blinking", False):
            self._blink_on = not self._blink_on
            if self._body:
                self._compose()
        elif not self._blink_on:
            self._blink_on = True
            self._compose()
        return True


# =============================================================================== frame
class TerminalFrame(Gtk.Box):
    """Preview + an inline Apply / Discard strip above the scrolling staged page.

    The strip uses the panel's inline-confirm pattern (Display's refresh-rate Keep / Revert,
    Dashboard's Reset): a .setting box, a .setting-label line, a .hint line, the recommended
    choice as a .primary button and the others plain. There is no separate dialog window:
    leaving the page or closing Settings with unsaved changes brings you back here, and the
    strip asks (ask_unsaved)."""

    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.inner_page = page
        self._then = None          # set while asking: what to do after Apply / Discard
        self._saving = False
        self._had = False          # pending before the last update (clears an old status line)
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=14, margin_start=24, margin_end=24, margin_bottom=8)
        self.preview = TerminalPreview(page)
        self.revealer = Gtk.Revealer(reveal_child=True, child=self.preview,
                                     transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        top.append(self.revealer)

        self.strip = Gtk.Box(spacing=10)
        self.strip.add_css_class("setting")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True,
                       valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(xalign=0, wrap=True)
        self.title.add_css_class("setting-label")
        self.detail = Gtk.Label(xalign=0, wrap=True)
        self.detail.add_css_class("hint")
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("status")
        self.status.set_visible(False)
        for w in (self.title, self.detail, self.status):
            text.append(w)
        self.hide_btn = Gtk.ToggleButton(label="Hide preview", valign=Gtk.Align.CENTER)
        self.hide_btn.connect("toggled", lambda b: self.revealer.set_reveal_child(not b.get_active()))
        self.keep_btn = Gtk.Button(label="Keep editing", valign=Gtk.Align.CENTER)
        self.keep_btn.connect("clicked", lambda _b: self._keep_editing())
        self.discard = Gtk.Button(label="Discard", valign=Gtk.Align.CENTER)
        self.discard.connect("clicked", lambda _b: self._discard())
        self.apply = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
        self.apply.add_css_class("primary")
        self.apply.connect("clicked", lambda _b: self._apply())
        for w in (text, self.hide_btn, self.keep_btn, self.discard, self.apply):
            self.strip.append(w)
        top.append(self.strip)
        self.append(top)
        page.set_vexpand(True)
        self.append(page)
        page.draft_listeners.append(self._update)
        self._update()

    def changed_names(self):
        """What is pending, in words: 'prompt / startup, text size'."""
        keys = {"td.design": "prompt / startup", "td.fetch": "logo & info box",
                "td.abbrs": "short-words"}
        keys.update({"td.key." + m: lab for m, lab in T.KEY_COMBOS})
        out = []
        for k in self.inner_page.pending:
            if k in keys:
                out.append(keys[k])
                continue
            row = self.inner_page.rows.get(k)
            name = (row.st.label if row else k).replace("Terminal ", "").replace(" in the terminal", "")
            out.append(name[:1].lower() + name[1:])
        return out

    def _update(self):
        names = self.changed_names()
        if names and not self._had:
            self._say("")                       # a new round of edits: the old result is stale
        self._had = bool(names)
        if not names:
            self._then = None
        asking = self._then is not None
        if asking:
            self.title.set_text("Save your terminal changes first?")
            self.detail.set_text("Not saved yet: " + ", ".join(names) + ".")
        elif names:
            self.title.set_text("Unsaved: " + ", ".join(names))
            self.detail.set_text("Shown in the preview above. Nothing is saved until you press Apply.")
        else:
            self.title.set_text("No unsaved changes")
            self.detail.set_text("Changes below show in the preview first and are saved only "
                                 "when you press Apply.")
        self.apply.set_label("Apply and continue" if asking else "Apply")
        self.discard.set_label("Discard and continue" if asking else "Discard")
        self.apply.set_visible(bool(names))
        self.discard.set_visible(bool(names))
        self.keep_btn.set_visible(asking)
        self.hide_btn.set_visible(not asking)
        for b in (self.apply, self.discard, self.keep_btn):
            b.set_sensitive(not self._saving)

    def _say(self, text, cls=""):
        self.status.set_text(text)
        self.status.set_visible(bool(text))
        for c in ("ok", "err"):
            self.status.remove_css_class(c)
        if cls:
            self.status.add_css_class(cls)

    def _keep_editing(self):
        self._then = None
        self._update()

    def _discard(self):
        then, self._then = self._then, None
        self.inner_page.discard_pending()
        self._say("Discarded · showing the saved settings again")
        if then:
            then()

    def _apply(self):
        then, self._then = self._then, None
        self._saving = True
        self._update()
        self._say("Saving…")

        def done(errors):
            self._saving = False
            if errors:
                self._say("✗ " + " · ".join(errors), "err")
            else:
                self._say("✓ Saved · terminal windows opened from now on use it "
                          "(open ones keep the old look)", "ok")
            self._update()
            if then and not errors:
                then()
        self.inner_page.apply_pending(done)

    def ask_unsaved(self, then):
        """Leaving the page or closing Settings with unsaved changes: ask in the strip.
        `then` runs after Apply (if it succeeds) or Discard; Keep editing just stays."""
        self._then = then
        self.revealer.set_reveal_child(True)
        self.hide_btn.set_active(False)
        self._update()
        self.apply.grab_focus()                  # Enter applies, as in the other confirms


# =============================================================================== editors
class DesignEditor(Gtk.Box):
    """The startup-design sections at the top of the staged Terminal page."""

    files = (T.DESIGN, T.ABBRS, T.FF, T.KEYS)

    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.page = page
        self._loading = False
        self.design = self.fetch = None
        self._build()

    # -- draft accessors for the preview -------------------------------------------------
    def draft_design(self):
        return dict(self.design or {n: d for n, _k, d in T.DESIGN_VARS})

    def draft_fetch(self):
        return copy.deepcopy(self.fetch) if self.fetch is not None else None

    # -- build ---------------------------------------------------------------------------
    def _build(self):
        # logo + box
        self.append(_section("Startup logo & info box"))
        self.show_sw = Gtk.Switch()
        self.show_sw.connect("notify::active", lambda *_: self._set_var(
            "td_show_box", "yes" if self.show_sw.get_active() else "no"))
        self.append(_setting("Show the logo and info box when a terminal opens",
                             "off = only the prompt (SUPER+SHIFT+Enter skips it once either way)",
                             self.show_sw))
        lbox = Gtk.Box(spacing=6)
        self.logo_dd = Gtk.DropDown.new_from_strings([])
        self.logo_dd.connect("notify::selected", lambda *_: self._logo_picked())
        pick = Gtk.Button(label="Choose text file…")
        pick.connect("clicked", lambda _b: self._pick_logo())
        lbox.append(self.logo_dd)
        lbox.append(pick)
        self.append(_setting("Startup logo", "your own logo is a plain-text file of characters "
                             "(ASCII art); it is copied into ~/.config/fastfetch/logos on Apply",
                             lbox))
        self.logo_cols = [("default", "Default (distribution colour)")] + \
            [(c, T.COLOUR_LABELS[c]) for c in T.COLOURS]
        self.logo_col_dd = Gtk.DropDown.new_from_strings([l for _v, l in self.logo_cols])
        self.logo_col_dd.connect("notify::selected", lambda *_: self._fetch_set(
            "logo_color", self.logo_cols[self.logo_col_dd.get_selected()][0]))
        self.append(_setting("Startup logo colour", "", self.logo_col_dd))
        self.gap = Gtk.SpinButton.new_with_range(0, 20, 1)
        self.gap.connect("value-changed", lambda *_: self._fetch_set("logo_gap", int(self.gap.get_value())))
        self.append(_setting("Space between the logo and the info box", "characters", self.gap))
        self.fetch_err = Gtk.Label(xalign=0, wrap=True)
        self.fetch_err.add_css_class("status")
        self.fetch_err.add_css_class("err")
        self.append(self.fetch_err)

        # info box lines
        self.append(_section("Info box lines"))
        hint = Gtk.Label(xalign=0, wrap=True, label=(
            "Turn lines on or off and move them with ↑ ↓. Your own lines: an icon (one "
            f"character, optional), a label of up to {T.LABEL_W} letters and text of up to "
            f"{T.VALUE_W} letters, e.g.  keys · SUPER+D dashboard. ●●● Colours sets each "
            "line's icon, label and value colour (the look's palette, so it follows the look)."))
        hint.add_css_class("hint")
        self.append(hint)
        self.lines_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(self.lines_box)
        add = Gtk.Button(label="+ Add your own line", halign=Gtk.Align.START)
        add.connect("clicked", lambda _b: self._add_line())
        self.append(add)

        # prompt
        self.append(_section("Prompt"))
        self.entries = {}
        for var, label, hint, width in (
                ("td_prompt_label", "Prompt word", "the word before ×user (now PREDATOR)", 16),
                ("td_prompt_icon", "Prompt icon", "one Nerd Font icon, or empty for none", 4),
                ("td_prompt_symbol", "Prompt symbol", "where you type, e.g. ❯  $  ➜  λ", 4)):
            e = Gtk.Entry(width_chars=width)
            e.connect("changed", lambda w, v=var: self._set_var(v, w.get_text()))
            self.entries[var] = e
            self.append(_setting(label, hint, e))
        self.git_sw = Gtk.Switch()
        self.git_sw.connect("notify::active", lambda *_: self._set_var(
            "td_prompt_git", "yes" if self.git_sw.get_active() else "no"))
        self.append(_setting("Show the git branch in the prompt", "inside a git repository only",
                             self.git_sw))
        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        self.col_dd = {}
        names = [l for _v, l in [(c, T.COLOUR_LABELS[c]) for c in T.COLOURS]]
        for i, (var, label) in enumerate((("td_c_frame", "Frame lines ╭─ ╰──"), ("td_c_icon", "Icon"),
                                          ("td_c_label", "Prompt word"), ("td_c_user", "User name"),
                                          ("td_c_path", "Folder"), ("td_c_symbol", "Symbol"))):
            dd = Gtk.DropDown.new_from_strings(names)
            dd.connect("notify::selected", lambda w, _p, v=var: self._set_var(v, T.COLOURS[w.get_selected()]))
            self.col_dd[var] = dd
            lab = Gtk.Label(label=label, xalign=0)
            grid.attach(lab, (i % 2) * 2, i // 2, 1, 1)
            grid.attach(dd, (i % 2) * 2 + 1, i // 2, 1, 1)
        self.append(_setting("Prompt colours", "palette colours, so they follow the active look", None))
        self.get_last_child().append(grid)

        # abbreviations
        self.append(_section("Command short-words"))
        h2 = Gtk.Label(xalign=0, wrap=True, label=(
            "Type the short word and press Space or Enter: fish replaces it with the full command "
            "(e.g. gs → git status). Works in terminals opened after Apply."))
        h2.add_css_class("hint")
        self.append(h2)
        self.abbr_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(self.abbr_box)
        self.abbr_err = Gtk.Label(xalign=0, wrap=True)
        self.abbr_err.add_css_class("status")
        self.append(self.abbr_err)
        addab = Gtk.Button(label="+ Add short-word", halign=Gtk.Align.START)
        addab.connect("clicked", lambda _b: self._add_abbr())
        self.append(addab)

        # keys
        self.append(_section("Terminal keys"))
        self.key_dd = {}
        for mods, label in T.KEY_COMBOS:
            dd = Gtk.DropDown.new_from_strings([l for _v, l in T.KEY_CHOICES])
            dd.connect("notify::selected", lambda w, _p, m=mods: self._key_set(m, w))
            self.key_dd[mods] = dd
            self.append(_setting(label, "", dd))
        self.keys_err = Gtk.Label(xalign=0, wrap=True)
        self.keys_err.add_css_class("status")
        self.append(self.keys_err)

    # -- load ------------------------------------------------------------------------------
    def reload(self):
        self._loading = True
        try:
            self.design = T.read_design()
            self.design_orig = dict(self.design)
            self.show_sw.set_active(self.design["td_show_box"] != "no")
            self.git_sw.set_active(self.design["td_prompt_git"] != "no")
            for var, e in self.entries.items():
                e.set_text(self.design[var])
            for var, dd in self.col_dd.items():
                v = self.design[var]
                dd.set_selected(T.COLOURS.index(v) if v in T.COLOURS else 0)

            try:
                self.fetch = T.read_fetch()
                self.fetch_orig = copy.deepcopy(self.fetch)
                self.fetch_err.set_text("")
            except (B.ConfigError, OSError) as e:
                self.fetch = self.fetch_orig = None
                self.fetch_err.set_text(f"info box unavailable: {e}")
            self._pal, self._consts = T.foot_palette(), T.read_constants()
            self._key_hex = T.key_hex(self._pal)
            self._fill_logo()
            if self.fetch:
                c = self.fetch["logo_color"]
                vals = [v for v, _l in self.logo_cols]
                self.logo_col_dd.set_selected(vals.index(c) if c in vals else 0)
                self.gap.set_value(self.fetch["logo_gap"])
            self._fill_lines()

            try:
                self.abbrs = T.read_abbrs()
                self.abbr_err.set_text("")
            except OSError as e:
                self.abbrs = []
                self.abbr_err.set_text(f"short-words unavailable: {e}")
            self.abbrs_orig = list(self.abbrs)
            self._fill_abbrs()

            self.keys, err = {}, ""
            for mods, _l in T.KEY_COMBOS:
                try:
                    self.keys[mods] = T.read_key(mods)
                except (B.ConfigError, OSError) as e:
                    self.keys[mods], err = None, str(e)
                vals = [v for v, _l in T.KEY_CHOICES]
                v = self.keys[mods]
                self.key_dd[mods].set_sensitive(v in vals)
                self.key_dd[mods].set_selected(vals.index(v) if v in vals else 0)
            self.keys_orig = dict(self.keys)
            self.keys_err.set_text(err or ("a key runs a hand-edited command; it is kept as is"
                                           if "other" in self.keys.values() else ""))
        finally:
            self._loading = False

    # -- design vars ------------------------------------------------------------------------
    def _set_var(self, var, value):
        if self._loading or self.design is None:
            return
        self.design[var] = value
        if self.design == self.design_orig:
            self.page.unstage("td.design")
        else:
            snap = dict(self.design)
            self.page.stage("td.design", lambda: T.write_design(snap), "terminal")

    # -- fastfetch ----------------------------------------------------------------------------
    def _fill_logo(self):
        self.logo_vals = T.logo_choices()
        if self.fetch and self.fetch["logo"] not in [v for v, _l in self.logo_vals]:
            cur = self.fetch["logo"]
            label = (os.path.basename(cur[5:]) + " (your file)") if cur.startswith("file:") else "Current logo (hand-edited)"
            self.logo_vals.insert(0, (cur, label))
        self.logo_dd.set_model(Gtk.StringList.new([l for _v, l in self.logo_vals]))
        if self.fetch:
            vals = [v for v, _l in self.logo_vals]
            self.logo_dd.set_selected(vals.index(self.fetch["logo"]))
        self.logo_dd.set_sensitive(self.fetch is not None)

    def _logo_picked(self):
        i = self.logo_dd.get_selected()
        if 0 <= i < len(getattr(self, "logo_vals", [])):
            self._fetch_set("logo", self.logo_vals[i][0])

    def _pick_logo(self):
        dlg = Gtk.FileDialog(title="Choose a text-art logo")

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            try:
                with open(path, encoding="utf-8") as fh:
                    fh.read(65536)
            except (OSError, UnicodeDecodeError):
                self.fetch_err.set_text("that file is not plain text")
                return
            self.fetch_err.set_text("")
            self._loading = True
            self.logo_vals.insert(0, ("file:" + path, os.path.basename(path) + " (your file)"))
            self.logo_dd.set_model(Gtk.StringList.new([l for _v, l in self.logo_vals]))
            self.logo_dd.set_selected(0)
            self._loading = False
            self._fetch_set("logo", "file:" + path)
        dlg.open(self.get_root(), None, done)

    def _fetch_set(self, key, value):
        if self._loading or self.fetch is None:
            return
        self.fetch[key] = value
        self._fetch_changed()

    def _fetch_changed(self):
        err = T.validate_fetch(self.fetch)
        self.fetch_err.set_text(err)
        if err or self.fetch == self.fetch_orig:
            self.page.unstage("td.fetch")
            if err:                             # keep the preview honest: re-render anyway
                self.page.draft_changed()
            return
        snap = copy.deepcopy(self.fetch)
        self.page.stage("td.fetch", lambda: T.write_fetch(snap), "terminal")

    def _fill_lines(self):
        _clear(self.lines_box)
        if not self.fetch:
            return
        lines = self.fetch["lines"]
        for i, ln in enumerate(lines):
            row = Gtk.Box(spacing=8)
            row.add_css_class("setting")
            if ln["kind"] == "builtin":
                sw = Gtk.Switch(active=ln["on"], valign=Gtk.Align.CENTER)
                sw.connect("notify::active", lambda w, _p, l=ln: self._line_toggle(l, w.get_active(), w))
                row.append(sw)
                lab = Gtk.Label(label=T.CATALOG_LABEL[ln["id"]], xalign=0, hexpand=True)
                lab.add_css_class("setting-label")
                row.append(lab)
            elif ln["kind"] == "custom":
                for key, width, maxlen, ph in (("icon", 3, 1, "icon"),
                                               ("label", 8, T.LABEL_W, "label"),
                                               ("text", 24, T.VALUE_W, "text")):
                    e = Gtk.Entry(text=ln.get(key, ""), width_chars=width, max_length=maxlen,
                                  placeholder_text=ph, hexpand=(key == "text"))
                    e.connect("changed", lambda w, l=ln, k=key: self._line_edit(l, k, w.get_text()))
                    row.append(e)
            else:
                lab = Gtk.Label(label="Hand-edited line (kept as it is)", xalign=0, hexpand=True)
                lab.add_css_class("hint")
                row.append(lab)
            if ln["kind"] != "raw":
                cbtn = self._colour_button(ln)
                if ln["kind"] == "builtin":
                    # an off line isn't in the file, so a colour for it could not be saved
                    sw._colour_btn = cbtn
                    self._colour_sensitive(cbtn, ln["on"])
                row.append(cbtn)
            row.append(_icon_button("go-up-symbolic", "Move up", lambda k=i: self._line_move(k, -1)))
            row.append(_icon_button("go-down-symbolic", "Move down", lambda k=i: self._line_move(k, 1)))
            if ln["kind"] != "builtin":
                row.append(_icon_button("user-trash-symbolic", "Remove this line",
                                        lambda k=i: self._line_remove(k)))
            self.lines_box.append(row)

    # -- line colours: a ●●● Colours button per line, a popover with Icon / Label / Value pickers
    def _dots(self, ln):
        pal = getattr(self, "_pal", None) or T.foot_palette()
        out = []
        for part in T.PARTS:
            hexc = T.colour_hex(ln["colours"].get(part, ""), pal, getattr(self, "_consts", ()))
            # Default: icon + label are drawn in the key colour, the value in the foreground
            dflt = (getattr(self, "_key_hex", None) if part != "value" else None) or pal["foreground"]
            out.append(f'<span foreground="#{hexc or dflt}">●</span>')
        # on the terminal's own background, so dark or light colours show as they will there
        return f'<span background="#{pal["background"]}"> {"".join(out)} </span>  Colours'

    def _colour_button(self, ln):
        ln.setdefault("colours", {p: "" for p in T.PARTS})
        orig = T.original_colours(ln["id"]) if ln["kind"] == "builtin" else {}
        lab = Gtk.Label()
        lab.set_markup(self._dots(ln))
        btn = Gtk.MenuButton(child=lab, valign=Gtk.Align.CENTER,
                             tooltip_text="Colour of this line's icon, label and value")
        btn.add_css_class("flat")
        grid = Gtk.Grid(column_spacing=12, row_spacing=6, margin_top=6, margin_bottom=6,
                        margin_start=6, margin_end=6)
        for r, part in enumerate(T.PARTS):
            choices = T.colour_choices(ln["colours"].get(part, ""), orig.get(part, ""))
            dd = Gtk.DropDown.new_from_strings([l for _v, l in choices])
            vals = [v for v, _l in choices]
            cur = ln["colours"].get(part, "")
            dd.set_selected(vals.index(cur) if cur in vals else 0)
            # connected after set_selected: construction must not stage anything
            dd.connect("notify::selected", lambda w, _p, p=part, v=vals, l=lab:
                       self._line_colour(ln, p, v[w.get_selected()], l))
            grid.attach(Gtk.Label(label=part.capitalize(), xalign=0), 0, r, 1, 1)
            grid.attach(dd, 1, r, 1, 1)
        btn.set_popover(Gtk.Popover(child=grid))
        return btn

    @staticmethod
    def _colour_sensitive(btn, on):
        btn.set_sensitive(on)
        btn.set_tooltip_text("Colour of this line's icon, label and value" if on
                             else "Turn the line on to colour it")

    def _line_colour(self, ln, part, value, dots_label):
        if self._loading:
            return
        ln["colours"][part] = value
        dots_label.set_markup(self._dots(ln))
        self._fetch_changed()

    def _line_toggle(self, ln, on, sw=None):
        if self._loading:
            return
        ln["on"] = on
        if getattr(sw, "_colour_btn", None) is not None:
            self._colour_sensitive(sw._colour_btn, on)
        self._fetch_changed()

    def _line_edit(self, ln, key, text):
        if self._loading:
            return
        ln[key] = text
        self._fetch_changed()

    def _line_move(self, i, d):
        lines = self.fetch["lines"]
        j = i + d
        if 0 <= j < len(lines):
            lines[i], lines[j] = lines[j], lines[i]
            self._loading = True
            self._fill_lines()
            self._loading = False
            self._fetch_changed()

    def _line_remove(self, i):
        del self.fetch["lines"][i]
        self._loading = True
        self._fill_lines()
        self._loading = False
        self._fetch_changed()

    def _add_line(self):
        if not self.fetch:
            return
        self.fetch["lines"].append({"kind": "custom", "icon": "", "label": "keys",
                                    "text": "SUPER+D dashboard",
                                    "colours": {p: "" for p in T.PARTS}})
        self._loading = True
        self._fill_lines()
        self._loading = False
        self._fetch_changed()

    # -- abbreviations --------------------------------------------------------------------------
    def _fill_abbrs(self):
        _clear(self.abbr_box)
        for i, (w, e) in enumerate(self.abbrs):
            row = Gtk.Box(spacing=8)
            row.add_css_class("setting")
            we = Gtk.Entry(text=w, width_chars=8, placeholder_text="word")
            ee = Gtk.Entry(text=e, hexpand=True, placeholder_text="full command")
            we.connect("changed", lambda x, k=i: self._abbr_edit(k, 0, x.get_text()))
            ee.connect("changed", lambda x, k=i: self._abbr_edit(k, 1, x.get_text()))
            arrow = Gtk.Label(label="→")
            row.append(we)
            row.append(arrow)
            row.append(ee)
            row.append(_icon_button("user-trash-symbolic", "Remove", lambda k=i: self._abbr_remove(k)))
            self.abbr_box.append(row)

    def _abbr_edit(self, i, part, text):
        if self._loading:
            return
        w, e = self.abbrs[i]
        self.abbrs[i] = (text.strip(), e) if part == 0 else (w, text)
        self._abbr_changed()

    def _abbr_remove(self, i):
        del self.abbrs[i]
        self._loading = True
        self._fill_abbrs()
        self._loading = False
        self._abbr_changed()

    def _add_abbr(self):
        self.abbrs.append(("", ""))
        self._loading = True
        self._fill_abbrs()
        self._loading = False
        last = self.abbr_box.get_last_child()
        if last is not None:
            last.get_first_child().grab_focus()
        self._abbr_changed()

    def _abbr_changed(self):
        err = T.validate_abbrs(self.abbrs)
        blank = [i for i, (w, e) in enumerate(self.abbrs) if not w and not e.strip()]
        if blank and err:                       # a freshly added row: a nudge, not an error
            err = "type a short-word and the command it should become"
        warn = ""
        if not err:
            shadow = [w for w, _e in self.abbrs if w not in dict(self.abbrs_orig) and T.shadows_command(w)]
            if shadow:
                warn = f"note: “{shadow[0]}” is also a real command; the short-word will replace it while typing"
        self.abbr_err.set_text(err or warn)
        for c in ("err",):
            self.abbr_err.remove_css_class(c)
        if err:
            self.abbr_err.add_css_class("err")
        if err or self.abbrs == self.abbrs_orig:
            self.page.unstage("td.abbrs")
            return
        snap = list(self.abbrs)
        self.page.stage("td.abbrs", lambda: T.write_abbrs(snap), "terminal")

    # -- keys -------------------------------------------------------------------------------------
    def _key_set(self, mods, dd):
        if self._loading:
            return
        v = T.KEY_CHOICES[dd.get_selected()][0]
        self.keys[mods] = v
        key = "td.key." + mods
        if v == self.keys_orig.get(mods):
            self.page.unstage(key)
        else:
            self.page.stage(key, lambda: T.write_key(mods, v), "hyprland")
