"""Installed: the searchable catalog on the left, details on the right. GtkListView creates
rows only for what is on screen, so the ~1150 records of the full list stay cheap."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GObject, Gtk, Pango  # noqa: E402

from sysadmin.apps import catalog, storage  # noqa: E402

from .common import banner, clear, label, set_icon, tag  # noqa: E402
from .details import DetailPane  # noqa: E402

KINDS = [("graphical", "Graphical apps"), ("tool", "Developer tools & CLI"), ("system", "Libraries & system"),
         (None, "All kinds")]
SORTS = [("name", "Name"), ("size", "Install size"), ("data", "Files outside install"), ("date", "Install date")]


class Item(GObject.Object):
    def __init__(self, rec):
        super().__init__()
        self.rec = rec


class InstalledPage(Gtk.Box):
    def __init__(self, store, on_uninstall):
        super().__init__(hexpand=True, vexpand=True)
        self.store = store
        self._rows = {}                          # list item -> refill function, for bound rows
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, margin_top=14,
                       margin_bottom=8, margin_start=14, margin_end=14)
        self.search = Gtk.SearchEntry(placeholder_text="Search name, description or package")
        self.search.connect("search-changed", lambda _e: self._refilter())
        left.append(self.search)

        bar = Gtk.Box(spacing=6)
        self.kind = Gtk.DropDown.new_from_strings([k[1] for k in KINDS])
        self.source = Gtk.DropDown.new_from_strings(["All sources"])
        self.sort = Gtk.DropDown.new_from_strings(["Sort: " + s[1] for s in SORTS])
        self._sources = [None]
        for d in (self.kind, self.source):
            d.connect("notify::selected", lambda *_: self._refilter())
        self.sort.connect("notify::selected", lambda *_: self.sorter.changed(Gtk.SorterChange.DIFFERENT))
        for d in (self.kind, self.source, self.sort):
            bar.append(d)
        left.append(bar)
        self.count = label("", "hint")
        left.append(self.count)

        self.model = Gio.ListStore(item_type=Item)
        self.filter = Gtk.CustomFilter.new(self._match, None)
        self.sorter = Gtk.CustomSorter.new(self._cmp, None)
        fm = Gtk.FilterListModel(model=self.model, filter=self.filter)
        sm = Gtk.SortListModel(model=fm, sorter=self.sorter)
        self.sel = Gtk.SingleSelection(model=sm, autoselect=False, can_unselect=True)
        self.sel.connect("notify::selected-item", self._selected)
        fac = Gtk.SignalListItemFactory()
        fac.connect("setup", self._setup)
        fac.connect("bind", self._bind)
        self.view = Gtk.ListView(model=self.sel, factory=fac)
        self.view.add_css_class("looklist")
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.scroll.set_child(self.view)
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(self.scroll, "list")
        self.empty = label("", "hint", wrap=True, xalign=0.5, valign=Gtk.Align.CENTER)
        self.stack.add_named(self.empty, "empty")
        self.spin = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        self.spin.append(Gtk.Spinner(spinning=True))
        self.spin.append(label("Reading packages, Flatpak and desktop entries…", "hint", xalign=0.5))
        self.stack.add_named(self.spin, "loading")
        self.err = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        self.stack.add_named(self.err, "error")
        left.append(self.stack)
        self.append(left)

        self.detail = DetailPane(store, on_uninstall)
        self.detail.set_size_request(430, -1)
        self.detail.add_css_class("detail-pane")
        self.detail.set_hexpand(False)
        self.append(self.detail)

        store.listeners.append(self.render)
        store.measure_listeners.append(self._measured)

    # ---------------------------------------------------------------- data
    def render(self):
        s = self.store
        if s.error:
            clear(self.err)
            self.err.append(banner(f"Could not read the application list: {s.error}"))
            b = Gtk.Button(label="Try again", halign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b: s.load(True))
            self.err.append(b)
            self.stack.set_visible_child_name("error")
            return
        if s.cat is None or s.loading:
            if s.cat is None:
                self.stack.set_visible_child_name("loading")
            return
        keep = self.selected_id()
        self.model.remove_all()
        self.model.splice(0, 0, [Item(r) for r in s.cat.records])
        have = sorted({r["source"] for r in s.cat.records})
        wanted = [None] + have
        if wanted != self._sources:
            cur = self._sources[self.source.get_selected()]
            self._sources = wanted
            self.source.set_model(Gtk.StringList.new(
                ["All sources"] + [catalog.SOURCE_LABELS.get(x, x) for x in have]))
            self.source.set_selected(wanted.index(cur) if cur in wanted else 0)
        self._refilter()
        if keep:
            self.select(keep)

    def _measured(self):
        if not self.store.scan_state:
            self.sorter.changed(Gtk.SorterChange.DIFFERENT)
        # Visible rows re-read their figures.
        self.view.queue_draw()
        self._rebind()

    def _rebind(self):
        for fn in list(self._rows.values()):
            fn()

    # ---------------------------------------------------------------- list
    def _setup(self, _f, li):
        row = Gtk.Box(spacing=10)
        row.add_css_class("app-row")
        img = Gtk.Image(pixel_size=32)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        name = label("", "app-title", ellipsize=Pango.EllipsizeMode.END)
        sub = label("", "hint", ellipsize=Pango.EllipsizeMode.END)
        text.append(name)
        text.append(sub)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        size = label("", "app-size", xalign=1)
        extra = label("", "hint", xalign=1)
        right.append(size)
        right.append(extra)
        src = tag("")
        src.set_width_chars(9)
        run = label("●", "status", tooltip_text="Running")
        run.add_css_class("ok")
        for w in (img, text, right, src, run):
            row.append(w)
        li.set_child(row)
        li._w = (img, name, sub, size, extra, src, run)

    def _bind(self, _f, li):
        rec = li.get_item().rec
        img, name, sub, size, extra, src, run = li._w

        def fill():
            m = self.store.size_of(rec)
            size.set_text(storage.show(m))
            size.set_tooltip_text(storage.KIND_LABELS.get(m["kind"], ""))
            v, kind = self.store.file_total(rec)
            extra.set_text(f"+ {storage.human(v)} files" if v else "")
            extra.set_tooltip_text(storage.KIND_LABELS.get(kind, "") if kind else None)
            run.set_visible(bool(rec["running"]))

        set_icon(img, rec["icon"])
        name.set_text(rec["name"])
        sub.set_text(rec["desc"] or rec["kind_reason"])
        src.set_text(rec["source_label"].split(" (")[0])
        fill()
        self._rows[id(li)] = fill

    def _match(self, item, _d):
        r = item.rec
        k = KINDS[self.kind.get_selected()][0]
        if k and r["kind"] != k:
            return False
        s = self._sources[self.source.get_selected()] if self.source.get_selected() < len(self._sources) else None
        if s and r["source"] != s:
            return False
        q = self.search.get_text().strip().lower()
        if not q:
            return True
        hay = " ".join(x for x in (r["name"], r["desc"], r["pkg"], r["app_id"], r["path"]) if x).lower()
        return all(w in hay for w in q.split())

    def _cmp(self, a, b, _d):
        ra, rb = a.rec, b.rec
        mode = SORTS[self.sort.get_selected()][0]

        def key(r):
            if mode == "size":
                return self.store.size_of(r)["value"]
            if mode == "data":
                return self.store.file_total(r)[0]
            return r["installed_ts"]

        if mode != "name":
            x, y = key(ra), key(rb)
            if x != y:                           # unknown values sort last, whichever way
                if x is None:
                    return Gtk.Ordering.LARGER
                if y is None:
                    return Gtk.Ordering.SMALLER
                return Gtk.Ordering.SMALLER if x > y else Gtk.Ordering.LARGER
        x, y = ra["name"].lower(), rb["name"].lower()
        return Gtk.Ordering.SMALLER if x < y else Gtk.Ordering.LARGER if x > y else Gtk.Ordering.EQUAL

    def _refilter(self):
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        n = self.sel.get_n_items()
        total = self.model.get_n_items()
        if self.store.cat is None:
            return
        self.count.set_text(f"{n} of {total}")
        if n:
            self.stack.set_visible_child_name("list")
        else:
            self.empty.set_text("Nothing matches. Try a different search, or another kind or source.")
            self.stack.set_visible_child_name("empty")

    def selected_id(self):
        it = self.sel.get_selected_item()
        return it.rec["id"] if it else None

    def _selected(self, *_):
        it = self.sel.get_selected_item()
        self.detail.show_app(it.rec if it else None)

    def select(self, rid):
        """Select a record, widening the filters if they hide it."""
        for _ in range(2):
            for i in range(self.sel.get_n_items()):
                if self.sel.get_item(i).rec["id"] == rid:
                    self.sel.set_selected(i)
                    self.view.scroll_to(i, Gtk.ListScrollFlags.NONE, None)
                    return True
            self.search.set_text("")
            self.kind.set_selected(len(KINDS) - 1)
            self.source.set_selected(0)
            self._refilter()
        return False
