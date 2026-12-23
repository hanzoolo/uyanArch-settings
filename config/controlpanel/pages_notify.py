"""Settings > Notifications, below the rows: default sound + one entry per app.

Per app: sound (default / short curated list / more sounds / custom file / none),
volume (follow the main volume or its own), colour (theme palette role or any
colour), and how long it stays (global timeout / N seconds / until clicked),
plus "Send test". All values live in mako/config's controlpanel-notify
region (see notify_cfg.py); every change rewrites that region and reloads mako.
"""

import os
import subprocess
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import notify_cfg as N  # noqa: E402
import design  # noqa: E402  (the active look's fg for the empty-dot outline)

ROLE_LABEL = {"red": "Red", "amber": "Amber", "green": "Green", "cyan": "Cyan",
              "blue": "Blue", "purple": "Purple", "accent": "Theme accent"}
MODES = [("global", "Use the global time above"), ("timed", "Disappear after…"),
         ("stay", "Stay until I click it")]


def _label(text, css=None, **kw):
    kw.setdefault("xalign", 0)
    lab = Gtk.Label(label=text, **kw)
    if css:
        lab.add_css_class(css)
    return lab


def _ago(ts):
    if not ts:
        return "not yet"
    d = int(time.time() - ts)
    for n, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if d >= n:
            return f"{d // n} {unit} ago"
    return "just now"


def _swatch(hexcol, size=14):
    """A small coloured dot (DrawingArea, so it needs no per-colour CSS)."""
    da = Gtk.DrawingArea(content_width=size, content_height=size, valign=Gtk.Align.CENTER)
    rgba = Gdk.RGBA()
    has = bool(hexcol) and rgba.parse(hexcol)

    def draw(_a, cr, w, h):
        cr.arc(w / 2, h / 2, min(w, h) / 2 - 1, 0, 6.2832)
        if has:
            cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, 1)
            cr.fill()
        else:
            cr.set_source_rgba(*design.fg(), 0.35)   # look's fg: white on Default
            cr.set_line_width(1)
            cr.stroke()
    da.set_draw_func(draw)
    return da


def _pct_scale():
    """0..VOL_MAX volume slider showing its value as a percentage, with a mark at 100 %."""
    sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, N.VOL_MAX * 100, 5)
    sc.set_draw_value(True)
    sc.set_value_pos(Gtk.PositionType.RIGHT)
    sc.set_digits(0)
    sc.set_format_value_func(lambda _s, v: f"{v:.0f} %")
    sc.add_mark(100, Gtk.PositionType.BOTTOM, None)
    return sc


def _line(title, control, extra=None):
    row = Gtk.Box(spacing=10)
    row.append(_label(title, hexpand=True))
    row.append(control)
    if extra is not None:
        row.append(extra)
    return row


