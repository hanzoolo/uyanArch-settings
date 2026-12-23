"""Shared widgets and the Store: the catalog plus everything measured about it."""
import os
import shlex
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from pages_extra import _page_box, _section, _title  # noqa: E402,F401
from pages_more import card, clear, confirm, in_thread, kv, label, say, status_label  # noqa: E402,F401
from sysadmin import procs  # noqa: E402,F401
from sysadmin.apps import aur, catalog, storage  # noqa: E402

KIND_NOTE = {"exact": "exact", "measured": "measured", "matched": "name-matched", "none": "",
             "pending": "", "unknown": "", "pss": "PSS", "partial": "partial PSS", "rss": "RSS"}


def set_icon(img, name):
    """Set an image from a desktop-entry icon value, falling back to a generic icon."""
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    if name and name.startswith("/") and os.path.exists(name):
        img.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(name)))
    elif name and theme.has_icon(name):
        img.set_from_icon_name(name)
    else:
        img.set_from_icon_name("application-x-executable")


def icon(name, size=32):
    img = Gtk.Image(pixel_size=size)
    set_icon(img, name)
    return img


def path_label(text, css="hint"):
    """A path or other unbroken token: wraps anywhere, so it cannot widen the window."""
    return label(text, css, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True,
                 max_width_chars=48)


def kv_wrap(box, key, value):
    row = Gtk.Box(spacing=10)
    row.append(label(key, "metric-name", width_chars=12))
    row.append(label(value, "metric-value", hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                     selectable=True, max_width_chars=34))
    box.append(row)


def tag(text):
    return label(text, "tag")


def ellipsized(text, css=None, **kw):
    lab = label(text, css, ellipsize=Pango.EllipsizeMode.END, **kw)
    lab.set_max_width_chars(kw.get("max_width_chars", 40))
    return lab


def banner(text):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    b.add_css_class("banner")
    b.append(label(text, wrap=True))
    return b


def measure_row(box, name, m):
    """One storage line: the figure, and how it is known. The accuracy is never left off."""
    row = Gtk.Box(spacing=10)
    row.append(label(name, "metric-name", width_chars=16))
    row.append(label(storage.show(m), "metric-value", width_chars=11, xalign=1))
    row.append(tag(storage.KIND_LABELS.get(m["kind"], m["kind"])))
    box.append(row)
    if m.get("note"):
        box.append(label(m["note"], "hint", wrap=True))
    return row


def launch_argv(rec):
    """How to start this app: through the compositor, so it does not inherit this window's
    environment (GSK_RENDERER=cairo) or die with it. None when there is nothing to start."""
    vis = [x for x in rec["launchers"] if x["visible"]]
    best = next((x for x in vis if x["id"] == rec.get("desktop_id")), vis[0] if vis else None)
    if best is None:
        if rec["source"] == "appimage" and rec["path"]:
            return ["hyprctl", "dispatch", "exec", shlex.quote(rec["path"])]
        return None
    stem = shlex.quote(best["id"][:-len(".desktop")])
    if best["terminal"]:
        return ["hyprctl", "dispatch", "exec", f"foot gtk-launch {stem}"]
    return ["hyprctl", "dispatch", "exec", f"gtk-launch {stem}"]


class Store:
    """The window's single source of data. Listeners run on the UI thread."""

    def __init__(self):
        self.cat, self.assoc, self.error = None, {}, None
        self.loading = False
        self.running, self.scan_state = {}, ""
        self.listeners, self.measure_listeners = [], []
        self.files = {}                          # id -> {"config":M,"data":M,"cache":M}
        self._gen = 0
        self.runner = None                       # tests replace the removal Runner here

    def notify(self):
        for f in self.listeners:
            f()

    def load(self, refresh=False):
        if self.loading:
            return
        self.loading = True
        self.error = None
        self.notify()

        def work():
            cat = catalog.get(refresh)
            if refresh:
                storage.forget_measurements()
            aur.apply(cat)
            assoc = storage.associate_all(cat)
            return cat, assoc

        def done(res):
            self.loading = False
            if isinstance(res, Exception):
                self.error = str(res)
            else:
                self.cat, self.assoc = res
                self.files = {}
                self._remember()
                self._gen += 1
                self._measure(self._gen)
            self.notify()

        def guarded():
            try:
                return work()
            except Exception as e:               # noqa: BLE001 - shown in the window's error state
                return e
        in_thread(guarded, done)

    def _remember(self):
        for rec in self.cat.records:
            self._summary(rec)

    def _summary(self, rec):
        cs = self.assoc.get(rec["id"])
        if cs is not None or rec["kind"] != "system":
            b = storage.breakdown(rec, self.cat, measure=False, cands=cs or [])
            self.files[rec["id"]] = b
            if rec["size"]["kind"] == "pending":
                rec["size_now"] = b["install"]

    def _measure(self, gen):
        """Fill in sizes one path at a time, off the UI thread. A new load abandons this one."""
        todo = [c["path"] for cs in self.assoc.values() for c in cs]
        todo += [r["path"] for r in self.cat.records if r["size"]["kind"] == "pending" and r["path"]]
        todo = list(dict.fromkeys(todo))

        def go():
            for i, p in enumerate(todo):
                if gen != self._gen:
                    return
                if storage.du_cached(p) is None:
                    storage.du(p)
                if i % 8 == 0:
                    GLib.idle_add(self._progress, gen, f"Measuring data {i + 1} of {len(todo)}…")
            GLib.idle_add(self._progress, gen, "")
        threading.Thread(target=go, daemon=True).start()

    def _progress(self, gen, text):
        if gen == self._gen:
            self.scan_state = text
            if not text:
                self._remember()
            for f in self.measure_listeners:
                f()
        return False

    def size_of(self, rec):
        return rec.get("size_now") or rec["size"]

    def file_total(self, rec):
        """Measured user files for sorting and the list line, with the weakest label. None when
        nothing is known. A display total for one app, never added across apps."""
        b = self.files.get(rec["id"])
        if not b:
            return None, None
        vals = [b[k] for k in ("config", "data", "cache") if b[k]["value"]]
        if not vals:
            return None, None
        kind = "matched" if any(v["kind"] == "matched" for v in vals) else "measured"
        return sum(v["value"] for v in vals), kind

    def poll_running(self, sampler):
        """Cheap: which apps have processes. No memory or CPU work."""
        def work():
            if self.cat is None:
                return None
            return sampler.sample(self.cat, pss=False)

        def done(rows):
            if rows is None:
                return
            ids = {r["id"] for r in rows if r["id"] and r["state"] in ("window", "background")}
            changed = ids != set(self.running)
            self.running = {i: True for i in ids}
            for rec in self.cat.records:
                rec["running"] = rec["id"] in ids
            if changed:
                for f in self.measure_listeners:
                    f()
        in_thread(work, done)


def run_detached(argv):
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
