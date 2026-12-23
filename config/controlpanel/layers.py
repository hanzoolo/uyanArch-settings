"""Layered headings, group colours and the right-hand preview column for Settings pages.

A page opts in by giving its section titles as paths ("Waybar › Auto-hide") and an entry in
schema.PAGE_HUES (Dashboard has its own region_of). `Layers` turns the paths into headings -- a
group heading with a rule, an optional coloured region heading for 3-part paths, the part title --
and gives every row `region-<hue>`: a coloured left bar (an inset shadow) and a faint tint.

`PreviewFrame` puts a page on the left and a fixed preview column on the right. Its preview is a
`DrawnPreview`: a whole-screen thumbnail, a caption and a detail picture, redrawn from the rows'
displayed values (polled, so the picture follows a spin button before the debounced write) and
outlining what the pointed or focused row changes. Settings > Dashboard uses the same column with a
real screenshot instead (pages_dashboard.py).

Colours: no literal goes into style.css (the theme engine records those). Green, blue, orange and
the neutral text colours are read from the text of taskbar/stats_view.py, the dashboard's own
definitions, so the same meaning holds across tools and follows the look; the rest are fixed hues
the dashboard uses for nothing. Amber and red stay reserved for warnings.
"""
from __future__ import annotations

import os
import re
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import design  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
STATS_VIEW = os.path.join(os.path.dirname(HERE), "taskbar", "stats_view.py")
SEP = " › "
COL_W = 380                    # the preview column's picture width (Settings opens 1200 wide)
POLL_MS = 300                  # displayed-value watch while a preview page is shown

_FALLBACK = {"GREEN": "#3fbf50", "BLUE": "#7db0ff", "CLAUDE": "#e8691f", "TEXT": "#cfcfcf",
             "TEXT_DIM": "#8b8b8b"}
FIXED = {"violet": "#a78bfa", "teal": "#2dd4bf", "pink": "#f472b6"}
# the dashboard's region names (pages_dashboard.region_of) -> palette keys
DASH_ALIAS = {"whole": "neutral", "personal": "green", "system": "blue", "claude": "orange",
              "apps": "green", "tasks": "dim", "graph": "violet"}


# ---------------------------------------------------------------------- colours
def hex_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _dashboard_hues() -> dict:
    """GREEN / BLUE / CLAUDE / TEXT / TEXT_DIM as the dashboard defines them (read as text, so a
    look switch that rewrote the file is seen without importing the dashboard's GTK modules)."""
    out = dict(_FALLBACK)
    try:
        with open(STATS_VIEW, encoding="utf-8") as fh:
            src = fh.read()
        for name in out:
            m = re.search(rf'^{name} = _c\("(#[0-9a-fA-F]{{6}})"\)', src, re.M)
            if m:
                out[name] = m.group(1)
    except OSError:
        pass
    return out


def palette() -> dict:
    h = _dashboard_hues()
    return {"green": h["GREEN"], "blue": h["BLUE"], "orange": h["CLAUDE"], **FIXED,
            "neutral": h["TEXT"], "dim": h["TEXT_DIM"]}


def hue_hex() -> dict:
    """Every class name `region-<key>` can use: palette keys and the dashboard's region names."""
    p = palette()
    return {**p, **{alias: p[key] for alias, key in DASH_ALIAS.items()}}


def hue_rgb(key: str | None):
    return hex_rgb(hue_hex().get(key or "neutral", _FALLBACK["TEXT"]))


def _light_ground() -> bool:
    d = design.active()
    return bool(d) and design._lum(d["pal"]["bg"]) > 0.4


def _text_tone(hexstr: str) -> str:
    """The hue for text: on a light look the bright hues are darkened until they read."""
    if not _light_ground():
        return hexstr
    return "#" + "".join(f"{round(c * 0.55 * 255):02x}" for c in hex_rgb(hexstr))


def _rgba(hexstr: str, a: float) -> str:
    r, g, b = (round(c * 255) for c in hex_rgb(hexstr))
    return f"rgba({r},{g},{b},{a})"