class SoundPicker(Gtk.Box):
    """DropDown of sounds + ▶ preview. Shows the short curated list; "More sounds…" swaps in
    every installed sound. `with_default` adds "Same as the default sound". `volume_fn` returns
    the volume previews should play at (None = the main volume)."""

    def __init__(self, value, on_change, with_default=False, volume_fn=None):
        super().__init__(spacing=6)
        self.on_change, self.with_default, self._building = on_change, with_default, True
        self.volume_fn = volume_fn or (lambda: None)
        self.value = value or "none"
        curated = [p for p, _n in N.curated_sounds()]
        self.show_all = self.value not in ("default", "none") and self.value not in curated
        self.drop = Gtk.DropDown()
        self.drop.set_enable_search(True)
        self._fill()
        self.drop.connect("notify::selected", self._picked)
        play = Gtk.Button(label="▶", tooltip_text="Play this sound")
        play.connect("clicked", lambda _b: N.play(self.resolved(), self.volume_fn()))
        self.append(self.drop)
        self.append(play)
        self._building = False

    def _fill(self):
        opts = [("default", "Same as the default sound")] if self.with_default else []
        opts.append(("none", "No sound"))
        if self.show_all:
            sounds = N.builtin_sounds()
            if self.value not in ("default", "none") and self.value not in sounds:
                sounds.insert(0, self.value)        # a file chosen from elsewhere earlier
            opts += [(p, N.nice_name(p)) for p in sounds]
        else:
            opts += N.curated_sounds()
            opts.append(("more", "More sounds…"))
        opts.append(("custom", "Custom file…"))
        self.opts = opts
        was, self._building = self._building, True
        self.drop.set_model(Gtk.StringList.new([lbl for _v, lbl in opts]))
        vals = [v for v, _l in opts]
        if self.value not in vals:
            self.value = opts[0][0]
        self.drop.set_selected(vals.index(self.value))
        self._building = was

    def resolved(self):
        if self.value == "default":
            return N.parse()[0].get("default_sound")
        return self.value

    def _set_quiet(self, value):
        self._building = True
        self.drop.set_selected([v for v, _l in self.opts].index(value))
        self._building = False

    def _picked(self, *_):
        if self._building:
            return
        v = self.opts[self.drop.get_selected()][0]
        if v == "more":
            self.show_all = True
            GLib.idle_add(self._expand)             # not inside the dropdown's own signal
            return
        if v == "custom":
            self._choose_file()
            return
        self.value = v
        self.on_change(v)
        N.play(self.resolved(), self.volume_fn())

    def _expand(self):
        self._fill()
        self.drop.activate()                        # reopen it so the full list is right there
        return False

    def _choose_file(self):
        filt = Gtk.FileFilter(name="Sounds (ogg, oga, wav, flac)")
        for ext in N.SOUND_EXT:
            filt.add_suffix(ext.lstrip("."))
        filters = Gio_list(filt)
        dlg = Gtk.FileDialog(title="Choose a notification sound", filters=filters)

        def done(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                self._set_quiet(self.value)          # cancelled: keep the old choice
                return
            try:
                path = N.import_sound(f.get_path())
            except OSError as e:
                self._set_quiet(self.value)
                self.on_change(None, error=str(e))
                return
            self.value = path
            self.on_change(path, rebuild=True)
            N.play(path, self.volume_fn())
        dlg.open(self.get_root(), None, done)


def Gio_list(*filters):
    from gi.repository import Gio
    store = Gio.ListStore.new(Gtk.FileFilter)
    for f in filters:
        store.append(f)
    return store


class AppEntry(Gtk.Box):
    """One app: header (dot, name, last seen) + expander with its three settings."""

    def __init__(self, owner, app, st, seen, pal):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.owner, self.app, self._building = owner, app, True
        self.add_css_class("setting")
        st = {**N.APP_DEFAULTS, **(st or {})}
        custom = app in owner.apps

        head = Gtk.Box(spacing=10)
        head.append(_swatch(N.resolve_colour(st["colour"], pal)))
        head.append(_label(app, "setting-label"))
        bits = [f"last {_ago(seen.get('last'))}"]
        if seen.get("count"):
            bits.append(f"{seen['count']}×")
        if not custom:
            bits.append("default settings")
        head.append(_label(" · ".join(bits), "hint", hexpand=True))
        self.exp = Gtk.Expander(child=None)
        self.exp.set_label_widget(head)
        self.exp.set_expanded(app in owner.expanded)
        self.exp.connect("notify::expanded", self._toggled)
        self.append(self.exp)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6)
        if seen.get("summary"):
            body.append(_label(f"Last message: “{seen['summary']}”", "hint", wrap=True))

        # sound
        body.append(_line("Sound", SoundPicker(st["sound"], self._sound, with_default=True,
                                               volume_fn=self._own_volume)))

        # volume: follow the main one, or this app's own
        own = st.get("volume")
        self.follow = Gtk.Switch(active=own is None, valign=Gtk.Align.CENTER,
                                 tooltip_text="Use the main volume from the Sound section")
        self.follow.connect("notify::active", self._follow)
        self.avol = _pct_scale()
        self.avol.set_size_request(200, -1)
        self.avol.set_value(round((own if own is not None else owner.head.get("volume", 1.0)) * 100))
        self.avol.set_visible(own is not None)
        self.avol.connect("value-changed", self._avol)
        self._avol_timer = 0
        vrow = Gtk.Box(spacing=8)
        vrow.append(_label("Use main volume", "hint"))
        vrow.append(self.follow)
        body.append(_line("Volume", vrow, self.avol))

        # colour
        self.col_opts = [("none", "No colour (normal border)")] + \
            [(f"role:{r}", f"{ROLE_LABEL[r]} — follows the Look") for r in N.ROLES]
        if st["colour"].startswith("#"):
            self.col_opts.append((st["colour"], f"My colour {st['colour']}"))
        self.col_opts.append(("pick", "Any colour…"))
        self.col = Gtk.DropDown.new_from_strings([l for _v, l in self.col_opts])
        vals = [v for v, _l in self.col_opts]
        self.col.set_selected(vals.index(st["colour"]) if st["colour"] in vals else 0)
        self.col.connect("notify::selected", self._colour)
        body.append(_line("Colour", self.col))

        # behaviour
        self.mode = Gtk.DropDown.new_from_strings([l for _v, l in MODES])
        self.mode.set_selected([m for m, _l in MODES].index(st["mode"]))
        self.mode.connect("notify::selected", self._mode)
        self.secs = Gtk.SpinButton(adjustment=Gtk.Adjustment(lower=1, upper=120, step_increment=1,
                                                             page_increment=5),
                                   numeric=True, tooltip_text="seconds")
        self.secs.set_value(int(st["seconds"]))
        self.secs.set_visible(st["mode"] == "timed")
        self.secs.connect("value-changed", self._secs)
        self._secs_timer = 0
        body.append(_line("Show it", self.mode, self.secs))

        btns = Gtk.Box(spacing=8)
        test = Gtk.Button(label="Send a test notification")
        test.connect("clicked", self._test)
        btns.append(test)
        if custom:
            reset = Gtk.Button(label="Back to default settings")
            reset.connect("clicked", lambda _b: owner.reset_app(app))
            btns.append(reset)
        body.append(btns)
        self.exp.set_child(body)
        self._building = False

    def _own_volume(self):
        """Volume previews use: this app's own, or None (= the main volume)."""
        if self.follow.get_active():
            return None
        return round(self.avol.get_value() / 100, 2)

    def _follow(self, *_):
        if self._building:
            return
        follow = self.follow.get_active()
        self.avol.set_visible(not follow)
        self.owner.update_app(self.app, volume=None if follow else self._own_volume(),
                              _clear=("volume",) if follow else ())

    def _avol(self, *_):
        if self._building:
            return
        if self._avol_timer:
            GLib.source_remove(self._avol_timer)

        def go():
            self._avol_timer = 0
            v = self._own_volume()
            self.owner.update_app(self.app, volume=v)
            snd = self.owner.apps.get(self.app, {}).get("sound", "default")
            N.play(self.owner.head.get("default_sound") if snd == "default" else snd, v)
            return False
        self._avol_timer = GLib.timeout_add(400, go)

    def _toggled(self, *_):
        (self.owner.expanded.add if self.exp.get_expanded() else self.owner.expanded.discard)(self.app)

    def _sound(self, v, rebuild=False, error=None):
        if error:
            self.owner.say(f"Could not copy that file: {error}", "err")
            return
        self.owner.update_app(self.app, rebuild=rebuild, sound=v)

    def _colour(self, *_):
        if self._building:
            return
        v = self.col_opts[self.col.get_selected()][0]
        if v != "pick":
            self.owner.update_app(self.app, rebuild=True, colour=v)
            return
        cur = self.owner.apps.get(self.app, {}).get("colour", "none")
        rgba = Gdk.RGBA()
        rgba.parse(N.resolve_colour(cur) or "#7db0ff")

        def done(d, res):
            try:
                c = d.choose_rgba_finish(res)
            except GLib.Error:
                self.owner.rebuild_later()    # cancelled: show the saved choice again
                return
            hexcol = "#%02x%02x%02x" % tuple(int(round(x * 255)) for x in (c.red, c.green, c.blue))
            self.owner.update_app(self.app, rebuild=True, colour=hexcol)
        Gtk.ColorDialog(title=f"Colour for {self.app}", with_alpha=False).choose_rgba(
            self.get_root(), rgba, None, done)

    def _mode(self, *_):
        if self._building:
            return
        m = MODES[self.mode.get_selected()][0]
        self.secs.set_visible(m == "timed")
        self.owner.update_app(self.app, mode=m, seconds=int(self.secs.get_value()))

    def _secs(self, *_):
        if self._building:
            return
        if self._secs_timer:
            GLib.source_remove(self._secs_timer)

        def go():
            self._secs_timer = 0
            self.owner.update_app(self.app, seconds=int(self.secs.get_value()))
            return False
        self._secs_timer = GLib.timeout_add(500, go)

    def _test(self, _b):
        try:
            subprocess.Popen(["notify-send", "-a", self.app, f"Test from {self.app}",
                              "This is how its notifications look and sound."],
                             start_new_session=True)
        except OSError as e:
            self.owner.say(str(e), "err")


