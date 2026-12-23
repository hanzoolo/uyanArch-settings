#!/usr/bin/env python3
"""Looks — pick a theme and its wallpaper set in one window (SUPER+SHIFT+W).

A Look is colours + a wallpaper set + window style + icons + animation feel; the
engine is themes.py, the images/palettes are wallpapers.py. Browsing a Look changes
nothing; **Apply** does. `--toggle` closes the window when it is focused.
"""

import os
import re
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import themes as TH        # noqa: E402
import wallpapers as W     # noqa: E402
import rotation_ui as RUI  # noqa: E402
import design  # noqa: E402  (the active look's shape + accent, see design.py)

HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, ".config")
SWATCH_KEYS = ("bg", "fg", "red", "amber", "green", "cyan", "blue", "purple")
DEFAULT_SWATCH = {"bg": "#0f0f0f", "fg": "#ffffff", "red": "#ef4444", "amber": "#f5a623",
                  "green": "#22c55e", "cyan": "#7dcfff", "blue": "#7db0ff", "purple": "#a855f7"}
ANIMS = ["default", "smooth", "snappy", "off"]


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def swatch_of(meta):
    if meta["id"] == "default":
        return DEFAULT_SWATCH
    if meta.get("placeholder"):
        return {k: "#3a3a3a" for k in SWATCH_KEYS}
    return {k: meta[k] for k in SWATCH_KEYS}


def swatch_area(colours, height=16):
    area = Gtk.DrawingArea(content_height=height, hexpand=True)
    cols = [_rgb(colours[k]) for k in SWATCH_KEYS]

    def draw(_a, cr, w, h):
        seg = w / len(cols)
        for i, c in enumerate(cols):
            cr.set_source_rgb(*c)
            cr.rectangle(i * seg, 0, seg + 0.5, h)
            cr.fill()
        cr.set_source_rgba(*design.fg(), 0.25)        # outline in the look's fg (white on Default)
        cr.rectangle(0.5, 0.5, w - 1, h - 1)
        cr.set_line_width(1)
        cr.stroke()

    area.set_draw_func(draw)
    return area


def current_wallpaper():
    """Path awww is showing on the first output (or None)."""
    try:
        out = subprocess.run(["awww", "query"], capture_output=True, text=True, timeout=3).stdout
        m = re.search(r"image: (\S.*)", out)
        return m.group(1).strip() if m else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class Preview(Gtk.DrawingArea):
    """A tiny mock desktop that shows rounding, gaps, border width and opacity."""

    def __init__(self):
        super().__init__(content_width=300, content_height=110, valign=Gtk.Align.START)
        self.colours = {"bg": "#0f0f0f", "fg": "#ffffff", "blue": "#7db0ff"}
        self.style = {}
        self.set_draw_func(self._draw)

    def update(self, meta, style):
        sw = swatch_of(meta)
        self.colours = {"bg": sw["bg"], "fg": sw["fg"],
                        "blue": meta.get("border_active", sw["blue"]) if meta["id"] != "default" else "#ffffff"}
        self.style = style
        self.queue_draw()

    def _draw(self, _a, cr, w, h):
        st = self.style
        r = min(20, st.get("rounding", 11)) * 0.7
        go, gi_ = st.get("gaps_out", 5) * 0.9, st.get("gaps_in", 2) * 0.9
        bw = max(1, st.get("border", 1))
        op = st.get("opacity", 0.95)
        bg, fg, acc = (_rgb(self.colours[k]) for k in ("bg", "fg", "blue"))
        cr.set_source_rgb(*[c * 0.6 + 0.02 for c in bg])                 # "wallpaper"
        cr.rectangle(0, 0, w, h)
        cr.fill()
        cw, ch = (w - 2 * go - gi_) / 2, h - 2 * go
        for i in range(2):
            x, y = go + i * (cw + gi_), go
            cr.new_sub_path()
            for cx, cy, a0 in ((x + cw - r, y + r, -90), (x + cw - r, y + ch - r, 0),
                               (x + r, y + ch - r, 90), (x + r, y + r, 180)):
                cr.arc(cx, cy, r, a0 * 3.14159 / 180, (a0 + 90) * 3.14159 / 180)
            cr.close_path()
            cr.set_source_rgba(*bg, op)
            cr.fill_preserve()
            cr.set_source_rgb(*(acc if i == 0 else [c * 0.5 for c in fg]))
            cr.set_line_width(bw)
            cr.stroke()
            cr.set_source_rgba(*fg, 0.7)                                # a line of "text"
            cr.rectangle(x + 8, y + 10, cw * 0.5, 3)
            cr.fill()