def region_css() -> str:
    css = [
        ".cp .dash-layer1 { font-size: 15px; font-weight: bold; margin-top: 22px; }",
        ".cp .dash-layer1-rule { min-height: 1px; margin-bottom: 2px; }",
        ".cp .dash-layer2 { font-size: 13px; font-weight: bold; margin-top: 12px; }",
        ".cp .dash-chip { min-width: 10px; min-height: 10px; border-radius: 3px; }",
        ".cp .dash-preview-col { padding-left: 4px; }",
        ".cp .dash-tabs button { padding: 2px 10px; font-size: 11px; }",
        ".cp .dash-caption { font-weight: bold; font-size: 12px; }",
    ]
    for key, hx in hue_hex().items():
        tx = _text_tone(hx)
        # the coloured bar is an inset shadow on a uniform border, not a 3 px border-left: a
        # rounded box whose sides differ in width/colour takes the cairo renderer's slow path
        # (a page of such rows took 60-80 ms a frame and made the page fade stutter). 16 px =
        # style.css's 14 px padding + the 2 px the old wider border took.
        stripe = (f"box-shadow: inset 3px 0 {hx}; padding-left: 16px; "
                  f"background: {_rgba(hx, 0.05)};")
        css += [
            f".cp .setting.region-{key} {{ {stripe} }}",
            f".cp .section-title.region-{key}, .cp .dash-layer2.region-{key}, "
            f".cp .dash-caption.region-{key} {{ color: {tx}; }}",
            f".cp .dash-chip.region-{key} {{ background: {hx}; }}",
            f".cp .dash-layer1-rule.region-{key} {{ background: {_rgba(hx, 0.45)}; }}",
            # a hand-built part placed under a group (Page(extra_at=)): its own cards
            f".cp box.region-{key} .setting {{ {stripe} }}",
            f".cp box.region-{key} .section-title {{ color: {tx}; }}",
        ]
    css.append(".cp .dash-layer1-rule.region-none { background: rgba(127,127,127,0.35); }")
    return "\n".join(css)


_provider = None