class NotifyExtras(Gtk.Box):
    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.page, self.expanded, self._vol_timer = page, set(), 0
        self.head, self.apps = N.parse()
        N.seed_from_history()

        self.append(_label("SOUND", "section-title"))
        c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        c.add_css_class("setting")
        c.append(_label("Default sound", "setting-label"))
        c.append(_label("Plays for every notification unless the app has its own below. "
                        "The main volume applies to every app that doesn't set its own. "
                        "Do Not Disturb is always silent.", "hint", wrap=True))
        self.sound_box = Gtk.Box()
        c.append(self.sound_box)
        self.vol = _pct_scale()
        self.vol.set_hexpand(True)
        self.vol.set_size_request(220, -1)
        self.vol.connect("value-changed", self._volume)
        c.append(_line("Volume", self.vol))
        self.append(c)

        self.append(_label("APPS", "section-title"))
        self.append(_label("Every app that has sent a notification. Click one to give it its own "
                           "sound, colour and how long it stays. New apps appear here after "
                           "their first notification.", "hint", wrap=True))
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.append(self.list)

        add = Gtk.Box(spacing=8)
        self.entry = Gtk.Entry(placeholder_text="App name (exactly as it sends it)", hexpand=True)
        self.entry.connect("activate", self._add)
        b = Gtk.Button(label="Add app")
        b.connect("clicked", self._add)
        refresh = Gtk.Button(label="Refresh list")
        refresh.connect("clicked", lambda _b: self.reload())
        for w in (self.entry, b, refresh):
            add.append(w)
        self.append(add)
        self.status = _label("", "status", wrap=True)
        self.status.set_visible(False)
        self.append(self.status)
        self.reload()

    # -- state ---------------------------------------------------------------
    def reload(self):
        """Re-read the file (also used by the page's Revert)."""
        try:
            self.head, self.apps = N.parse()
        except OSError as e:
            self.say(f"Cannot read mako config: {e}", "err")
            return
        self.rebuild()

    def rebuild(self):
        for box in (self.sound_box, self.list):
            child = box.get_first_child()
            while child:
                nxt = child.get_next_sibling()
                box.remove(child)
                child = nxt
        self.sound_box.append(SoundPicker(self.head.get("default_sound") or "none", self._default_sound))
        self._vol_quiet = True
        self.vol.set_value(round(float(self.head.get("volume", N.HEAD_DEFAULTS["volume"])) * 100))
        self._vol_quiet = False
        seen, pal = N.load_seen(), N.palette()
        names = sorted(set(seen) | set(self.apps), key=lambda a: (-(seen.get(a, {}).get("last") or 0), a.lower()))
        if not names:
            self.list.append(_label("No notifications seen yet.", "hint"))
        for app in names:
            self.list.append(AppEntry(self, app, self.apps.get(app), seen.get(app, {}), pal))

    def save(self):
        try:
            N.write(self.head, self.apps)
        except Exception as e:      # noqa: BLE001 — show it, never crash the window
            self.say(f"Not saved: {e}", "err")
            return False
        ok, err = N.reload_mako()
        self.say("saved" if ok else f"saved, but mako did not reload: {err}", "ok" if ok else "err")
        return ok

    def update_app(self, app, rebuild=False, _clear=(), **changes):
        self.head, self.apps = N.parse()          # the file is the truth; never write stale state
        newly = app not in self.apps
        st = {**N.APP_DEFAULTS, **self.apps.get(app, {})}
        st.update({k: v for k, v in changes.items() if v is not None})
        for k in _clear:                          # None is a real value for these (e.g. volume)
            st[k] = N.APP_DEFAULTS[k]
        self.apps[app] = st
        self.save()
        if rebuild or newly:
            self.expanded.add(app)
            self.rebuild_later()

    def rebuild_later(self):
        """Rebuild from idle: never destroy a widget inside its own signal handler."""
        GLib.idle_add(lambda: (self.rebuild(), False)[-1])

    def reset_app(self, app):
        self.head, self.apps = N.parse()
        self.apps.pop(app, None)
        self.save()
        self.rebuild_later()

    def _default_sound(self, v, rebuild=False, error=None):
        if error:
            self.say(f"Could not copy that file: {error}", "err")
            return
        self.head, self.apps = N.parse()
        self.head["default_sound"] = v
        self.save()
        if rebuild:
            self.rebuild_later()

    def _volume(self, *_):
        if getattr(self, "_vol_quiet", False):
            return
        if self._vol_timer:
            GLib.source_remove(self._vol_timer)

        def go():
            self._vol_timer = 0
            self.head, self.apps = N.parse()
            self.head["volume"] = round(self.vol.get_value() / 100, 2)
            if self.save():
                N.play(self.head.get("default_sound"), self.head["volume"])
            return False
        self._vol_timer = GLib.timeout_add(400, go)

    def _add(self, *_):
        name = self.entry.get_text().strip()
        if not name:
            return
        self.entry.set_text("")
        self.expanded.add(name)
        self.update_app(name, rebuild=True)

    def say(self, text, cls=""):
        self.status.set_text(text)
        self.status.set_visible(bool(text))
        for c in ("ok", "err"):
            self.status.remove_css_class(c)
        if cls:
            self.status.add_css_class(cls)
