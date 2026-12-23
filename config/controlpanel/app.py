#!/usr/bin/env python3
"""Settings — one GTK4 window for the values that live in many config files.

Pages are generated from schema.PAGES; each row reads its value from the native
file (backends.py) every time the window opens and writes it straight back in
place. Nothing is cached here. `--toggle` closes the window if it is focused.
It opens on Home (pages_home.py: user card + one tile per schema.SECTIONS entry); a section's
page shows a side panel of that section's pages, a Back arrow and a breadcrumb. The search box (type anywhere,
Ctrl+F) uses schema.search() and jumps to the matching row, opening its tab / "More options".
"""

import os
import subprocess
import sys
import threading

# cairo: Settings hosts Apps & Storage, which polls while shown; GTK's default renderer would load
# the NVIDIA driver into the process (dotfiles/gtk-architecture.md, Renderer).
os.environ.setdefault("GSK_RENDERER", "cairo")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import backends as B  # noqa: E402
import schema as S    # noqa: E402
import pages_extra as X  # noqa: E402
import pages_display as PD  # noqa: E402
import pages_more as M  # noqa: E402
import pages_notify as PN  # noqa: E402
import pages_close as PC  # noqa: E402
import pages_quotes as PQ  # noqa: E402
import pages_profile as P  # noqa: E402
import pages_terminal as PT  # noqa: E402
import pages_home as PH  # noqa: E402
import pages_system as PS  # noqa: E402
import pages_apps as PA  # noqa: E402
from appman.pane import AppsPane  # noqa: E402
import design  # noqa: E402  (the active look's shape + accent, see design.py)
import layers as L  # noqa: E402  (layered headings, group colours, preview column)

HOME = os.path.expanduser("~")
SEARCH_PAGE = "__search__"          # stack name of the results page (no tile)