def load_css() -> None:
    """(Re)load the group colours: at first use and after a look switch (app.reload_css)."""
    global _provider
    disp = Gdk.Display.get_default()
    if disp is None:
        return
    if _provider is None:
        _provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(disp, _provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
    _provider.load_from_string(region_css())


# ---------------------------------------------------------------------- headings
def hue_lookup(table: dict):
    """hue_of for a schema.PAGE_HUES entry: the full title, then its first two parts, then the
    first part; neutral when none is listed."""
    def hue_of(parts):
        for n in range(len(parts), 0, -1):
            key = SEP.join(parts[:n])
            if key in table:
                return table[key]
        return "neutral"
    return hue_of


class Layers:
    """Headings + row classes for a page whose section titles are ' › ' paths (Page(layers=)).

    hue_of(parts) -> a `region-*` key. The group rule takes the group's hue when every section in
    the group has the same one, else stays grey. l1_label renames a group heading ("Overview" ->
    "Overview page"); l2_hint adds a line beside a region heading."""

    def __init__(self, sections, hue_of, l1_label=None, l2_hint=None):
        self.hue_of = hue_of
        self.l1_label = l1_label or {}
        self.l2_hint = l2_hint or {}
        self._last: list[str] = []
        self._group_hue = {}
        for sec, _sts in sections:
            parts = sec.split(SEP)
            self._group_hue.setdefault(parts[0], set()).add(hue_of(parts))
        load_css()

    @classmethod
    def for_page(cls, title, sections, table):
        if table is None:
            return None
        return cls(sections, hue_lookup(table))

    @staticmethod
    def parts(sec: str) -> list[str]:
        return sec.split(SEP)

    def hue_for(self, sec: str) -> str:
        return self.hue_of(self.parts(sec))

    def heads(self, sec: str) -> list[Gtk.Widget]:
        parts = self.parts(sec)
        out = []
        last = self._last
        if not last or last[0] != parts[0]:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            lab = Gtk.Label(label=self.l1_label.get(parts[0], parts[0]).upper(), xalign=0)
            lab.add_css_class("dash-layer1")
            box.append(lab)
            rule = Gtk.Box()
            rule.add_css_class("dash-layer1-rule")
            hues = self._group_hue.get(parts[0], set())
            rule.add_css_class(f"region-{next(iter(hues))}" if len(hues) == 1 else "region-none")
            box.append(rule)
            out.append(box)
        if len(parts) > 2 and (len(last) < 3 or last[:2] != parts[:2]):
            reg2 = self.hue_of(parts[:2])
            row = Gtk.Box(spacing=8)
            chip = Gtk.Box(valign=Gtk.Align.CENTER)
            chip.add_css_class("dash-chip")
            chip.add_css_class(f"region-{reg2}")
            row.append(chip)
            lab = Gtk.Label(label=parts[1], xalign=0)
            lab.add_css_class("dash-layer2")
            lab.add_css_class(f"region-{reg2}")
            row.append(lab)
            where = self.l2_hint.get(parts[1], "")
            if where:
                hint = Gtk.Label(label=f"·  {where}", xalign=0, wrap=True, hexpand=True)
                hint.add_css_class("hint")
                hint.set_margin_top(12)
                row.append(hint)
            out.append(row)
        self._last = parts
        return out

    def title(self, sec: str, _has_rows: bool = True) -> Gtk.Widget:
        parts = self.parts(sec)
        lab = Gtk.Label(label=parts[-1].upper(), xalign=0, wrap=True)
        lab.add_css_class("section-title")
        lab.add_css_class(f"region-{self.hue_of(parts)}")
        return lab

    def info(self, sec: str) -> Gtk.Widget:
        """A section that is only a sentence (Dashboard's Tasks & Pomodoro line)."""
        lab = Gtk.Label(label=self.parts(sec)[-1], xalign=0, wrap=True)
        lab.add_css_class("hint")
        return lab

    def row_class(self, sec: str) -> str:
        return f"region-{self.hue_for(sec)}"


def wrap_titles(widget):
    """Let a row's bold title wrap: with a preview beside it, a long unwrapped title made the
    window wider than the 1200 px Settings opens at."""
    c = widget.get_first_child()
    while c is not None:
        if isinstance(c, Gtk.Label) and c.has_css_class("setting-label"):
            c.set_wrap(True)
            c.set_natural_wrap_mode(Gtk.NaturalWrapMode.WORD)
        else:
            wrap_titles(c)
        c = c.get_next_sibling()


def build_column(frame, preview, on_hide):
    """The right-hand column: LIVE PREVIEW + Hide, then the preview in a revealer."""
    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=18,
                  margin_end=20, margin_bottom=18)
    col.add_css_class("dash-preview-col")
    head = Gtk.Box(spacing=8)
    t = Gtk.Label(label="LIVE PREVIEW", xalign=0, hexpand=True)
    t.add_css_class("section-title")
    t.set_margin_top(0)
    head.append(t)
    hide = Gtk.ToggleButton(label="Hide")
    hide.set_tooltip_text("Hide the preview and give its width to the settings")
    hide.connect("toggled", on_hide)
    head.append(hide)
    col.append(head)
    revealer = Gtk.Revealer(child=preview, reveal_child=True,
                            transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT)
    col.append(revealer)
    return col, hide, revealer


def hover(widget, cb):
    """Pointer enters or keyboard focus enters `widget` -> cb()."""
    motion = Gtk.EventControllerMotion()
    motion.connect("enter", lambda *_a: cb())
    widget.add_controller(motion)
    focus = Gtk.EventControllerFocus()
    focus.connect("enter", lambda *_a: cb())
    widget.add_controller(focus)


