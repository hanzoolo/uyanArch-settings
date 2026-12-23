"""Settings > Quotes, under "Your quotes": the list in ~/.local/share/waybar/quotes.txt.

One quote per line, blank lines ignored. That's the format waybar/scripts/quote.sh,
phrase.sh (bar centre) and the lock-screen label read, and they read it fresh every time,
so an edit here shows at the next lock, the next notification, or within ~15 s on the bar.

Add (Enter), edit in place (saved on Enter or when the field loses focus), remove,
replace or extend the whole list from a text file (inline confirm), or open the file in
a text editor. Before the first change in a session the file is copied aside
(backends.backup); every write is atomic.
Tests: QUOTES_FILE points it at a sandbox (and then backs up next to that file).
"""

import os
import shutil
import subprocess
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

import backends as B  # noqa: E402

_SANDBOX = bool(os.environ.get("QUOTES_FILE"))
QUOTES = os.environ.get("QUOTES_FILE") or os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "waybar", "quotes.txt")
LIST_MAX = 440                                 # px of list before it scrolls (~10 rows)


def _label(text, css=None, **kw):
    kw.setdefault("xalign", 0)
    lab = Gtk.Label(label=text, **kw)
    if css:
        lab.add_css_class(css)
    return lab


def clean(lines):
    """The shape every reader expects: one quote per line, no blanks, no edge spaces."""
    return [ln.strip() for ln in lines if ln.strip()]


def read_quotes(path=None):
    try:
        with open(path or QUOTES, encoding="utf-8", errors="replace") as fh:
            return clean(fh.read().splitlines())
    except OSError:
        return []


_backed_up = set()