class Tile(Gtk.Box):
    """One wallpaper: thumbnail, an 'in set' check, and a Use button."""

    def __init__(self, win, path):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.win, self.path = win, path
        self.add_css_class("tile")
        self.pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self.pic.set_size_request(-1, 130)
        self.append(self.pic)
        row = Gtk.Box(spacing=6)
        self.check = Gtk.CheckButton(label="In set")
        self.check.connect("toggled", self._toggled)
        use = Gtk.Button(label="Use")
        use.connect("clicked", lambda _b: win.use_wallpaper(path))
        row.append(self.check)
        spacer = Gtk.Box(hexpand=True)
        row.append(spacer)
        row.append(use)
        self.append(row)
        self._loading = False
        threading.Thread(target=self._thumb, daemon=True).start()

    def _thumb(self):
        try:
            t = W.thumb_for(self.path)
            GLib.idle_add(self.pic.set_filename, t)
        except Exception:
            pass

    def _toggled(self, _c):
        if not self._loading:
            self.win.toggle_wallpaper(self.path)

    def refresh(self, members, folder_files=()):
        self._loading = True
        from_folder = self.path in folder_files
        inset = from_folder or self.path in members
        self.check.set_label("From folder" if from_folder else "In set")
        self.check.set_sensitive(not from_folder)      # its folder decides, not a tick
        self.check.set_active(inset)
        (self.add_css_class if inset else self.remove_css_class)("member")
        self._loading = False