# ---------------------------------------------------------------------- drawn previews
class DrawnPreview(Gtk.Box):
    """Base for a preview drawn from config values. Subclasses set TARGETS (setting id -> element
    key; None = nothing to see, with NOT_VISUAL[sid] saying why) and implement draw_thumb /
    draw_detail (cairo, w, h), and may override read() + apply() (the real pieces, on start),
    caption_for(sid) and controls().

    read() runs in a worker thread when the page is shown -- subprocesses, image decoding, no
    widgets -- and returns plain data; apply(data) then runs on the GTK thread. Doing those reads
    on the GTK thread froze Settings for 0.4-0.7 s before the page could even fade in. A result
    that arrives after the page was left (or re-shown) is dropped, so nothing read for one visit
    (e.g. Input's screen still) outlives it."""

    TARGETS: dict = {}
    NOT_VISUAL: dict = {}
    THUMB_H = round(COL_W * 9 / 16)
    DETAIL_H = 240

    def __init__(self, frame):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.frame = frame
        self.values: dict = {}
        self.focus_sid = None
        self.focus_hue = None
        self.running = False
        self.ready = False                           # read() of this visit has been applied
        self._gen = 0                                # bumped by start/stop: drops late reads
        self._timers: list[int] = []
        self.set_size_request(COL_W, -1)
        ctl = self.controls()
        if ctl is not None:
            self.append(ctl)
        self.thumb = Gtk.DrawingArea(content_width=COL_W, content_height=self.THUMB_H)
        self.thumb.set_halign(Gtk.Align.START)
        self.thumb.set_draw_func(lambda _a, cr, w, h: self._safe(self.draw_thumb, cr, w, h))
        self.append(self.thumb)
        self.caption = Gtk.Label(xalign=0, wrap=True, max_width_chars=30)
        self.caption.add_css_class("dash-caption")
        self.append(self.caption)
        self.detail = Gtk.DrawingArea(content_width=COL_W, content_height=self.DETAIL_H)
        self.detail.set_halign(Gtk.Align.START)
        self.detail.set_draw_func(lambda _a, cr, w, h: self._safe(self.draw_detail, cr, w, h))
        self.append(self.detail)
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=30)
        self.status.add_css_class("hint")
        self.append(self.status)
        self._caption_cls = None
        self._set_caption()

    # -- hooks ---------------------------------------------------------------
    def controls(self):
        return None

    def read(self) -> dict:
        """Read the real pieces (wallpaper, monitors…) -- in a WORKER THREAD: plain data and
        pixbufs only, never touch a widget or self's drawing state."""
        return {}

    def apply(self, data: dict):
        """Take read()'s result on the GTK thread (set attributes, status text)."""

    def draw_thumb(self, cr, w, h):
        pass

    def draw_detail(self, cr, w, h):
        pass

    def caption_for(self, sid: str) -> str:
        return ""

    def on_values(self, old: dict, new: dict):
        """Values changed (a row was edited): start/stop animations etc."""

    # -- plumbing ------------------------------------------------------------
    def _safe(self, fn, cr, w, h):
        try:
            fn(cr, w, h)
        except Exception as e:                       # a drawing bug must not kill Settings
            import traceback
            traceback.print_exc()
            self.status.set_text(f"Preview error: {type(e).__name__}: {e}")

    def start(self):
        if self.running:
            return
        self.running = True
        self.ready = False
        self._gen += 1
        gen = self._gen
        self.status.set_text("Reading your screen…")
        self.redraw()                                # at once, with what it already holds

        def work():
            try:
                data, err = self.read(), None
            except Exception as e:                   # noqa: BLE001
                data, err = {}, e
            GLib.idle_add(self._read_done, gen, data, err)
        threading.Thread(target=work, daemon=True).start()

    def _read_done(self, gen, data, err):
        if gen != self._gen or not self.running:     # left (or re-shown) meanwhile: stale
            return False
        try:
            if err is not None:
                raise err
            self.apply(data)
        except Exception as e:                       # noqa: BLE001
            self.status.set_text(f"Could not read the real pieces: {e}")
        self.ready = True
        self.redraw()
        return False

    def stop(self):
        self.running = False
        self._gen += 1
        for t in self._timers:                       # only live ones: finished ones left the list
            GLib.source_remove(t)
        self._timers.clear()

    def every(self, ms: int, fn):
        """A timer that runs only while the page is shown (stop() removes it). A timer that
        finishes takes itself off the list, so stop() never removes a source GLib already
        dropped (that logs a critical warning)."""
        box = []

        def tick():
            go = self.running and bool(fn())
            if not go and box and box[0] in self._timers:
                self._timers.remove(box[0])
            return go
        t = GLib.timeout_add(ms, tick)
        box.append(t)
        self._timers.append(t)
        return t

    def update(self, values: dict):
        old, self.values = self.values, dict(values)
        self.on_values(old, self.values)
        self.redraw()

    def point(self, sid: str, hue: str | None):
        self.focus_sid, self.focus_hue = sid, hue
        self._set_caption()
        self.redraw()

    @property
    def focus(self):
        """The element key the pointed row changes (None: nothing pointed / nothing visual)."""
        return self.TARGETS.get(self.focus_sid) if self.focus_sid else None

    def hl(self):
        """The highlight colour: the pointed row's group colour."""
        return hue_rgb(self.focus_hue)

    def _set_caption(self):
        sid = self.focus_sid
        if self._caption_cls:
            self.caption.remove_css_class(self._caption_cls)
        self._caption_cls = f"region-{self.focus_hue}" if sid and self.focus_hue else None
        if self._caption_cls:
            self.caption.add_css_class(self._caption_cls)
        if sid is None:
            self.caption.set_text("Point at a setting to see what it changes")
            return
        row = self.frame.page.rows.get(sid)
        label = row.st.label if row is not None else ""
        if sid in self.TARGETS and self.TARGETS[sid] is None:
            why = self.NOT_VISUAL.get(sid, "Nothing to see: try it for real")
            self.caption.set_text(f"{label}\n{why}" if label else why)
            return
        extra = self.caption_for(sid)
        self.caption.set_text(f"{label}\n{extra}" if label and extra else (label or extra))

    def redraw(self):
        self._set_caption()
        self.thumb.queue_draw()
        self.detail.queue_draw()

    def v(self, sid, default=None):
        """A row's displayed value (what the preview should show)."""
        return self.values.get(sid, default)