def write_quotes(quotes, path=None):
    path = path or QUOTES
    quotes = clean(quotes)
    if os.path.exists(path) and path not in _backed_up:
        if _SANDBOX:
            shutil.copy2(path, f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        else:
            B.backup(path)                      # controlpanel/backups/<session>/
        _backed_up.add(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.part"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("".join(q + "\n" for q in quotes))
    if os.path.exists(path):
        shutil.copymode(path, tmp)
    os.replace(tmp, path)
    return quotes


class QuoteRow(Gtk.Box):
    def __init__(self, owner, text):
        super().__init__(spacing=8)
        self.owner, self.saved = owner, text
        self.entry = Gtk.Entry(text=text, hexpand=True)
        self.entry.connect("activate", lambda _e: owner.save_edits())
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda _c: owner.save_edits())
        self.entry.add_controller(focus)
        rm = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove this quote")
        rm.add_css_class("flat")
        rm.connect("clicked", lambda _b: owner.remove(self))
        self.append(self.entry)
        self.append(rm)


class QuoteEditor(Gtk.Box):
    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.page = page
        self.rows = []
        self._pending = None                   # quotes from a picked file, awaiting the confirm

        self.append(_label("Your quotes. One per line in " + QUOTES.replace(B.HOME, "~", 1) +
                           ". Changes are saved as you make them and show up everywhere "
                           "quotes are on.", "hint", wrap=True))

        add = Gtk.Box(spacing=8)
        add.add_css_class("setting")
        self.add_entry = Gtk.Entry(placeholder_text="Write a new quote, then press Enter",
                                   hexpand=True)
        self.add_entry.connect("activate", self._add)
        add_btn = Gtk.Button(label="Add")
        add_btn.connect("clicked", self._add)
        add.append(self.add_entry)
        add.append(add_btn)
        self.append(add)

        self.count = _label("", "section-title")
        self.append(self.count)
        self.listbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.listbox.add_css_class("setting")
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         max_content_height=LIST_MAX, propagate_natural_height=True)
        self.scroll.set_overlay_scrolling(False)   # an overlay bar would cover the trash buttons
        self.scroll.set_child(self.listbox)
        self.append(self.scroll)

        tools = Gtk.Box(spacing=8)
        self.file_btn = Gtk.Button(label="Replace or extend from a file…")
        self.file_btn.connect("clicked", self._pick_file)
        edit_btn = Gtk.Button(label="Open in a text editor")
        edit_btn.connect("clicked", self._open_editor)
        reload_btn = Gtk.Button(label="Reload")
        reload_btn.set_tooltip_text("Read the file again (after editing it elsewhere)")
        reload_btn.connect("clicked", lambda _b: self.reload())
        for w in (self.file_btn, edit_btn, reload_btn):
            tools.append(w)
        self.append(tools)

        # inline confirm for a picked file: Replace (focused, so Enter goes ahead) / Add / Cancel
        self.sure = Gtk.Box(spacing=10)
        self.sure_q = _label("", wrap=True, hexpand=True)
        self.yes = Gtk.Button(label="Replace")
        self.yes.add_css_class("primary")
        self.yes.connect("clicked", lambda _b: self._apply_file(replace=True))
        self.also = Gtk.Button(label="Add to my list")
        self.also.connect("clicked", lambda _b: self._apply_file(replace=False))
        no = Gtk.Button(label="Cancel")
        no.connect("clicked", lambda _b: self._confirm(None))
        for w in (self.sure_q, self.yes, self.also, no):
            self.sure.append(w)
        self.sure.set_visible(False)
        self.append(self.sure)

        self.status = _label("", "status", wrap=True)
        self.status.set_visible(False)
        self.append(self.status)

        self._shown_once = False
        self.connect("map", self._mapped)      # pick up edits made in a text editor meanwhile
        self.reload()

    # -- list ----------------------------------------------------------------------------
    def _mapped(self, *_):
        if self._shown_once:
            GLib.idle_add(lambda: (self.reload(), False)[-1])
        self._shown_once = True

    def reload(self):
        quotes = read_quotes()
        if [r.saved for r in self.rows] == quotes:
            self._count()                       # (an empty file still needs its label)
            return
        child = self.listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.listbox.remove(child)
            child = nxt
        self.rows = []
        for q in quotes:
            row = QuoteRow(self, q)
            self.rows.append(row)
            self.listbox.append(row)
        self._count()

    def _count(self):
        n = len(self.rows)
        self.count.set_label("NO QUOTES YET" if n == 0 else f"{n} QUOTE{'S' if n != 1 else ''}")
        # a floor as well as a cap: the page is itself a ScrolledWindow, and once the page
        # overflows its viewport hands children their MINIMUM height, which for a nested
        # scroller is one row. Floor = the list's own height, up to LIST_MAX.
        nat = self.listbox.measure(Gtk.Orientation.VERTICAL, -1)[1]
        self.scroll.set_min_content_height(min(LIST_MAX, nat))

    def _write(self, quotes, msg):
        try:
            write_quotes(quotes)
        except OSError as e:
            self._say(f"✗ couldn't save: {e}", "err")
            return False
        for r in self.rows:
            r.saved = r.entry.get_text().strip()
        self._say(msg, "ok")
        return True

    def _say(self, text, cls):
        for c in ("ok", "err"):
            self.status.remove_css_class(c)
        self.status.add_css_class(cls)
        self.status.set_label(text)
        self.status.set_visible(bool(text))

    # -- editing -------------------------------------------------------------------------
    def _add(self, *_):
        text = self.add_entry.get_text().strip()
        if not text:
            return
        current = [r.entry.get_text() for r in self.rows]
        if text in clean(current):
            self._say("That quote is already in the list.", "err")
            return
        if self._write(current + [text], "✓ added"):   # the row appears only once saved
            row = QuoteRow(self, text)
            self.rows.append(row)
            self.listbox.append(row)
            self.add_entry.set_text("")
            self._count()
            GLib.idle_add(lambda: (self.scroll.get_vadjustment().set_value(
                self.scroll.get_vadjustment().get_upper()), False)[-1])

    def save_edits(self):
        if all(r.entry.get_text().strip() == r.saved for r in self.rows):
            return
        texts = [r.entry.get_text() for r in self.rows]
        for r in [r for r in self.rows if not r.entry.get_text().strip()]:
            self._drop(r)                       # an emptied field = removed
        self._write(texts, "✓ saved")
        self._count()

    def _drop(self, row):
        self.rows.remove(row)
        self.listbox.remove(row)

    def remove(self, row):
        self._drop(row)
        self._write([r.entry.get_text() for r in self.rows], "✓ removed")
        self._count()

    # -- whole file ----------------------------------------------------------------------
    def _pick_file(self, _b):
        flt = Gtk.FileFilter()
        flt.set_name("Text files")
        flt.add_mime_type("text/plain")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg = Gtk.FileDialog(title="Quotes from a text file (one per line)", filters=filters)

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            self.offer_file(path)

        dlg.open(self.get_root(), None, done)

    def offer_file(self, path):
        new = read_quotes(path)
        if not new:
            self._say(f"✗ no quotes found in {os.path.basename(path)} (one per line)", "err")
            return
        self._pending = new
        self.sure_q.set_label(f"Replace your {len(self.rows)} quotes with the {len(new)} in "
                              f"{os.path.basename(path)}, or add them to your list?")
        self._confirm(new)

    def _confirm(self, pending):
        self._pending = pending
        self.sure.set_visible(pending is not None)
        self.file_btn.set_sensitive(pending is None)
        if pending is not None:
            self.yes.grab_focus()

    def _apply_file(self, replace):
        new = self._pending or []
        self._confirm(None)
        if replace:
            quotes, msg = new, f"✓ replaced: {len(new)} quotes (the old list is backed up)"
        else:
            have = clean(r.entry.get_text() for r in self.rows)
            extra = [q for q in dict.fromkeys(new) if q not in have]
            quotes, msg = have + extra, f"✓ added {len(extra)} new quotes"
        if self._write(quotes, msg):
            self.rows = []                      # force a rebuild from the file
            self.reload()

    def _open_editor(self, _b):
        if not os.path.exists(QUOTES):
            write_quotes([])
        try:
            subprocess.Popen(["xdg-open", QUOTES], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._say("Opened. Press Reload here after saving it.", "ok")
        except OSError as e:
            self._say(f"✗ {e}", "err")