class Looks(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Looks", default_width=1100, default_height=700)
        self.add_css_class("cp")
        self.prov = Gtk.CssProvider()
        self.reload_css()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.prov, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        try:
            TH.record_originals(ROOT)      # no-op once recorded; only possible on Default
        except RuntimeError:
            pass
        self.sel = TH.current()
        self.tiles = {}
        self._style_timer = 0
        self._fx_timer = 0
        self._building = False

        root = Gtk.Box()
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class("looklist")
        self.list.connect("row-selected", self._row_selected)
        lsw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_width=250)
        lsw.set_child(self.list)
        root.append(lsw)
        self.right = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True)
        root.append(self.right)
        self.set_child(root)
        self._fill_list()

        key = Gtk.EventControllerKey()
        key.connect("key-pressed", lambda _c, kv, *_: self.close() if kv == Gdk.KEY_Escape else False)
        self.add_controller(key)
        # Apply runs in a daemon thread: closing mid-apply killed it half way (some
        # files recoloured, state not saved, Waybar not restarted). Refuse to close
        # until it finishes.
        self.connect("close-request", lambda w: bool(w._applying))

    _applying = False

    def reload_css(self):
        design.load(self.prov, os.path.join(HERE, "style.css"), "settings")

    # ---------------------------------------------------------------- left list
    def _fill_list(self):
        self.rows = {}
        child = self.list.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.list.remove(child)
            child = nxt
        cur = TH.current()
        for tid in TH.list_themes():
            meta = TH.theme_meta(tid)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            top = Gtk.Box(spacing=6)
            name = Gtk.Label(label=meta["name"], xalign=0, hexpand=True)
            name.add_css_class("look-name")
            top.append(name)
            if tid == cur:
                tag = Gtk.Label(label="● ACTIVE")
                tag.add_css_class("tag")
                top.append(tag)
            box.append(top)
            box.append(swatch_area(swatch_of(meta), 10))
            row = Gtk.ListBoxRow()
            row.set_child(box)
            row.look_id = tid
            self.list.append(row)
            self.rows[tid] = row
        self.list.select_row(self.rows.get(self.sel) or self.rows["default"])

    def _row_selected(self, _l, row):
        if row is not None:
            self.sel = row.look_id
            self._build_right()

    # ----------------------------------------------------------------- right side
    def _build_right(self):
        # GTK can fire a control's change signal once while it is still being
        # constructed/allocated (e.g. a fresh Gtk.Adjustment settling). This
        # guard stops _style_edit/_fx_edit from persisting that spurious first
        # event as if the user had touched it -- cleared once idle, i.e. after
        # this whole section has finished building and the loop is idle again.
        self._building = True
        tid = self.sel
        meta = TH.theme_meta(tid)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=18,
                      margin_bottom=18, margin_start=24, margin_end=24)
        head = Gtk.Box(spacing=12)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        title = Gtk.Label(label=meta["name"], xalign=0)
        title.add_css_class("page-title")
        desc = Gtk.Label(label=meta.get("description", ""), xalign=0, wrap=True)
        desc.add_css_class("hint")
        col.append(title)
        col.append(desc)
        col.append(swatch_area(swatch_of(meta), 18))
        head.append(col)
        # "From wallpaper" can be regenerated while it is the active look, so it stays
        # appliable (otherwise the new palette could never be applied without switching away).
        again = tid == TH.current() and tid == "auto"
        self.apply_btn = Gtk.Button(label="Apply" if tid != TH.current() else ("Re-apply" if again else "Applied ✓"),
                                    valign=Gtk.Align.START, sensitive=(tid != TH.current() or again)
                                    and not meta.get("placeholder"))
        self.apply_btn.add_css_class("primary")
        self.apply_btn.connect("clicked", lambda _b: self.apply(tid))
        head.append(self.apply_btn)
        box.append(head)
        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("status")
        box.append(self.status)

        if tid == "auto":
            self._auto_controls(box, meta)
        self._wallpaper_section(box, tid)      # first: it is what people come here to operate
        self._style_section(box, tid, meta)
        self._fx_section(box, tid, meta)
        if tid != "default" and not meta.get("placeholder"):
            self._presets_section(box, tid)
        self.right.set_child(box)
        GLib.idle_add(self._done_building)

    def _done_building(self):
        self._building = False
        return False

    def _auto_controls(self, box, meta):
        row = Gtk.Box(spacing=8)
        pick = Gtk.Button(label="Choose an image…")
        pick.connect("clicked", lambda _b: self._auto_from_dialog())
        cur = Gtk.Button(label="Use the current wallpaper")
        cur.connect("clicked", lambda _b: self._auto_from(current_wallpaper()))
        self.light = Gtk.CheckButton(label="Light variant")
        for w in (pick, cur, self.light):
            row.append(w)
        box.append(row)

    def _auto_from_dialog(self):
        flt = Gtk.FileFilter()
        flt.add_mime_type("image/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg = Gtk.FileDialog(title="Wallpaper to take colours from", filters=filters)
        dlg.set_initial_folder(Gio.File.new_for_path(W.T.WALL_DIR))

        def done(d, res):
            try:
                self._auto_from(d.open_finish(res).get_path())
            except GLib.Error:
                pass

        dlg.open(self, None, done)

    def _auto_from(self, path):
        if not path or not os.path.exists(path):
            self.status.set_text("no wallpaper to read")
            return
        light = self.light.get_active()
        self.status.set_text("reading colours…")

        def work():
            try:
                W.save_auto(path, light)
                msg = "✓ palette made — press Apply"
            except Exception as e:
                msg = f"✗ {e}"
            GLib.idle_add(self._auto_done, msg)

        threading.Thread(target=work, daemon=True).start()

    def _auto_done(self, msg):
        self._fill_list()
        self.status.set_text(msg)
        return False

    # ---------------------------------------------------------------------- style
    def _style_section(self, box, tid, meta):
        lab = Gtk.Label(label="WINDOW STYLE", xalign=0)
        lab.add_css_class("section-title")
        box.append(lab)
        orig = TH._load(TH.STATE_FILE, {}).get("original", {})
        style = orig.get("style", {}) if tid == "default" else {**orig.get("style", {}),
                                                                 **(meta.get("style") or {})}
        editable = tid != "default"
        card = Gtk.Box(spacing=18, css_classes=["setting"])
        self.preview = Preview()
        self.preview.update(meta, style)
        card.append(self.preview)
        grid = Gtk.Grid(column_spacing=12, row_spacing=6, hexpand=True)
        self.style_vals = dict(style)
        specs = [("rounding", "Rounding", 0, 30, 1, 0), ("gaps_in", "Gap between windows", 0, 20, 1, 0),
                 ("gaps_out", "Gap at screen edge", 0, 40, 1, 0), ("border", "Border width", 0, 6, 1, 0),
                 ("blur_size", "Blur size", 1, 20, 1, 0), ("blur_passes", "Blur passes", 1, 6, 1, 0),
                 ("opacity", "Window opacity", 0.5, 1.0, 0.01, 2)]
        for i, (key, label, lo, hi, step, digits) in enumerate(specs):
            grid.attach(Gtk.Label(label=label, xalign=0), 0, i, 1, 1)
            spin = Gtk.SpinButton(adjustment=Gtk.Adjustment(lower=lo, upper=hi, step_increment=step,
                                                            value=style.get(key, lo)),
                                  digits=digits, sensitive=editable)
            spin.connect("value-changed", lambda w, k=key: self._style_edit(tid, meta, k, w.get_value()))
            grid.attach(spin, 1, i, 1, 1)
        n = len(specs)
        grid.attach(Gtk.Label(label="Background blur", xalign=0), 0, n, 1, 1)
        sw = Gtk.Switch(active=bool(style.get("blur", True)), halign=Gtk.Align.START, sensitive=editable)
        sw.connect("notify::active", lambda w, _p: self._style_edit(tid, meta, "blur", w.get_active()))
        grid.attach(sw, 1, n, 1, 1)
        themes_icons = TH.icon_themes()
        grid.attach(Gtk.Label(label="Icons", xalign=0), 0, n + 1, 1, 1)
        icons = Gtk.DropDown.new_from_strings(themes_icons)
        want = meta.get("icons") or orig.get("icons")
        if want in themes_icons:
            icons.set_selected(themes_icons.index(want))
        icons.set_sensitive(editable)
        icons.connect("notify::selected", lambda w, _p: self._look_edit(tid, "icons", themes_icons[w.get_selected()]))
        grid.attach(icons, 1, n + 1, 1, 1)
        grid.attach(Gtk.Label(label="Animations", xalign=0), 0, n + 2, 1, 1)
        an = Gtk.DropDown.new_from_strings(ANIMS)
        an.set_selected(ANIMS.index(meta.get("animations", "default")) if meta.get("animations", "default") in ANIMS else 0)
        an.set_sensitive(editable)
        an.connect("notify::selected", lambda w, _p: self._look_edit(tid, "animations", ANIMS[w.get_selected()]))
        grid.attach(an, 1, n + 2, 1, 1)
        card.append(grid)
        box.append(card)
        if not editable:
            note = Gtk.Label(label="Default keeps your original values.", xalign=0)
            note.add_css_class("hint")
            box.append(note)

    def _style_edit(self, tid, meta, key, value):
        v = round(value, 2) if key == "opacity" else (int(value) if not isinstance(value, bool) else value)
        self.style_vals[key] = v
        self.preview.update(meta, self.style_vals)
        self._look_edit(tid, "style", v, key)

    def _look_edit(self, tid, section, value, key=None):
        if self._building:
            return
        TH.set_look_override(tid, section, value, key)
        if tid == TH.current():                       # live: the running desktop follows
            if self._style_timer:
                GLib.source_remove(self._style_timer)
            self._style_timer = GLib.timeout_add(700, self._style_apply)

    def _style_apply(self):
        self._style_timer = 0
        threading.Thread(target=TH.apply_extras_only, daemon=True).start()
        return False

    # -------------------------------------------------------------------- fx
    def _fx_section(self, box, tid, meta):
        lab = Gtk.Label(label="EFFECTS (FX)", xalign=0)
        lab.add_css_class("section-title")
        box.append(lab)
        editable = tid != "default" and not meta.get("placeholder")
        fx = meta.get("fx") or {}
        glow, grad = fx.get("glow") or {}, fx.get("gradient_border") or {}
        shader = fx.get("screen_shader") or {}
        distortion = fx.get("distortion") or {}
        lock_shader = fx.get("lock_shader") or {}
        self.fx_vals = {
            "glow": {"enabled": bool(glow.get("enabled", False)), "color": glow.get("color", "amber"),
                     "range": int(glow.get("range", 24)), "power": max(1, min(4, int(glow.get("power", 3))))},
            "gradient_border": {"spin": bool(grad.get("spin", False)),
                                "spin_seconds": int(grad.get("spin_seconds", 14))},
            "screen_shader": {"enabled": bool(shader.get("enabled", False)),
                              "shader": shader.get("shader", "crt-scanline.frag"),
                              "intensity": int(shader.get("intensity", 1))},
            "distortion": {"enabled": bool(distortion.get("enabled", False)),
                           "interval_seconds": int(distortion.get("interval_seconds", 15)),
                           "duration_ms": int(distortion.get("duration_ms", 220)),
                           "strength": int(distortion.get("strength", 2)),
                           "screen_desktop": bool(distortion.get("screen_desktop", False)),
                           "screen_lock": bool(distortion.get("screen_lock", False)),
                           "waybar": bool(distortion.get("waybar", False)),
                           "lockscreen": bool(distortion.get("lockscreen", False))},
            "lock_shader": {"enabled": bool(lock_shader.get("enabled", False)),
                            "intensity": int(lock_shader.get("intensity", 1))},
        }
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, css_classes=["setting"])
        grid = Gtk.Grid(column_spacing=12, row_spacing=6, hexpand=True)
        r = [0]
        dependents = {}   # (section, key) of a master switch -> [widgets gated on it]

        def gated(w, dep):
            if dep:
                dependents.setdefault(dep, []).append(w)
                w.set_sensitive(editable and self.fx_vals[dep[0]][dep[1]])
            else:
                w.set_sensitive(editable)
            return w

        def switch_row(label_text, section, key, dep=None):
            grid.attach(Gtk.Label(label=label_text, xalign=0), 0, r[0], 1, 1)
            sw = gated(Gtk.Switch(active=self.fx_vals[section][key], halign=Gtk.Align.START), dep)
            sw.connect("notify::active", lambda w, _p: self._fx_edit(tid, section, key, w.get_active()))
            if dep is None and (section, key) in (("glow", "enabled"), ("gradient_border", "spin"),
                                                    ("screen_shader", "enabled"), ("lock_shader", "enabled"),
                                                    ("distortion", "enabled")):
                sw.connect("notify::active", lambda w, _p, k=(section, key): self._fx_gate(dependents, k))
            grid.attach(sw, 1, r[0], 1, 1)
            r[0] += 1

        def spin_row(label_text, section, key, lo, hi, dep=None):
            grid.attach(Gtk.Label(label=label_text, xalign=0), 0, r[0], 1, 1)
            spin = gated(Gtk.SpinButton(adjustment=Gtk.Adjustment(lower=lo, upper=hi, step_increment=1,
                                                                   value=self.fx_vals[section][key])), dep)
            spin.connect("value-changed", lambda w: self._fx_edit(tid, section, key, int(w.get_value())))
            grid.attach(spin, 1, r[0], 1, 1)
            r[0] += 1

        def desc_row(text):
            d = Gtk.Label(label=text, xalign=0, wrap=True)
            d.add_css_class("hint")
            grid.attach(d, 0, r[0], 2, 1)
            r[0] += 1

        switch_row("Glow (window border)", "glow", "enabled")
        desc_row("Soft coloured halo around the focused window's border.")
        grid.attach(Gtk.Label(label="Glow colour", xalign=0), 0, r[0], 1, 1)
        dd = gated(Gtk.DropDown.new_from_strings(SWATCH_KEYS), ("glow", "enabled"))
        if self.fx_vals["glow"]["color"] in SWATCH_KEYS:
            dd.set_selected(SWATCH_KEYS.index(self.fx_vals["glow"]["color"]))
        dd.connect("notify::selected", lambda w, _p: self._fx_edit(tid, "glow", "color", SWATCH_KEYS[w.get_selected()]))
        grid.attach(dd, 1, r[0], 1, 1)
        r[0] += 1
        spin_row("Glow size (range)", "glow", "range", 4, 60, dep=("glow", "enabled"))
        spin_row("Glow intensity (power)", "glow", "power", 1, 4, dep=("glow", "enabled"))
        switch_row("Spinning gradient border", "gradient_border", "spin")
        desc_row("The active window's border blends between two of the theme's colours and "
                 "slowly rotates around the frame, instead of staying one flat colour.")
        spin_row("Spin speed (seconds/turn)", "gradient_border", "spin_seconds", 2, 60, dep=("gradient_border", "spin"))
        switch_row("CRT screen shader", "screen_shader", "enabled")
        desc_row("A faint old-monitor look across the whole screen: subtle scanlines plus a "
                 "hint of colour-fringing near the edges.")
        spin_row("CRT intensity (1-5)", "screen_shader", "intensity", 1, 5, dep=("screen_shader", "enabled"))
        switch_row("Lock screen CRT (separate from above)", "lock_shader", "enabled")
        desc_row("The lock screen's own CRT, fully independent of the desktop one above — turn "
                 "one on without the other, both on together (even at different intensities), "
                 "or neither. Switches the instant the lock screen opens/closes, no delay.")
        spin_row("Lock CRT intensity (1-5)", "lock_shader", "intensity", 1, 5, dep=("lock_shader", "enabled"))
        switch_row("Glitch pulse", "distortion", "enabled")
        desc_row("A brief chromatic-aberration flicker that fires on a timer, instead of a "
                 "constant effect. Screen+windows has independent desktop and lock-screen "
                 "switches (below) since they run at different times; Waybar and the "
                 "lock-screen's static pre-glitched wallpaper (hyprlock has no live-shader "
                 "support for a moving image, so that one's a still) are separate surfaces too.\n"
                 "The screen+windows surfaces need Hyprland to disable damage tracking to "
                 "animate at all — but that's now bounded to just the flash window itself "
                 "(a background timer flips it on right before each flash and off right "
                 "after), not left on for as long as this is enabled. Leaving it on "
                 "continuously is what froze this machine once before this fix — see "
                 "docs/troubleshooting/cyberpunk-shader-freeze.md.")
        spin_row("Every N seconds", "distortion", "interval_seconds", 2, 60, dep=("distortion", "enabled"))
        spin_row("Flash length (ms)", "distortion", "duration_ms", 50, 1000, dep=("distortion", "enabled"))
        spin_row("Strength (1-5)", "distortion", "strength", 1, 5, dep=("distortion", "enabled"))
        switch_row("  Screen + windows — desktop", "distortion", "screen_desktop",
                   dep=("distortion", "enabled"))
        switch_row("  Screen + windows — lock screen", "distortion", "screen_lock",
                   dep=("distortion", "enabled"))
        switch_row("  Also flash Waybar", "distortion", "waybar", dep=("distortion", "enabled"))
        switch_row("  Also glitch lock screen (static image)", "distortion", "lockscreen",
                   dep=("distortion", "enabled"))
        card.append(grid)
        if editable:
            reset = Gtk.Button(label="Reset fx to theme default", halign=Gtk.Align.START)
            reset.add_css_class("flat")
            reset.connect("clicked", lambda _b: self._fx_reset(tid))
            card.append(reset)
        box.append(card)
        if not editable:
            note = Gtk.Label(label="Default has no fx.", xalign=0)
            note.add_css_class("hint")
            box.append(note)

    def _fx_gate(self, dependents, master_key):
        section, key = master_key
        on = self.fx_vals[section][key]
        for w in dependents.get(master_key, []):
            w.set_sensitive(on)

    def _fx_edit(self, tid, section, key, value):
        self.fx_vals[section][key] = value
        if self._building:
            return
        TH.set_look_override(tid, "fx", self.fx_vals)
        if tid == TH.current():
            if self._fx_timer:
                GLib.source_remove(self._fx_timer)
            self._fx_timer = GLib.timeout_add(800, self._fx_apply)

    def _fx_apply(self):
        self._fx_timer = 0
        threading.Thread(target=TH.apply_fx_only, daemon=True).start()
        return False

    def _fx_reset(self, tid):
        u = TH._user()
        if "fx" in u.get("look", {}).get(tid, {}):
            del u["look"][tid]["fx"]
            TH._dump(TH.USER_FILE, u)
        self._build_right()
        if tid == TH.current():
            threading.Thread(target=TH.apply_fx_only, daemon=True).start()

    # -------------------------------------------------------------- presets
    def _presets_section(self, box, tid):
        lab = Gtk.Label(label="PRESETS", xalign=0)
        lab.add_css_class("section-title")
        box.append(lab)
        presets = TH.theme_presets(tid)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["setting"])
        if not presets:
            none = Gtk.Label(label="No saved presets yet for this look.", xalign=0)
            none.add_css_class("hint")
            card.append(none)
        for name in sorted(presets):
            row = Gtk.Box(spacing=8)
            row.append(Gtk.Label(label=name, xalign=0, hexpand=True))
            load_btn = Gtk.Button(label="Load")
            load_btn.connect("clicked", lambda _b, n=name: self._preset_load(tid, n))
            row.append(load_btn)
            del_btn = Gtk.Button(label="Delete")
            del_btn.add_css_class("destructive-action")
            del_btn.connect("clicked", lambda _b, n=name: self._preset_delete(tid, n))
            row.append(del_btn)
            card.append(row)
        box.append(card)

        save_card = Gtk.Box(spacing=10, css_classes=["setting"])
        entry = Gtk.Entry(hexpand=True, placeholder_text="Name this preset, e.g. custom1")
        save_card.append(entry)
        save_btn = Gtk.Button(label="Save current as preset")
        save_btn.add_css_class("primary")
        save_btn.connect("clicked", lambda _b: self._preset_save(tid, entry))
        save_card.append(save_btn)
        box.append(save_card)
        hint = Gtk.Label(label="A preset remembers this look's style and fx tweaks under a name "
                                "you pick, and stays part of this theme -- loading or saving one "
                                "never adds a new theme to the list on the left.",
                          xalign=0, wrap=True)
        hint.add_css_class("hint")
        box.append(hint)

    def _preset_save(self, tid, entry):
        name = entry.get_text().strip()
        try:
            TH.save_preset(tid, name, self.style_vals, self.fx_vals)
        except Exception as e:
            self.status.set_text(f"✗ {e}")
            return
        self._build_right()
        self.status.set_text(f"✓ saved preset “{name}”")      # after the rebuild, which makes a fresh status label

    def _preset_load(self, tid, name):
        try:
            TH.load_preset(tid, name)
        except Exception as e:
            self.status.set_text(f"✗ {e}")
            return
        self._build_right()
        self.status.set_text(f"✓ loaded preset “{name}”")
        if tid == TH.current():
            threading.Thread(target=TH.apply_look_only, daemon=True).start()

    def _preset_delete(self, tid, name):
        TH.delete_preset(tid, name)
        self._build_right()
        self.status.set_text(f"✓ deleted preset “{name}”")

    # ----------------------------------------------------------------- wallpapers
    def _wallpaper_section(self, box, tid):
        head = Gtk.Box(spacing=8)
        lab = Gtk.Label(label="WALLPAPERS", xalign=0, hexpand=True)
        lab.add_css_class("section-title")
        head.append(lab)
        folder = Gtk.Button(label="Add folder…")
        folder.connect("clicked", lambda _b: self._add_folder())
        add = Gtk.Button(label="Add images…")
        add.connect("clicked", lambda _b: self._add_images())
        nxt = Gtk.Button(label="Next wallpaper")
        nxt.connect("clicked", lambda _b: self._next())
        for w in (folder, add, nxt):
            head.append(w)
        box.append(head)
        hint = Gtk.Label(xalign=0, wrap=True, label=(
            "1. Add a folder of images for this look (say a Cyberpunk folder) — every image in it "
            "is in the look's set, and new files you drop in appear automatically. "
            "2. Apply the look. 3. Change wallpaper with SUPER+ALT+W, or set a timer below. "
            "Single files can still be ticked or added with Add images."))
        hint.add_css_class("hint")
        box.append(hint)

        self.folder_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.folder_box)
        self._fill_folders(tid)

        t = Gtk.Label(label="AUTOMATIC CHANGE  ·  applies to every look", xalign=0)
        t.add_css_class("section-title")
        box.append(t)
        box.append(RUI.RotationCard())

        t = Gtk.Label(label="IMAGES IN THIS LOOK", xalign=0, margin_top=6)
        t.add_css_class("section-title")
        box.append(t)
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=10,
                           row_spacing=10, min_children_per_line=3, max_children_per_line=3, margin_top=6)
        self.tiles = {}
        if TH.get_folders(tid):
            paths = [os.path.expanduser(p) for p in TH.pool(tid)]
        else:                               # no folder yet: offer every wallpaper to tick, as before
            paths = W.image_files()
            for p in TH.get_set(tid):
                if p and os.path.exists(os.path.expanduser(p)) and os.path.expanduser(p) not in paths:
                    paths.append(os.path.expanduser(p))
        if not paths:
            empty = Gtk.Label(label="No images yet — add a folder above.", xalign=0)
            empty.add_css_class("hint")
            box.append(empty)
        for p in paths:
            tl = Tile(self, p)
            self.tiles[p] = tl
            flow.append(tl)
        box.append(flow)
        self._refresh_tiles()

    def _fill_folders(self, tid):
        clear = self.folder_box.get_first_child()
        while clear:
            nxt = clear.get_next_sibling()
            self.folder_box.remove(clear)
            clear = nxt
        folders = TH.get_folders(tid)
        if not folders:
            note = Gtk.Label(xalign=0, wrap=True, label=(
                "No folder chosen — this look uses every image in ~/Pictures/Wallpapers "
                "(or just the files ticked below)."))
            note.add_css_class("hint")
            self.folder_box.append(note)
            return
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["setting"])
        for f in folders:
            row = Gtk.Box(spacing=10)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
            name = Gtk.Label(label=f, xalign=0)
            name.add_css_class("setting-label")
            n = len(TH.images_in(f))
            exists = os.path.isdir(os.path.expanduser(f))
            info = Gtk.Label(xalign=0, label=(f"{n} image{'s' if n != 1 else ''}" if exists
                                              else "folder not found — it may have moved"))
            info.add_css_class("hint" if exists and n else "status")
            if not exists or not n:
                info.add_css_class("err")
            col.append(name)
            col.append(info)
            row.append(col)
            rm = Gtk.Button(label="Remove", valign=Gtk.Align.CENTER)
            rm.connect("clicked", lambda _b, f=f: self._remove_folder(f))
            row.append(rm)
            card.append(row)
        self.folder_box.append(card)

    def _add_folder(self):
        dlg = Gtk.FileDialog(title="Choose a folder of wallpapers")
        dlg.set_initial_folder(Gio.File.new_for_path(W.T.WALL_DIR))

        def done(d, res):
            try:
                path = d.select_folder_finish(res).get_path()
            except GLib.Error:
                return
            TH.add_folder(self.sel, path)
            n = len(TH.images_in(path))
            self._build_right()
            self.status.set_text(f"✓ folder added ({n} images)" if n else
                                 "folder added, but it holds no images (jpg / png / webp)")

        dlg.select_folder(self, None, done)

    def _remove_folder(self, folder):
        TH.remove_folder(self.sel, folder)
        self._build_right()

    def _members(self):
        return {os.path.expanduser(p) for p in TH.get_set(self.sel)}

    def _refresh_tiles(self):
        m = self._members()
        ff = {p for f in TH.get_folders(self.sel) for p in TH.images_in(f)}
        for p, t in self.tiles.items():
            t.refresh(m, ff)

    def _short(self, p):
        return "~" + p[len(HOME):] if p.startswith(HOME + "/") else p

    def toggle_wallpaper(self, path):
        TH.toggle_in_set(self.sel, self._short(path))
        self._refresh_tiles()

    def use_wallpaper(self, path):
        short = self._short(path)
        # An image that already comes from one of the look's folders is in its pool;
        # copying it into the explicit set too left stale, untickable entries behind.
        if short not in TH.get_set(self.sel) and short not in TH.pool(self.sel):
            TH.toggle_in_set(self.sel, short)
        TH.set_active(self.sel, short)
        subprocess.Popen(["awww", "img", path, "--transition-type", "grow", "--transition-duration", "1"],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if self.sel == TH.current():
            TH.set_lock_wallpaper(ROOT, short)
        self._refresh_tiles()
        self.status.set_text("✓ wallpaper shown" + ("" if self.sel == TH.current()
                                                    else " — it becomes this look's wallpaper when you Apply"))

    def _next(self):
        p = TH.next_in_set(self.sel, TH.wallpaper_for(self.sel))
        if p:
            self.use_wallpaper(os.path.expanduser(p))

    def _add_images(self):
        flt = Gtk.FileFilter()
        flt.add_mime_type("image/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg = Gtk.FileDialog(title="Add wallpapers", filters=filters)
        dlg.set_initial_folder(Gio.File.new_for_path(W.T.WALL_DIR))

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            for i in range(files.get_n_items()):
                p = self._short(files.get_item(i).get_path())
                if p not in TH.get_set(self.sel):
                    TH.toggle_in_set(self.sel, p)
            self._build_right()

        dlg.open_multiple(self, None, done)

    # ---------------------------------------------------------------------- apply
    def apply(self, tid):
        if self._applying:
            return
        self._applying = True
        self.apply_btn.set_sensitive(False)
        self.status.set_text(f"applying {TH.theme_meta(tid)['name']}…")
        threading.Thread(target=self._apply_worker, args=(tid,), daemon=True).start()

    def _apply_worker(self, tid):
        try:
            msg = "✓ " + TH.apply(tid, ROOT)
        except Exception as e:
            msg = f"✗ {e}"
        GLib.idle_add(self._applied, msg)

    def _applied(self, msg):
        self._applying = False
        self.reload_css()                 # this window was recoloured on disk too
        self._fill_list()
        self.status.set_text(msg)
        return False


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.controlpanel.Looks",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)

    def do_command_line(self, cmdline):
        toggle = "--toggle" in cmdline.get_arguments()[1:]
        win = self.props.active_window
        if win is None:
            win = Looks(self)
        elif toggle and win.is_active():
            win.close()
            return 0
        win.present()
        return 0


if __name__ == "__main__":
    App().run(sys.argv)
