"""The wallpaper-rotation card, shared by the Looks window and Settings > Appearance.

It only edits themes/user.json ("rotate"); rotate.py's daemon re-reads that every few
seconds, so there is nothing to apply. Switching a timer on starts the daemon if it is
not already running (hyprland.conf starts it at login)."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import rotate as R  # noqa: E402


class RotationCard(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("setting")
        self._loading, self._timer = False, 0

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.desk = self._spin(grid, 0, "Change the desktop wallpaper every",
                               "minutes — 0 keeps the current one")
        self.lock = self._spin(grid, 1, "Change the lock screen every",
                               "minutes — 0 makes it follow the desktop wallpaper")
        grid.attach(Gtk.Label(label="Shuffle", xalign=0), 0, 2, 1, 1)
        self.shuffle = Gtk.Switch(halign=Gtk.Align.START, valign=Gtk.Align.CENTER)
        self.shuffle.connect("notify::active", lambda *_: self._edited())
        grid.attach(self.shuffle, 1, 2, 1, 1)
        note = Gtk.Label(label="random instead of in order — also for the keys", xalign=0)
        note.add_css_class("hint")
        grid.attach(note, 2, 2, 1, 1)
        self.append(grid)

        keys = Gtk.Label(xalign=0, wrap=True, label=(
            "Keys: SUPER+ALT+W next wallpaper · SUPER+ALT+SHIFT+W previous. They use the "
            "active look's folders, and need no timer."))
        keys.add_css_class("hint")
        self.append(keys)
        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("status")
        self.append(self.status)
        self.connect("map", lambda *_: self.load())

    def _spin(self, grid, row, text, hint):
        grid.attach(Gtk.Label(label=text, xalign=0), 0, row, 1, 1)
        w = Gtk.SpinButton(adjustment=Gtk.Adjustment(lower=0, upper=1440, step_increment=1,
                                                     page_increment=10), digits=0, numeric=True)
        w.connect("value-changed", lambda *_: self._edited())
        grid.attach(w, 1, row, 1, 1)
        h = Gtk.Label(label=hint, xalign=0)
        h.add_css_class("hint")
        grid.attach(h, 2, row, 1, 1)
        return w

    def load(self):
        s = R.settings()
        self._loading = True
        self.desk.set_value(s["desktop_min"])
        self.lock.set_value(s["lock_min"])
        self.shuffle.set_active(s["shuffle"])
        self._loading = False
        self.status.set_text("")

    def _edited(self):
        if self._loading:
            return
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(500, self._save)      # debounce hold-to-repeat

    def _save(self):
        self._timer = 0
        d, l_ = int(self.desk.get_value()), int(self.lock.get_value())
        R.save_settings(desktop_min=d, lock_min=l_, shuffle=self.shuffle.get_active())
        if d or l_:
            R.ensure_running()
        parts = [f"desktop every {d} min" if d else "", f"lock screen every {l_} min" if l_ else ""]
        self.status.set_text("✓ saved — " + ", ".join(p for p in parts if p) if d or l_
                             else "✓ saved — no automatic changes")
        return False
