"""Running: one row per application. Refreshes every 2 s, only while it is on screen."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango  # noqa: E402

from pages_more import MappedPoll  # noqa: E402
from sysadmin import procs  # noqa: E402
from sysadmin.apps import storage, terminate  # noqa: E402

from .common import (_page_box, _section, _title, confirm, in_thread, label, say, set_icon,  # noqa: E402
                     status_label, tag)

SECTIONS = (("window", "Open windows"), ("background", "Background"),
            ("unattributed", "Unknown / unattributed"), ("session", "Session (protected)"),
            ("system", "System (protected)"))
SORTS = ("Memory", "CPU", "Name")


class Row(Gtk.Box):
    def __init__(self, page):
        super().__init__(spacing=10)
        self.add_css_class("run-row")
        self.page, self.g = page, None
        self.img = Gtk.Image(pixel_size=28)
        self.append(self.img)
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.name = label("", "app-title", ellipsize=Pango.EllipsizeMode.END)
        self.sub = label("", "hint", ellipsize=Pango.EllipsizeMode.END)
        t.append(self.name)
        t.append(self.sub)
        self.append(t)
        self.cpu = label("", "metric-value", width_chars=8, xalign=1)
        self.mem = label("", "metric-value", width_chars=10, xalign=1)
        self.mem_kind = tag("")
        self.mem_kind.set_width_chars(6)
        for w in (self.cpu, self.mem, self.mem_kind):
            self.append(w)
        self.info = Gtk.Button(label="Details")
        self.info.connect("clicked", lambda _b: page.open_app(self.g["id"]))
        self.close_btn = Gtk.Button(label="Close")
        self.close_btn.connect("clicked", lambda _b: page.close_app(self.g))
        self.append(self.info)
        self.append(self.close_btn)

    def update(self, g):
        self.g = g
        self.name.set_text(g["name"])
        set_icon(self.img, g["icon"])
        bits = [f"{g['count']} process" + ("es" if g["count"] != 1 else "")]
        if g["windows"]:
            bits.append(f"{len(g['windows'])} window" + ("s" if len(g["windows"]) != 1 else ""))
        if g["protected"]:
            bits.append(g["protected"])
        elif g["state"] == "unattributed":
            bits.append(g["exe"] or g["why"] or "owner unknown")
        self.sub.set_text(" · ".join(bits))
        self.sub.set_tooltip_text(g["why"] or g["protected"] or None)
        self.cpu.set_text("…" if g["cpu"] is None else f"{g['cpu']:.1f}%")
        m = g["memory"]
        self.mem.set_text(storage.human(m["value"]))
        self.mem_kind.set_text({"pss": "PSS", "partial": "PSS*", "rss": "RSS"}[m["kind"]])
        self.mem_kind.set_tooltip_text(m["note"])
        self.info.set_opacity(1 if g["id"] else 0)   # keeps the columns aligned
        self.info.set_sensitive(bool(g["id"]))
        self.close_btn.set_sensitive(not g["protected"] and g["own"])
        self.close_btn.set_tooltip_text(
            f"Cannot be closed from here: {g['protected']}" if g["protected"]
            else "Ask it to close. Force quit is offered only if it does not.")


class RunningPage(MappedPoll, Gtk.ScrolledWindow):
    every = 2000

    def __init__(self, store, open_app, toast):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.store, self.open_app, self.toast = store, open_app, toast
        self.sampler = procs.Sampler()
        self.rows, self.boxes, self.heads = {}, {}, {}
        self._busy = False
        self.acting = set()
        box = _page_box()
        self.set_child(box)
        box.append(_title("Running"))
        bar = Gtk.Box(spacing=8)
        bar.add_css_class("run-bar")
        self.sort = Gtk.DropDown.new_from_strings(["Sort: " + s for s in SORTS])
        self.sort.connect("notify::selected", lambda *_: self.refresh())
        bar.append(self.sort)
        self.note = label("", "hint", hexpand=True, wrap=True)
        bar.append(self.note)
        box.append(bar)
        self.status = status_label()
        box.append(self.status)
        for key, title in SECTIONS:
            head = _section(title)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            if key in ("session", "system"):
                exp = Gtk.Expander(label=title)
                exp.set_child(body)
                box.append(exp)
                self.heads[key] = exp
            else:
                box.append(head)
                box.append(body)
                self.heads[key] = head
            self.boxes[key] = body
        self.loading = label("Reading processes…", "hint")
        box.append(self.loading)
        self._poll_init()

    def refresh(self):
        if self._busy or self.store.cat is None:
            return
        self._busy = True
        cat = self.store.cat

        def work():
            try:
                return self.sampler.sample(cat)
            except Exception as e:               # noqa: BLE001 - shown, and the next tick retries
                return e
        in_thread(work, self._show)

    def _show(self, rows):
        self._busy = False
        self.loading.set_visible(False)
        if isinstance(rows, Exception):
            say(self.status, f"Could not read processes: {rows}", "err")
            return
        mode = SORTS[self.sort.get_selected()]
        if mode == "CPU":
            rows.sort(key=lambda g: -(g["cpu"] or 0))
        elif mode == "Name":
            rows.sort(key=lambda g: g["name"].lower())
        seen = set()
        last = {}
        counts = {}
        for g in rows:
            k = g["key"]
            seen.add(k)
            sec = g["state"]
            counts[sec] = counts.get(sec, 0) + 1
            row = self.rows.get(k)
            if row is not None and row.get_parent() is not self.boxes[sec]:
                row.get_parent().remove(row)
                self.boxes[sec].append(row)
            if row is None:
                row = Row(self)
                self.rows[k] = row
                self.boxes[sec].append(row)
            row.update(g)
            self.boxes[sec].reorder_child_after(row, last.get(sec))
            last[sec] = row
        for k in list(self.rows):
            if k not in seen:
                r = self.rows.pop(k)
                r.get_parent().remove(r)
        for key, title in SECTIONS:
            n = counts.get(key, 0)
            head = self.heads[key]
            if isinstance(head, Gtk.Expander):
                head.set_label(f"{title}: {n}")
            head.set_visible(n > 0)
        self.note.set_text("CPU: percent of one core. Memory: PSS, so shared pages are not counted twice; "
                           "RSS where PSS cannot be read.")
        self.store_ids(rows)

    def store_ids(self, rows):
        ids = {r["id"] for r in rows if r["id"] and r["state"] in ("window", "background")}
        for rec in self.store.cat.records:
            rec["running"] = rec["id"] in ids

    # ---------------------------------------------------------------- closing
    def close_app(self, g):
        n, w = g["count"], len(g["windows"])
        extra = "\n\nPrograms running inside these terminals will end too." if g["terminal"] else ""
        how = f"{w} window(s) will be asked to close, then {n} process(es) stopped normally." if w else \
            f"{n} process(es) will be asked to stop."
        confirm(self, f"Close {g['name']}?", f"{how} The app can save its work.{extra}",
                ["Cancel", "Close"], lambda _i: self._graceful(g))

    def _graceful(self, g):
        say(self.status, f"closing {g['name']}…")

        def work():
            return terminate.graceful(g)
        in_thread(work, lambda r: self._after_close(g, r))

    def _after_close(self, g, res):
        self.refresh()
        refused = [why for _, why in res["refused"]]
        if refused and not res["alive"]:
            say(self.status, f"✗ {g['name']} was not closed: {refused[0]}", "err")
            return
        if not res["alive"]:
            say(self.status, f"✓ {g['name']} closed", "ok")
            return
        n = len(res["alive"])
        say(self.status, f"{g['name']}: {n} process(es) still running", "err")
        confirm(self, f"{g['name']} did not close",
                f"{n} process(es) ignored the request. Force quit stops them immediately: anything unsaved "
                "is lost, and the app gets no chance to clean up.",
                ["Keep running", "Force quit"], lambda _i: self._force(g, res["alive"]))

    def _force(self, g, targets):
        say(self.status, f"force quitting {g['name']}…")

        def done(res):
            self.refresh()
            if res["alive"] or res["refused"]:
                why = res["refused"][0][1] if res["refused"] else "still running"
                say(self.status, f"✗ {g['name']}: {why}", "err")
            else:
                say(self.status, f"✓ {g['name']} stopped", "ok")
        in_thread(lambda: terminate.force(targets), done)