class Row(Gtk.Box):
    """One setting: label + hint on the left, control on the right, status below."""

    def __init__(self, st: S.Setting, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.st, self.page, self._loading, self._timer = st, page, False, 0
        self._ok = False          # loaded without error (a failed row stays disabled)
        self.add_css_class("setting")

        top = Gtk.Box(spacing=12)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        lab = Gtk.Label(label=st.label, xalign=0)
        lab.add_css_class("setting-label")
        text.append(lab)
        if st.hint:
            hint = Gtk.Label(label=st.hint, xalign=0, wrap=True)
            hint.add_css_class("hint")
            text.append(hint)
        top.append(text)
        self.control = self._make_control()
        self.control.set_valign(Gtk.Align.CENTER)
        top.append(self.control)
        self.append(top)

        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("status")
        self.status.set_visible(False)
        self.append(self.status)

    # -- control construction ------------------------------------------------
    def _make_control(self):
        st = self.st
        if st.kind == "spin":
            adj = Gtk.Adjustment(lower=st.lo, upper=st.hi, step_increment=st.step,
                                 page_increment=st.step * 5)
            w = Gtk.SpinButton(adjustment=adj, digits=st.digits, numeric=True)
            w.connect("value-changed", lambda _w: self._edited())
        elif st.kind == "switch":
            w = Gtk.Switch()
            w.connect("notify::active", lambda *_: self._edited())
        elif st.kind == "choice":
            w = Gtk.DropDown.new_from_strings([lbl for _v, lbl in st.choices])
            w.connect("notify::selected", lambda *_: self._edited())
        elif st.kind == "file":
            w = Gtk.Box(spacing=6)
            self.entry = Gtk.Entry(width_chars=28, editable=False)
            btn = Gtk.Button(label="Choose…")
            btn.connect("clicked", self._pick_file)
            w.append(self.entry)
            w.append(btn)
        else:  # button
            w = Gtk.Button(label=st.label)
            w.connect("clicked", lambda _b: subprocess.Popen(
                st.cmd, start_new_session=True, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL))
        return w

    # -- reading / writing ---------------------------------------------------
    def value(self):
        """Displayed value (float / bool / choice value / path string)."""
        st = self.st
        if st.kind == "spin":
            return self.control.get_value()
        if st.kind == "switch":
            return self.control.get_active()
        if st.kind == "choice":
            return st.choices[self.control.get_selected()][0]
        return self.entry.get_text()

    def set_widget(self, v):
        self._loading = True
        try:
            k = self.st.kind
            if k == "spin":
                self.control.set_value(float(v))
            elif k == "switch":
                self.control.set_active(bool(v))
            elif k == "choice":
                vals = [c[0] for c in self.st.choices]
                self.control.set_selected(vals.index(v) if v in vals else 0)
            elif k == "file":
                self.entry.set_text(str(v))
        finally:
            self._loading = False

    def load(self):
        """Read the native file. On failure the row disables itself and says why."""
        st = self.st
        if st.kind == "button":
            return
        try:
            raw = st.backend.get()
            if st.kind == "spin":
                v = float(raw) / st.scale
            elif st.kind == "switch":
                v = B.to_bool(raw)
            else:
                v = raw
            self.set_widget(v)
            self._orig = self._file_value(self.value())   # staged pages: "changed?" compares to this
            self._ok = True
            self.control.set_sensitive(True)
            self._say("", "")
        except (B.ConfigError, OSError, ValueError) as e:
            self._ok = False
            self.control.set_sensitive(False)
            self._say(f"unavailable: {e}", "err")

    def _file_value(self, v):
        st = self.st
        if st.kind == "spin":
            n = v * st.scale
            return int(round(n)) if (st.digits == 0 or st.scale != 1) else round(n, st.digits)
        if st.kind == "switch":
            return "true" if v else "false"
        return v

    # -- editing -------------------------------------------------------------
    def is_on(self):
        """For rows that others `require`: a switch that is on, or a spin above its minimum."""
        v = self.value()
        if self.st.kind == "spin":
            return v > self.st.lo
        return bool(v)

    def _edited(self):
        if self._loading:
            return
        self.page.update_deps()     # grey/ungrey dependants immediately, not after the debounce
        if self._timer:
            GLib.source_remove(self._timer)
        # debounce: hold-to-repeat on a spin button must not restart hypridle 30x
        self._timer = GLib.timeout_add(250 if self.page.staged else 600, self._commit)

    def _commit(self):
        self._timer = 0
        if self.page.staged:                 # held until the page's Apply (value captured now:
            fv = self._file_value(self.value())        # the write runs off the GTK thread)
            if fv == getattr(self, "_orig", None):
                self.page.unstage(self.st.id)
                self._say("", "")
            else:
                be = self.st.backend
                self.page.stage(self.st.id, lambda: be.set(fv), self.st.apply)
                self._say("changed · not saved until Apply", "")
            return False
        v = self.value()
        extra = self.st.on_change(v, self.page.values()) if self.st.on_change else {}
        for sid, nv in extra.items():
            self.page.rows[sid].set_widget(nv)
        if extra:
            self.page.update_deps()
        touched = [self] + [self.page.rows[s] for s in extra]
        self._say("applying…", "")
        threading.Thread(target=self._write_all, args=(touched,), daemon=True).start()
        return False

    def _write_all(self, rows):
        msg, cls, applied = "", "ok", set()
        try:
            for r in rows:
                r.st.backend.set(r._file_value(r.value()))
            for r in rows:
                if r.st.apply not in applied:
                    applied.add(r.st.apply)
                    msg = B.ACTIONS[r.st.apply]()
            msg = "✓ " + msg
        except Exception as e:  # surface, never crash the window
            msg, cls = f"✗ {e}", "err"
        GLib.idle_add(self._say, msg, cls)

    def _say(self, text, cls):
        self.status.set_text(text)
        self.status.set_visible(bool(text))
        for c in ("ok", "err"):
            self.status.remove_css_class(c)
        if cls:
            self.status.add_css_class(cls)
        return False

    def _pick_file(self, _b):
        flt = Gtk.FileFilter()
        flt.set_name("Images")
        flt.add_mime_type("image/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg = Gtk.FileDialog(title=self.st.label, filters=filters)

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            if path.startswith(HOME + "/"):
                path = "~" + path[len(HOME):]
            self.set_widget(path)
            self._edited()

        dlg.open(self.get_root(), None, done)


class Page(Gtk.ScrolledWindow):
    """staged=True (Terminal): edits are held in `pending` until apply_pending(); the page's
    frame (pages_terminal.TerminalFrame) shows the preview and the Apply / Discard bar.
    `header` may be a widget, or a callable taking this page (editors that stage changes)."""

    def __init__(self, title, sections, header=None, extra=None, staged=False, layers=None,
                 extra_at=None, tab_widgets=None, header_tab=None):
        """Tabs come from schema.PAGE_TABS[title]: a switcher under the title, one box per tab;
        tab_widgets {tab: callable(page)} fills a hand-built tab (Power & sleep › Fan), and
        header_tab puts the header inside that tab instead of above the switcher. Rows marked
        `advanced` sit in a closed "More options (N)" drawer under their section."""
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.title = title
        self.rows = {}
        self.sections = sections
        self.layers = layers
        self.staged, self.pending, self.draft_listeners = staged, {}, []
        self.header_w = None
        self._row_tab, self._drawer_of = {}, {}      # setting id -> tab / (revealer, button)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=18, margin_bottom=18, margin_start=24, margin_end=24)
        head = Gtk.Label(label=S.label_of(title), xalign=0)   # the side-panel name ("Screens")
        head.add_css_class("page-title")
        box.append(head)
        tabs = S.PAGE_TABS.get(title)
        self.tab_stack, tab_box = None, {}
        if tabs:
            self.tab_stack = Gtk.Stack(vhomogeneous=False, hhomogeneous=False,
                                       transition_type=Gtk.StackTransitionType.NONE)
            for tab, _pre in tabs:
                tab_box[tab] = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                self.tab_stack.add_titled(tab_box[tab], tab, tab)
            # the page scrolls as one: a new tab starts at its top
            self.tab_stack.connect("notify::visible-child",
                                   lambda *_: self.get_vadjustment().set_value(0))
        if header is not None:
            if callable(header) and not isinstance(header, Gtk.Widget):
                header = header(self)
            self.header_w = header
            (tab_box[header_tab] if header_tab in tab_box else box).append(header)
        if tabs:
            switcher = Gtk.StackSwitcher(stack=self.tab_stack, halign=Gtk.Align.START)
            switcher.add_css_class("page-tabs")
            box.append(switcher)
            box.append(self.tab_stack)
        files = []
        self.extra_w = None
        cur_tab = None
        for sec, settings in sections:
            tab = S.tab_of(title, sec) if tabs else None
            if tabs and tab is None:
                tab = tabs[0][0]                       # never lose a section the tabs forgot
            target = tab_box[tab] if tab else box
            if layers is not None and tab != cur_tab and hasattr(layers, "_last"):
                layers._last = []                      # each tab starts with its group heading
            cur_tab = tab
            row_cls = None
            if layers is not None:             # path titles -> group / region / part headings
                for w in layers.heads(sec):    # (layers.Layers)
                    target.append(w)
                # a hand-built part (extra_at) brings its own titles: only the group heading
                t = (layers.title(sec, True) if settings
                     else None if sec == extra_at else layers.info(sec))
                row_cls = layers.row_class(sec)
            else:
                t = Gtk.Label(label=sec.upper(), xalign=0)
                t.add_css_class("section-title")
            if t is not None:
                target.append(t)
            more = [st for st in settings if st.advanced]
            drawer = None
            for st in [st for st in settings if not st.advanced] + more:
                row = Row(st, self)
                if row_cls:
                    row.add_css_class(row_cls)
                self.rows[st.id] = row
                if tab:
                    self._row_tab[st.id] = tab
                if st.advanced:
                    if drawer is None:
                        drawer = self._drawer(target, len(more))
                    drawer[0].get_child().append(row)
                    self._drawer_of[st.id] = drawer
                else:
                    target.append(row)
                if st.backend:
                    files += [f for f in st.backend.files if f not in files]
            if extra is not None and sec == extra_at:   # a hand-built part under its own heading
                self.extra_w = extra(self)
                if row_cls:
                    self.extra_w.add_css_class(row_cls)
                target.append(self.extra_w)
        for tab, make in (tab_widgets or {}).items():
            if tab in tab_box:
                tab_box[tab].append(make(self))
        files += [f for f in getattr(self.header_w, "files", ()) if f not in files]
        self.files = files
        if extra is not None and self.extra_w is None:  # a page-specific widget, at the bottom
            self.extra_w = extra(self)
            box.append(self.extra_w)
        foot = Gtk.Box(spacing=10)
        foot.add_css_class("footer")
        revert = Gtk.Button(label="Revert this page to how it was when I opened Settings")
        revert.connect("clicked", self._revert)
        self.note = Gtk.Label(xalign=0, hexpand=True)
        self.note.add_css_class("status")
        foot.append(revert)
        foot.append(self.note)
        if self.rows:                      # pages with no settings (Storage) have nothing to revert
            box.append(foot)
        self.box = box
        self.set_child(box)
        self.reload()

    @staticmethod
    def _drawer(target, n):
        """A section's "More options (N)" button + its closed revealer (a Revealer, not an
        Expander: a closed Expander unparents its child, and reveal() must reach the rows)."""
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # SLIDE_DOWN, not NONE: a closed revealer with transition NONE (or CROSSFADE) keeps its
        # child's full height, leaving a blank gap where the hidden rows would be
        rev = Gtk.Revealer(child=inner, reveal_child=False, transition_duration=150,
                           transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        btn = Gtk.Button(label=f"More options ({n})", halign=Gtk.Align.START)
        btn.add_css_class("more-options")
        btn.n = n

        def toggle(_b):
            Page._open_drawer(rev, btn, not rev.get_reveal_child())
        btn.connect("clicked", toggle)
        target.append(btn)
        target.append(rev)
        return rev, btn

    @staticmethod
    def _open_drawer(rev, btn, show, instant=False):
        if instant:                       # search / --find: full size now, so the scroll lands
            rev.set_transition_duration(0)
        rev.set_reveal_child(show)
        rev.set_transition_duration(150)
        btn.set_label("Fewer options" if show else f"More options ({btn.n})")

    def show_tab(self, tab):
        if self.tab_stack is not None and self.tab_stack.get_child_by_name(tab):
            self.tab_stack.set_visible_child_name(tab)
            return True
        return False

    def reveal(self, setting_id):
        """Scroll a row into view and focus its control (search results land here): its tab
        first, then its "More options" drawer."""
        row = self.rows.get(setting_id)
        if row is None:
            return False
        tab = self._row_tab.get(setting_id)
        if tab:
            self.show_tab(tab)
        drawer = self._drawer_of.get(setting_id)
        if drawer is not None:
            self._open_drawer(*drawer, True, instant=True)
        # Viewport.scroll_to (GTK >= 4.12) waits for layout; computing the offset by hand
        # was wrong on a page shown for the first time (its rows were not allocated yet).
        # After a tab switch / drawer open the new rows get sizes on the next frame.
        def land():
            if row.control.get_sensitive():
                row.control.grab_focus()
            vp = self.get_child()
            if isinstance(vp, Gtk.Viewport):
                vp.scroll_to(row, None)
            return False
        if tab or drawer is not None:
            GLib.timeout_add(60, land)
        else:
            land()
        return False

    def values(self):
        return {sid: r.value() for sid, r in self.rows.items() if r.st.kind != "button"}

    def reload(self):
        for r in self.rows.values():
            r.load()
        self.update_deps()
        if hasattr(getattr(self, "extra_w", None), "reload"):   # e.g. Notifications' per-app list
            self.extra_w.reload()
        if hasattr(getattr(self, "header_w", None), "reload"):
            self.header_w.reload()

    # -- staged pages: changes wait for Apply ----------------------------------------
    def stage(self, key, write, apply=None):
        """Hold a change until Apply. write() does the file write (called off the GTK thread);
        apply is a backends.ACTIONS key run once after all writes."""
        self.pending[key] = (write, apply)
        self.draft_changed()

    def unstage(self, key):
        self.pending.pop(key, None)
        self.draft_changed()

    def draft_changed(self):
        for fn in self.draft_listeners:
            fn()

    def discard_pending(self):
        self.pending.clear()
        self.reload()
        self.draft_changed()

    def apply_pending(self, done=None):
        """Write every held change, run each apply action once; done(errors) on the GTK thread.
        Succeeded changes leave `pending`; failed ones stay, so nothing typed is lost."""
        items = list(self.pending.items())

        def work():
            errors, ok, applied, msgs = [], [], set(), []
            for key, (write, _apply) in items:
                try:
                    write()
                    ok.append(key)
                except Exception as e:  # surface, never crash the window
                    errors.append(str(e))
            for key, (_w, apply) in items:
                if key in ok and apply and apply not in applied:
                    applied.add(apply)
                    try:
                        msgs.append(B.ACTIONS[apply]())
                    except Exception as e:
                        errors.append(str(e))
            GLib.idle_add(finish, errors, ok)

        def finish(errors, ok):
            saved = dict(items)
            for k in ok:                    # only the entry that was written: an edit made
                if self.pending.get(k) is saved[k]:     # while saving stays pending
                    self.pending.pop(k)
            if not errors and not self.pending:
                self.reload()
            self.draft_changed()
            if done:
                done(errors)
            return False

        threading.Thread(target=work, daemon=True).start()

    def update_deps(self):
        """A row with `requires` is editable only while the row it depends on is on."""
        for r in self.rows.values():
            dep = self.rows.get(r.st.requires) if r.st.requires else None
            if dep is not None:
                r.control.set_sensitive(r._ok and dep._ok and dep.is_on())

    def _revert(self, _b):
        done = B.restore(self.files)
        self.pending.clear()
        self.reload()
        self.draft_changed()
        if not done:                       # nothing restored: no restarts, no reloads
            self.note.set_text("nothing changed yet this session")
            return
        # only the apply actions of rows whose files came back (a Revert on Date & time must
        # not restart Waybar unless the bar's clock file was restored); a restored file no row
        # owns (a header's) falls back to every action on the page, as before
        owned = {f for r in self.rows.values() if r.st.backend for f in r.st.backend.files}
        acts = {r.st.apply for r in self.rows.values()
                if r.st.backend and set(r.st.backend.files) & set(done)}
        if set(done) - owned:
            acts |= {r.st.apply for r in self.rows.values() if r.st.backend}
        errs = []
        for act in sorted(a for a in acts if a):
            try:
                B.ACTIONS[act]()
            except Exception as e:  # surface, never crash the window
                errs.append(str(e))
        self.note.set_text("restored" + (f" — but: {'; '.join(errs)}" if errs else ""))


def _preview_notify():
    import pages_notify_preview as M_
    return M_.Preview, None


def _preview_display():
    import pages_display_preview as M_
    return M_.Preview, M_.hover_extras


def _preview_input():
    import pages_input_preview as M_
    return M_.Preview, None


def _preview_waybar():
    import pages_waybar_preview as M_
    return M_.Preview, None


def _preview_night():
    import pages_night_preview as M_
    return M_.Preview, None


# pages with a drawn live preview beside them: title -> () -> (Preview class, hover_extras)
PREVIEWS = {"Notifications": _preview_notify, "Display": _preview_display, "Input": _preview_input,
            "Waybar": _preview_waybar, "Night light": _preview_night}


class Window(Gtk.ApplicationWindow):
    def reload_css(self):
        """Re-read style.css — called after a theme switch recoloured it on disk."""
        design.load(self.prov, os.path.join(HERE, "style.css"), "settings")
        L.load_css()                           # the group colours of the layered pages

    def __init__(self, app):
        super().__init__(application=app, title="Settings", default_width=1360,
                         default_height=820)       # = the Hyprland window rule (hyprland.conf)
        self.add_css_class("cp")
        self.prov = Gtk.CssProvider()
        self.reload_css()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.prov, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        geo = Gtk.CssProvider()                # Apps & Storage geometry (no colour literal)
        geo.load_from_path(os.path.join(HERE, "apps.css"))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), geo, Gtk.STYLE_PROVIDER_PRIORITY_USER)

        self.stack = stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                                       hexpand=True, vexpand=True)
        stack.add_titled(Gtk.Box(), S.HOME_PAGE, S.HOME_PAGE)   # placeholder: first = default page
        stack.add_titled(X.AppearancePage(self.reload_css), "Appearance", "Appearance")
        stack.add_titled(P.ProfileGate(), S.PROFILE_PAGE, S.PROFILE_PAGE)
        self._staged = []                     # frames of staged pages (unsaved-changes prompts)
        for title, sections in S.PAGES:
            header, header_tab, tab_widgets = None, None, None
            layers = L.Layers.for_page(title, sections, S.PAGE_HUES.get(title))
            if title == "Terminal":           # preview + Apply/Discard around a staged page
                frame = PT.TerminalFrame(Page(title, sections, PT.DesignEditor, staged=True,
                                              layers=layers))
                self._staged.append(frame)
                stack.add_titled(frame, title, title)
                continue
            if title == "Dashboard":           # layered headings + live screenshot beside it
                import pages_dashboard as PDB
                stack.add_titled(PDB.DashboardFrame(Page(title, sections, None, X.DashboardExtras,
                                                         layers=PDB.make_layers(sections))),
                                 title, title)
                continue
            if title == "Performance":         # live meters above the power rows
                header = X.Monitor()
            if title == "Date & time":         # live clock + the hardware-clock fact
                header = PS.DateTimeHeader
            extra = {"Notifications": PN.NotifyExtras, "Display": PD.RefreshRates,
                     "Closing windows": PC.CloseRules, "Quotes": PQ.QuoteEditor,
                     "Date & time": PS.TimezonePicker}.get(title)
            page = Page(title, sections, header, extra, layers=layers,
                        extra_at=S.EXTRA_AT.get(title), tab_widgets=tab_widgets,
                        header_tab=header_tab)
            preview = PREVIEWS.get(title)      # drawn live preview on the right (layers.py)
            if preview is not None:
                make, extras = preview()
                stack.add_titled(L.PreviewFrame(page, make, extras), title, title)
            else:
                stack.add_titled(page, title, title)
        self.apps = AppsPane()                # Apps & Storage: Overview / Installed / Running / Storage
        stack.add_titled(self.apps, S.APPS_PAGE, S.APPS_PAGE)
        for title, page in (("Sound", M.AudioPage), ("Network", M.NetworkPage),
                            ("Updates", M.UpdatesPage), ("Snapshots", M.SnapshotsPage),
                            ("Fan", X.FanPage), ("About", PS.AboutPage),
                            ("Default apps", PA.DefaultAppsPage)):
            stack.add_titled(page(), title, title)
        stack.add_titled(PA.AutostartPage(self._open_target), "Autostart", "Autostart")

        # Home: built last, so it knows which pages exist (one missing from SECTIONS -> "Other")
        built = [n for n in self._stack_names() if n not in (S.HOME_PAGE, S.PROFILE_PAGE)]
        others = self._others = [n for n in built if n not in S.home_pages()]
        self.home = PH.HomePage(self.open_page, self._snapshot, others)
        stack.remove(stack.get_child_by_name(S.HOME_PAGE))
        stack.add_titled(self.home, S.HOME_PAGE, S.HOME_PAGE)
        stack.set_visible_child_name(S.HOME_PAGE)

        # search results: a stack page with no tile
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                               margin_top=18, margin_bottom=18, margin_start=24, margin_end=24)
        res_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.results)
        stack.add_named(res_scroll, SEARCH_PAGE)
        self._hits, self._before_search, self._search_timer = [], None, 0

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self._build_header())
        body = Gtk.Box()
        body.append(self._build_side(others))
        body.append(stack)
        box.append(body)
        self.set_child(box)

        stack.connect("notify::visible-child", self._left_staged)
        stack.connect("notify::visible-child-name", lambda *_: self._sync_header())
        self._sync_header()
        self.connect("close-request", self._closing)

        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._key)
        self.add_controller(key)
        self.search.set_key_capture_widget(self)   # typing anywhere starts a search

    # -- unsaved changes on a staged page (Terminal) ---------------------------------
    def _left_staged(self, *_):
        """Leaving a staged page with unsaved changes: go back to it and ask in its strip
        (inline, like the other confirms); Apply / Discard then continue to the chosen page."""
        cur = self.stack.get_visible_child()
        target = self.stack.get_visible_child_name()
        if target == SEARCH_PAGE:
            return                             # typing a search keeps the draft; no prompt
        for fr in self._staged:
            if fr is not cur and fr.inner_page.pending:
                self.stack.set_visible_child(fr)
                fr.ask_unsaved(lambda t=target: self.stack.set_visible_child_name(t))
                return

    def _closing(self, _w):
        for fr in self._staged:
            if fr.inner_page.pending:
                self.stack.set_visible_child(fr)
                fr.ask_unsaved(self.close)
                return True                    # closes again after Apply / Discard
        return False

    # -- header bar + navigation ---------------------------------------------------
    def _stack_names(self):
        out, child = [], self.stack.get_first_child()
        while child is not None:
            out.append(self.stack.get_page(child).get_name())
            child = child.get_next_sibling()
        return out

    def _build_side(self, others=()):
        """The side panel: one list per section (glyph + label per page); shows the current
        page's section, hidden on Home, Search and Profile."""
        self.side = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE, vhomogeneous=False)
        self.side.add_css_class("looklist")
        self.side.add_css_class("cp-side")
        self.side.set_size_request(230, -1)
        self.side_rows = {}                    # page -> (section, ListBoxRow)
        sections = list(S.SECTIONS) + ([("Other", "\uf128", "",
                                         [(p, "\uf128", p) for p in others])] if others else [])
        for sec, _g, _b, pages in sections:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=14)
            head = Gtk.Label(label=sec.upper(), xalign=0, margin_start=16, margin_bottom=4)
            head.add_css_class("section-title")
            col.append(head)
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
            lb.add_css_class("looklist")
            for page, glyph, lab in pages:
                if not self.stack.get_child_by_name(page):
                    continue
                row = Gtk.ListBoxRow()
                row.page_name = page
                inner = Gtk.Box(spacing=12)
                g = Gtk.Label(label=glyph, width_chars=2)
                g.add_css_class("tag")
                g.add_css_class("side-glyph")
                inner.append(g)
                inner.append(Gtk.Label(label=lab, xalign=0))
                row.set_child(inner)
                lb.append(row)
                self.side_rows[page] = (sec, row)
            lb.connect("row-activated", lambda _l, r: self.open_page(r.page_name))
            col.append(lb)
            self.side.add_named(col, sec)
        return self.side

    def _sync_side(self, name):
        sec, row = self.side_rows.get(name, (None, None))
        self.side.set_visible(sec is not None)
        if sec is None:
            return
        self.side.set_visible_child_name(sec)
        lb = row.get_parent()
        if lb.get_selected_row() is not row:
            lb.select_row(row)

    def _open_target(self, kind, target):
        """Autostart's "Its own switch ›": a setting id (find) or a page."""
        if kind == "find":
            self.find_setting(target)
        else:
            self.open_page(target)

    def _build_header(self):
        """Back ‹ · breadcrumb (Home › section › page) · search."""
        bar = Gtk.Box(spacing=8, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        bar.add_css_class("cp-header")
        self.back_btn = Gtk.Button(label="\uf060")
        self.back_btn.add_css_class("cp-back")
        self.back_btn.set_tooltip_text("Back to Home  (Esc, Alt+Left)")
        self.back_btn.connect("clicked", lambda _b: self.go_back())
        bar.append(self.back_btn)
        self.crumbs = Gtk.Box(spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
        self.crumbs.add_css_class("crumbs")
        bar.append(self.crumbs)
        self.search = Gtk.SearchEntry(placeholder_text="Search settings…  (Ctrl+F)",
                                      width_chars=32)
        self.search.connect("search-changed", self._search_changed)
        self.search.connect("activate", lambda _e: self._open_hit(0))
        self.search.connect("stop-search", lambda _e: self._clear_search())
        bar.append(self.search)
        return bar

    def _crumb(self, text, fn=None):
        if fn is None:
            lab = Gtk.Label(label=text)
            lab.add_css_class("crumb-here")
            return lab
        b = Gtk.Button(label=text)
        b.add_css_class("crumb")
        b.connect("clicked", lambda _b: fn())
        return b

    def _sync_header(self):
        name = self.stack.get_visible_child_name()
        self.back_btn.set_visible(name != S.HOME_PAGE)
        child = self.crumbs.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.crumbs.remove(child)
            child = nxt
        if name == S.HOME_PAGE:
            parts = [self._crumb("Settings")]
        else:
            parts = [self._crumb("Home", self.go_home)]
            if name == SEARCH_PAGE:
                parts.append(self._crumb("Search"))
            else:
                sec = S.section_of(name) or ("Account" if name == S.PROFILE_PAGE else None)
                if sec and sec != "Account":
                    parts.append(self._crumb(sec, lambda c=sec: self.open_page(c)))
                elif sec:
                    parts.append(self._crumb(sec))
                parts.append(self._crumb(S.label_of(name)))
        self._sync_side(name)
        for i, w in enumerate(parts):
            if i:
                sep = Gtk.Label(label="›")
                sep.add_css_class("crumb-sep")
                self.crumbs.append(sep)
            self.crumbs.append(w)

    def open_page(self, name, view=None):
        """Show a page (and its tab, or Apps & Storage view). Old names go through OLD_PAGES;
        a section's name opens its first page (a page of the same name wins: Display)."""
        if name in S.OLD_PAGES:
            name, view = S.OLD_PAGES[name][0], view or S.OLD_PAGES[name][1]
        if self.stack.get_child_by_name(name) is None and name in S.SECTION_NAMES:
            name = S.first_page(name)
        elif name == "Other" and getattr(self, "_others", None):
            name = self._others[0]
        w = self.stack.get_child_by_name(name)
        if w is None:
            return False
        self.stack.set_visible_child_name(name)
        if view:
            if w is self.apps:
                self.apps.set_view(view)
            else:
                inner = getattr(w, "inner_page", w)
                if isinstance(inner, Page):
                    inner.show_tab(view)
        return True

    def go_home(self):
        self.stack.set_visible_child_name(S.HOME_PAGE)

    def go_back(self):
        if self.stack.get_visible_child_name() == SEARCH_PAGE:
            self._clear_search()
        else:
            self.go_home()

    def _snapshot(self):
        """Home › Take snapshot: Snapshots with the comment box focused; Create stays a click."""
        self.open_page("Snapshots")
        page = self.stack.get_child_by_name("Snapshots")
        entry = getattr(page, "comment", None)
        if entry is not None:
            GLib.timeout_add(250, lambda: (entry.grab_focus(), False)[1])

    # -- search ------------------------------------------------------------------
    def _search_changed(self, entry):
        if self._search_timer:
            GLib.source_remove(self._search_timer)
        self._search_timer = GLib.timeout_add(150, self._run_search)

    def _run_search(self):
        self._search_timer = 0
        q = self.search.get_text().strip()
        if not q:
            if self.stack.get_visible_child_name() == SEARCH_PAGE:
                self.stack.set_visible_child_name(self._before_search or S.HOME_PAGE)
            return False
        if self.stack.get_visible_child_name() != SEARCH_PAGE:
            self._before_search = self.stack.get_visible_child_name()
        self._hits = S.search(q)
        child = self.results.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.results.remove(child)
            child = nxt
        head = Gtk.Label(label=f"Search: {q}", xalign=0)
        head.add_css_class("page-title")
        self.results.append(head)
        if not self._hits:
            none = Gtk.Label(label="No settings match. Try another word (e.g. “blur”, "
                             "“wifi”, “timeout”, “cursor”).", xalign=0, wrap=True)
            none.add_css_class("hint")
            self.results.append(none)
        for i, h in enumerate(self._hits):
            self.results.append(self._hit_card(i, h))
        self.stack.set_visible_child_name(SEARCH_PAGE)
        return False

    def _hit_card(self, i, h):
        btn = Gtk.Button()
        btn.add_css_class("setting")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        lab = Gtk.Label(label=h.label, xalign=0, wrap=True)
        lab.add_css_class("setting-label")
        inner.append(lab)
        path = h.page + (f"  ›  {h.section}" if h.section and h.section != h.page else "")
        where = Gtk.Label(label=path, xalign=0, wrap=True)
        where.add_css_class("tag")
        inner.append(where)
        if h.hint:
            hint = Gtk.Label(label=h.hint, xalign=0, wrap=True, lines=2,
                             ellipsize=Pango.EllipsizeMode.END)
            hint.add_css_class("hint")
            inner.append(hint)
        btn.set_child(inner)
        btn.connect("clicked", lambda _b: self._open_hit(i))
        return btn

    def _open_hit(self, i):
        if not (0 <= i < len(self._hits)):
            return
        self.goto(self._hits[i])

    def find_setting(self, setting_id):
        """`controlpanel --find <id>` (Quick Settings' search, 2026-12-09): open the page that
        holds the setting and reveal its row, exactly like clicking it in our own search."""
        hit = next((h for h, _kw in S._index() if h.setting_id == setting_id), None)
        if hit is None:
            return False
        self.goto(hit)
        return True

    def goto(self, h):
        """Show a search Hit: its page (and Apps & Storage tab), then scroll to its row."""
        self.open_page(h.page, h.view)
        page = self.stack.get_child_by_name(h.page)
        page = getattr(page, "inner_page", page)       # a staged page sits inside its frame
        if h.setting_id and isinstance(page, Page):
            # wait for the crossfade to end: during it the page's size is still settling
            # and a scroll made then lands short
            def when_settled():
                if self.stack.get_transition_running():
                    return True
                GLib.idle_add(page.reveal, h.setting_id)
                return False
            GLib.timeout_add(30, when_settled)
        elif isinstance(page, Gtk.ScrolledWindow):
            page.get_vadjustment().set_value(0)

    def _clear_search(self):
        self.search.set_text("")             # search-changed → returns to the earlier page

    def _key(self, _c, kv, _code, state):
        if kv == Gdk.KEY_f and state & Gdk.ModifierType.CONTROL_MASK:
            self.search.grab_focus()
            return True
        if kv == Gdk.KEY_Escape:
            if self.stack.get_visible_child() is self.apps and self.apps.busy():
                return False                   # mid-uninstall: Esc never closes Settings
            if self.search.get_text():
                self._clear_search()
            elif self.stack.get_visible_child_name() != S.HOME_PAGE:
                self.go_home()                 # Esc steps out: page -> Home -> close
            else:
                self.close()
            return True
        if kv == Gdk.KEY_Left and state & Gdk.ModifierType.ALT_MASK:
            self.go_back()
            return True
        return False


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.controlpanel.Settings",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)

    def do_command_line(self, cmdline):
        args = cmdline.get_arguments()[1:]
        toggle = "--toggle" in args
        page = args[args.index("--page") + 1] if "--page" in args and \
            args.index("--page") + 1 < len(args) else None
        view = args[args.index("--view") + 1] if "--view" in args and \
            args.index("--view") + 1 < len(args) else None
        find = args[args.index("--find") + 1] if "--find" in args and \
            args.index("--find") + 1 < len(args) else None
        win = self.props.active_window
        if win is None:
            win = Window(self)
        elif toggle and win.is_active():
            win.close()
            return 0
        if page:                               # old names resolve in open_page (OLD_PAGES)
            win.open_page(page, view)
        if find:
            win.find_setting(find)
        win.present()
        return 0


if __name__ == "__main__":
    App().run(sys.argv)