class PreviewFrame(Gtk.Box):
    """A layered page (left, scrolls) + a DrawnPreview (right, stays put)."""

    def __init__(self, page, make_preview, hover_extras=None):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.inner_page = self.page = page          # app.py's search unwraps inner_page
        page.set_hexpand(True)
        self.append(page)
        self.preview = make_preview(self)
        self.col, self.hide_btn, self.revealer = build_column(self, self.preview, self._hide)
        self.append(self.col)
        self._poll = 0
        self._last = None
        self._hue = {}
        layers = getattr(page, "layers", None)
        for sec, settings in page.sections:
            for st in settings:
                self._hue[st.id] = layers.hue_for(sec) if layers else None
        for sid, row in page.rows.items():
            wrap_titles(row)
            hover(row, lambda s=sid: self.point(s))
        # hand-built parts on the page that the preview can point at: {widget: (key, hue)}
        for w, (key, hue) in (hover_extras(page) if hover_extras else {}).items():
            self._hue[key] = hue
            hover(w, lambda k=key: self.point(k))
        self.connect("map", self._mapped)
        self.connect("unmap", self._unmapped)

    def point(self, sid: str):
        if self.preview.focus_sid != sid:
            self.preview.point(sid, self._hue.get(sid))

    def _hide(self, b):
        hidden = b.get_active()
        self.revealer.set_reveal_child(not hidden)
        b.set_label("Show" if hidden else "Hide")
        if hidden:
            self._unmapped()
        elif self.get_mapped():
            self._mapped()

    def _mapped(self, *_a):
        if self.hide_btn.get_active():
            return
        self._check()
        self.preview.start()
        if not self._poll:
            self._poll = GLib.timeout_add(POLL_MS, self._check)

    def _unmapped(self, *_a):
        if self._poll:
            GLib.source_remove(self._poll)
            self._poll = 0
        self.preview.stop()

    def _check(self):
        try:                                         # an error here must not end the poll
            vals = self.page.values()
            if vals != self._last:
                self._last = vals
                self.preview.update(vals)
        except Exception:                            # noqa: BLE001
            import traceback
            traceback.print_exc()
        return True


# ---------------------------------------------------------------------- drawing helpers
_IMG_CACHE: dict = {}
_IMG_LOCK = threading.Lock()                         # previews decode in worker threads


def load_image(path: str | None, max_w: int = 1200, max_h: int = 800):
    """A GdkPixbuf of an image file, scaled down once and cached (wallpapers are large)."""
    if not path:
        return None
    key = (path, max_w, max_h, os.path.getmtime(path) if os.path.exists(path) else 0)
    with _IMG_LOCK:
        if key in _IMG_CACHE:
            return _IMG_CACHE[key]
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file_at_size(path, max_w, max_h)
    except Exception:                                # noqa: BLE001  (GLib.Error, missing file)
        pb = None
    with _IMG_LOCK:
        _IMG_CACHE[key] = pb
    return pb


def load_png_bytes(data: bytes | None):
    """A GdkPixbuf from PNG bytes (grim output), or None."""
    if not data:
        return None
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except Exception:                                # noqa: BLE001
        return None


