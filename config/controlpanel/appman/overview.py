"""Overview: what is installed and what it occupies. Each figure stands alone with its own
label. There is deliberately no grand total: install sizes, shared runtimes and name-matched
folders do not add up to anything true."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from sysadmin.apps import aur, catalog, storage  # noqa: E402

from .common import (_page_box, _section, _title, banner, card, clear, confirm, in_thread, label,  # noqa: E402
                     say, status_label, tag)


class OverviewPage(Gtk.ScrolledWindow):
    def __init__(self, store, open_app, open_settings_storage):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.store, self.open_app, self.open_storage = store, open_app, open_settings_storage
        self.box = _page_box()
        self.set_child(self.box)
        self.box.append(_title("Overview"))
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.box.append(self.body)
        self.status = status_label()
        self.box.append(self.status)
        self._clean = None
        store.listeners.append(self.render)
        store.measure_listeners.append(self._measured)

    def _measured(self):
        if not self.store.scan_state:
            self.render()

    def _rows(self, items):
        grid = Gtk.Grid(column_spacing=14, row_spacing=4)
        for i, (name, value, kind) in enumerate(items):
            grid.attach(label(name, "metric-name", hexpand=True), 0, i, 1, 1)
            grid.attach(label(value, "metric-value", xalign=1), 1, i, 1, 1)
            grid.attach(tag(kind), 2, i, 1, 1)
        return grid

    def render(self):
        s, body = self.store, self.body
        clear(body)
        if s.error:
            body.append(banner(f"Could not read the application list: {s.error}"))
            btn = Gtk.Button(label="Try again")
            btn.connect("clicked", lambda _b: s.load(True))
            body.append(btn)
            return
        if s.cat is None:
            sp = Gtk.Spinner(spinning=True, halign=Gtk.Align.START)
            body.append(sp)
            body.append(label("Reading packages, Flatpak and desktop entries…", "hint"))
            return
        cat = s.cat
        for e in cat.errors:
            body.append(banner(e))
        st = cat.stats()

        body.append(_section("Applications"))
        row = Gtk.Box(spacing=10, homogeneous=True)
        for k in ("graphical", "tool", "system"):
            c = card()
            c.append(label(str(st["by_kind"].get(k, 0)), "stat-value"))
            c.append(label(catalog.KIND_LABELS[k], "hint", wrap=True))
            row.append(c)
        body.append(row)
        src = sorted(st["apps_by_source"].items(), key=lambda kv: -kv[1])
        c = card()
        c.append(label("  ·  ".join(f"{catalog.SOURCE_LABELS.get(a, a)} {n}" for a, n in src), wrap=True))
        c.append(label("Applications and tools by source; libraries and system components are not "
                       "counted here.", "hint", wrap=True))
        body.append(c)

        t = storage.totals(cat, s.assoc)
        body.append(_section("Installed storage"))
        c = card()
        h = storage.human
        items = [(f"Packages, all {t['packages_n']} (pacman)", h(t["packages"]), "exact"),
                 (f"Flatpak applications ({t['flatpak_apps_n']})", h(t["flatpak_apps"]), "exact"),
                 (f"Flatpak shared runtimes ({t['flatpak_rt_n']})", h(t["flatpak_rt"]), "exact, shared")]
        if t["appimages_n"]:
            items.append((f"AppImages ({t['appimages_n']})", h(t["appimages"]), "exact"))
        items.append((f"Other installs ({t['other_n']})",
                      h(t["other"]) + (f" + {t['other_unmeasured']} unmeasured" if t["other_unmeasured"] else ""),
                      "measured"))
        c.append(self._rows(items))
        body.append(c)

        body.append(_section("Your files for these apps"))
        c = card()
        uf = t["user_files"]
        items = []
        for cat_name, title in (("data", "User data"), ("config", "Configuration"), ("cache", "Cache")):
            if f"{cat_name}/verified" in uf:
                items.append((f"{title}, Flatpak apps", h(uf[f"{cat_name}/verified"]), "measured"))
            if f"{cat_name}/matched" in uf:
                items.append((f"{title}, found by name", h(uf[f"{cat_name}/matched"]), "name-matched"))
        c.append(self._rows(items))
        notes = []
        if s.scan_state:
            notes.append(s.scan_state)
        elif t["user_files_pending"]:
            notes.append(f"{t['user_files_pending']} folders not measured yet.")
        notes.append(f"{t['no_data_found']} applications have no folder found by name: their data is "
                     "unknown, not zero. Figures are shown separately because they do not add up to one "
                     "true total.")
        c.append(label(" ".join(notes), "hint", wrap=True))
        body.append(c)

        body.append(_section("Largest applications"))
        c = card()
        apps = [r for r in cat.records if r["kind"] != "system" and s.size_of(r)["value"]]
        for r in sorted(apps, key=lambda r: -s.size_of(r)["value"])[:6]:
            c.append(self._link(r, storage.show(s.size_of(r)), storage.KIND_LABELS[s.size_of(r)["kind"]]))
        c.append(label("Each app's own install size. Dependencies and runtimes are shared and not included.",
                       "hint", wrap=True))
        body.append(c)

        data = [(r, s.file_total(r)) for r in cat.records if s.file_total(r)[0]]
        if data:
            body.append(_section("Most files outside the install"))
            c = card()
            for r, (v, kind) in sorted(data, key=lambda x: -x[1][0])[:6]:
                c.append(self._link(r, storage.human(v), storage.KIND_LABELS[kind]))
            body.append(c)

        body.append(_section("Cleanup information"))
        self.clean_box = card()
        self.clean_box.append(label("Checking…", "hint"))
        body.append(self.clean_box)
        in_thread(storage.cleanup_info, self._show_clean)

        foreign = [r for r in cat.records if r["source"] == "foreign"]
        if foreign or any(r["source"] == "aur" for r in cat.records):
            body.append(_section("Foreign packages"))
            c = card()
            c.append(label(f"{len(foreign)} foreign packages are not in the official repositories. Offline, "
                           "that is all that is known: they may be AUR builds or local ones.", "hint", wrap=True))
            b = Gtk.Button(label="Check them against the AUR…", halign=Gtk.Align.START)
            b.connect("clicked", self._aur)
            c.append(b)
            body.append(c)

    def _link(self, rec, value, kind):
        b = Gtk.Button()
        b.add_css_class("flat")
        row = Gtk.Box(spacing=12)
        row.append(label(rec["name"], hexpand=True))
        row.append(label(value, "metric-value"))
        row.append(tag(kind))
        b.set_child(row)
        b.connect("clicked", lambda _b: self.open_app(rec["id"]))
        return b

    def _show_clean(self, info):
        clear(self.clean_box)
        h = storage.human
        n = len(info["orphans"])
        self.clean_box.append(label(
            f"{n} packages nothing requires ({h(info['orphans_size'])}): " + ", ".join(info["orphans"]) if n
            else "No orphaned packages.", wrap=True))
        self.clean_box.append(label(
            f"{len(info['flatpak_unused'])} unused Flatpak runtimes." if info["flatpak_unused"]
            else "No unused Flatpak runtimes.", wrap=True))
        pc = h(info["pacman_cache"]) + ("" if info["pacman_cache_complete"] else " or more")
        self.clean_box.append(label(f"pacman's package cache: {pc}, shared by all packages.", wrap=True))
        if self.open_storage:
            b = Gtk.Button(label="Clear caches and old packages…", halign=Gtk.Align.START)
            b.add_css_class("primary")
            b.connect("clicked", lambda _b: self.open_storage())
            self.clean_box.append(b)
        self.clean_box.append(label("Orphans are candidates to review, not a to-do list. Search one in "
                                    "Installed to see its plan.", "hint", wrap=True))
        return False

    def _aur(self, btn):
        names = [r["pkg"] for r in self.store.cat.records if r["source"] in ("foreign", "aur")]
        def go(_i):
            btn.set_sensitive(False)
            say(self.status, "asking the AUR…")

            def done(res):
                results, err = res
                if err:
                    say(self.status, f"AUR lookup failed: {err}. Records stay Foreign.", "err")
                else:
                    aur.apply(self.store.cat, results)
                    found = sum(v["found"] for v in results.values())
                    say(self.status, f"✓ {found} of {len(results)} found in the AUR", "ok")
                    self.store.notify()
                btn.set_sensitive(True)
            in_thread(lambda: aur.lookup(names), done)
        confirm(self, "Check foreign packages against the AUR?",
                f"This sends these {len(names)} package names to aur.archlinux.org:\n\n" + ", ".join(names),
                ["Cancel", "Check"], go)