def paint_cover(cr, pb, x, y, w, h, alpha=1.0, src=None):
    """Draw pixbuf `pb` to fill x,y,w,h (cropped to keep its aspect). `src` = (sx, sy, sw, sh)
    picks a part of the pixbuf instead of the whole."""
    if pb is None or w <= 0 or h <= 0:
        return False
    sx, sy, sw, sh = src or (0, 0, pb.get_width(), pb.get_height())
    k = max(w / sw, h / sh)
    ox = x - sx * k - (sw * k - w) / 2
    oy = y - sy * k - (sh * k - h) / 2
    cr.save()
    cr.rectangle(x, y, w, h)
    cr.clip()
    cr.translate(ox, oy)
    cr.scale(k, k)
    Gdk.cairo_set_source_pixbuf(cr, pb, 0, 0)
    cr.paint_with_alpha(alpha)
    cr.restore()
    return True


def fallback_ground(cr, x, y, w, h):
    """Stands in for a wallpaper that could not be read."""
    import cairo
    g = cairo.LinearGradient(x, y, x + w, y + h)
    g.add_color_stop_rgb(0, 0.10, 0.12, 0.18)
    g.add_color_stop_rgb(1, 0.18, 0.10, 0.20)
    cr.set_source(g)
    cr.rectangle(x, y, w, h)
    cr.fill()


def rounded(cr, x, y, w, h, r):
    import math
    r = max(0.0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def outline(cr, x, y, w, h, rgb, width=2.0, dash=None, r=0.0):
    cr.save()
    cr.set_source_rgb(*rgb)
    cr.set_line_width(width)
    if dash:
        cr.set_dash(dash)
    rounded(cr, x + width / 2, y + width / 2, w - width, h - width, r)
    cr.stroke()
    cr.restore()


def dim_except(cr, W, H, rects, alpha=0.55):
    """Darken everything but `rects` (the part the pointed setting changes)."""
    import cairo
    cr.save()
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    cr.rectangle(0, 0, W, H)
    for x, y, w, h in rects:
        cr.rectangle(x, y, w, h)
    cr.set_source_rgba(0, 0, 0, alpha)
    cr.fill()
    cr.restore()


def text(cr, s, x, y, size=11, rgb=(1, 1, 1), family="Sans", bold=False, width=None,
         alpha=1.0, align="left"):
    """Draw text with Pango at x,y (top-left). Returns (w, h) in px."""
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo
    layout = PangoCairo.create_layout(cr)
    fd = Pango.FontDescription.from_string(f"{family} {'Bold ' if bold else ''}{size}px")
    fd.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(fd)
    if width:
        layout.set_width(int(width * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_alignment({"center": Pango.Alignment.CENTER,
                              "right": Pango.Alignment.RIGHT}.get(align, Pango.Alignment.LEFT))
    layout.set_text(s, -1)
    w, h = layout.get_pixel_size()
    cr.save()
    cr.set_source_rgba(*rgb, alpha)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    cr.restore()
    return w, h


def label_chip(cr, s, x, y, rgb, size=10):
    """A small dark chip with coloured text: labels drawn over pictures stay readable."""
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo
    layout = PangoCairo.create_layout(cr)
    fd = Pango.FontDescription.from_string(f"Sans Bold {size}px")
    fd.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(fd)
    layout.set_text(s, -1)
    w, h = layout.get_pixel_size()
    cr.save()
    rounded(cr, x, y, w + 8, h + 4, 4)
    cr.set_source_rgba(0, 0, 0, 0.72)
    cr.fill()
    cr.set_source_rgb(*rgb)
    cr.move_to(x + 4, y + 2)
    PangoCairo.show_layout(cr, layout)
    cr.restore()
    return w + 8, h + 4


def arrow_dim(cr, x0, y0, x1, y1, rgb, label=None):
    """A dimension line with end ticks (and a label at its middle)."""
    import math
    cr.save()
    cr.set_source_rgb(*rgb)
    cr.set_line_width(1.5)
    cr.move_to(x0, y0)
    cr.line_to(x1, y1)
    cr.stroke()
    ang = math.atan2(y1 - y0, x1 - x0) + math.pi / 2
    for px, py in ((x0, y0), (x1, y1)):
        cr.move_to(px - 5 * math.cos(ang), py - 5 * math.sin(ang))
        cr.line_to(px + 5 * math.cos(ang), py + 5 * math.sin(ang))
        cr.stroke()
    cr.restore()
    if label:
        label_chip(cr, label, (x0 + x1) / 2 - 18, (y0 + y1) / 2 - 9, rgb)
