"""Storage & cleanup tab: disks, the largest folders in ~, and what can be cleared.

The facts and every deletion live in sysadmin/cleanup.py (no GTK, unit-tested). This file only
shows them. Each Clear asks first in an inline strip in its own row: what it frees, what happens
next time, that it is permanent. The recommended button is `button.primary`.
"""
import os

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from pages_more import mounts, short_meter, size  # noqa: E402
from sysadmin import cleanup as C  # noqa: E402
from sysadmin.apps import storage  # noqa: E402

from .common import _page_box, _section, _title, card, clear, in_thread, label, say, status_label  # noqa: E402

HOME = os.path.expanduser("~")
BUSY_PREFIX = "Close "


class ItemRow(Gtk.Box):
    """One thing that can be cleared."""

    def __init__(self, tab, item):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("setting")
        self.tab, self.item, self.m, self.working = tab, item, None, False
        top = Gtk.Box(spacing=12)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(label(item["title"], "setting-label", wrap=True))
        text.append(label(item["what"], "hint", wrap=True))
        top.append(text)
        self.size = label("…", "metric-value", valign=Gtk.Align.CENTER)
        self.size.add_css_class("num")
        top.append(self.size)
        self.btn = Gtk.Button(label="Clear…", valign=Gtk.Align.CENTER)
        self.btn.connect("clicked", lambda _b: self._ask(True))
        top.append(self.btn)
        self.append(top)

        # the inline confirmation (hidden until Clear… is pressed)
        self.sure = Gtk.Box(spacing=10)
        self.q = label("", "hint", wrap=True, hexpand=True)
        no = Gtk.Button(label="Cancel")
        no.connect("clicked", lambda _b: self._ask(False))
        self.yes = Gtk.Button(label="Clear")
        self.yes.add_css_class("primary")
        self.yes.connect("clicked", lambda _b: self._go())
        for w in (self.q, no, self.yes):
            self.sure.append(w)
        self.sure.set_visible(False)
        self.append(self.sure)
        self.status = status_label()
        self.append(self.status)

    def show(self, m):
        self.m = m
        self.set_visible(m["available"])
        n = m["bytes"]
        self.size.set_text("unknown" if n is None else storage.human(n))
        if self.working:
            return
        if m["busy"]:
            self.btn.set_sensitive(False)
            self.btn.set_tooltip_text(f"Close {m['busy']} first")
            hint = f" {self.item['busy_hint']}" if self.item.get("busy_hint") else ""
            say(self.status, f"{BUSY_PREFIX}{m['busy']} first: it is using these files.{hint}")
            self._ask(False)
            return
        # leaving the busy state clears only the busy message; a "✓ freed …" result stays
        if self.status.get_text().startswith(BUSY_PREFIX):
            say(self.status, "")
        if n == 0:
            self.btn.set_sensitive(False)
            self.btn.set_tooltip_text("Nothing to clear")
        elif self.item["tier"] == "password" and self.tab.root_busy:
            self.btn.set_sensitive(False)
            self.btn.set_tooltip_text("Another system cleanup is running; one password job at a time")
        else:
            self.btn.set_sensitive(True)
            self.btn.set_tooltip_text(", ".join(m["targets"][:4]))

    def _ask(self, asking):
        if asking and self.m:
            n = self.m["bytes"]
            amount = "an unknown amount" if n is None else storage.human(n)
            pw = " You will be asked for your password." if self.item["tier"] == "password" else ""
            perm = "" if self.item["id"] in ("pacman_k2", "pacman_k1", "pacman_un", "journal") \
                else " This deletes the files permanently; they do not go to the Trash."
            if self.item["id"] == "trash":
                perm = ""
            self.q.set_text(f"Free {amount}? {self.item['after']}{perm}{pw}")
            self.yes.set_label("Empty Trash" if self.item["id"] == "trash" else "Clear")
        self.sure.set_visible(asking)
        self.btn.set_visible(not asking)

    def _go(self):
        self._ask(False)
        pw = self.item["tier"] == "password"
        if pw and self.tab.root_busy:              # two pkexec jobs on one cache: never
            say(self.status, "Another system cleanup is running; try again when it has finished.")
            return
        self.working = True
        self.btn.set_sensitive(False)
        if pw:
            self.tab.set_root_busy(True)
        say(self.status, "waiting for your password…" if pw else "clearing…")
        iid, runner = self.item["id"], self.tab.runner

        def work():
            try:
                return C.clear(iid, runner)
            except Exception as e:               # noqa: BLE001 - shown in the row, never a stuck row
                return {"ok": False, "freed": None, "errors": [f"unexpected error: {e}"], "cancelled": False}
        in_thread(work, self._done)

    def _done(self, res):
        self.working = False
        if self.item["tier"] == "password":
            self.tab.set_root_busy(False)
        if res["cancelled"]:
            say(self.status, "authentication cancelled; nothing was removed")
        elif res["ok"]:
            f = res["freed"]
            say(self.status, "✓ " + ("done" if f is None else f"freed {storage.human(f)}"), "ok")
        else:
            freed = f" (freed {storage.human(res['freed'])})" if res["freed"] else ""
            say(self.status, f"✗ {'; '.join(res['errors'][:3])}{freed}", "err")
        self.tab.remeasure()


class StorageTab(Gtk.ScrolledWindow):
    """Settings > Apps & Storage > Storage & cleanup."""

    def __init__(self, open_app):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.add_css_class("cleanup")
        self.open_app, self.runner = open_app, None          # tests replace the Runner here
        box = _page_box()
        box.append(_title("Storage & cleanup"))

        box.append(_section("Disks"))
        self.disks = card()
        box.append(self.disks)

        box.append(_section("Largest folders in your home"))
        c = card()
        top = Gtk.Box(spacing=10)
        top.append(label("Adds up each top-level folder (stays on the home filesystem).",
                         "hint", hexpand=True, wrap=True))
        self.scan_btn = Gtk.Button(label="Scan")
        self.scan_btn.connect("clicked", lambda _b: self.scan())
        top.append(self.scan_btn)
        c.append(top)
        self.found = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c.append(self.found)
        box.append(c)

        self.rows, self.tier_heads = {}, {}
        for tier, title in C.TIERS:
            self.tier_heads[tier] = _section(title)
            box.append(self.tier_heads[tier])
            for it in (i for i in C.ITEMS if i["tier"] == tier):
                r = ItemRow(self, it)
                self.rows[it["id"]] = r
                box.append(r)
        self.note = label("", "hint", wrap=True)
        box.append(self.note)

        box.append(_section("Packages nothing needs (orphans)"))
        self.orphans = card()
        self.orphans.append(label("Checking…", "hint"))
        box.append(self.orphans)

        box.append(_section("Left alone on purpose"))
        c = card()
        for path, why in C.NOT_OFFERED:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            row.append(label(path, "setting-label", wrap=True))
            row.append(label(why, "hint", wrap=True))
            c.append(row)
        box.append(c)
        self.set_child(box)

        self._measuring, self._again, self._seen, self._tick = False, False, False, 0
        self.root_busy = False                # a password (pkexec) item is running
        self.connect("map", lambda *_: self._mapped())
        self.connect("unmap", lambda *_: self._unmapped())

    # -- visibility ------------------------------------------------------------
    def _mapped(self):
        self.refresh_disks()
        self.measure(fresh=False)
        if not self._seen:
            self._seen = True
            in_thread(storage.cleanup_info, self._show_orphans)
        if not self._tick:                    # "close Floorp first" follows the apps you open/close
            self._tick = GLib.timeout_add_seconds(5, self._busy_tick)

    def _unmapped(self):
        if self._tick:
            GLib.source_remove(self._tick)
            self._tick = 0

    # -- disks -------------------------------------------------------------------
    def refresh_disks(self):
        clear(self.disks)
        for mp, total, used, free in mounts():
            m = short_meter(mp)
            m.val.set_width_chars(34)
            m.show(used / total, f"{size(used)} / {size(total)} · {size(free)} free", 0.8, 0.92)
            self.disks.append(m)

    def scan(self):
        self.scan_btn.set_sensitive(False)
        self.scan_btn.set_label("Scanning…")
        clear(self.found)
        from pages_more import run
        in_thread(lambda: run(["du", "-x", "-B1", "--max-depth=1", HOME], 240), self._scanned)

    def _scanned(self, res):
        self.scan_btn.set_sensitive(True)
        self.scan_btn.set_label("Scan again")
        _rc, out, _ = res           # du exits 1 on unreadable dirs but still prints the rest
        rows, total = [], 0
        for line in out.splitlines():
            n, _, path = line.partition("\t")
            if not n.isdigit():
                continue
            if path == HOME:
                total = int(n)
            else:
                rows.append((int(n), os.path.basename(path)))
        if not rows:
            self.found.append(label("The scan returned nothing.", "hint"))
            return
        rows.sort(reverse=True)
        self.found.append(label(f"Home holds {size(total)} in all.", "hint"))
        for n, name in rows[:8]:
            m = short_meter(name)
            m.val.set_width_chars(12)
            m.show(n / rows[0][0], size(n), 2, 2)
            self.found.append(m)

    # -- cleanup items -----------------------------------------------------------
    def measure(self, fresh=False):
        if self._measuring:
            self._again = True                # one more pass when this one ends, never dropped
            return
        self._measuring = True
        say(self.note, "measuring…")

        def work():
            try:
                return C.measure_all(fresh)
            except Exception as e:            # noqa: BLE001 - a failed measure must not lock the tab
                return e
        in_thread(work, self._measured)

    def _measured(self, rows):
        self._measuring = False
        if isinstance(rows, Exception):
            say(self.note, f"✗ measuring failed: {rows}. Refresh tries again.", "err")
        else:
            for m in rows:
                self.rows[m["id"]].show(m)
            for tier, head in self.tier_heads.items():      # a tier with nothing present: no heading
                head.set_visible(any(r.get_visible() for r in self.rows.values() if r.item["tier"] == tier))
            say(self.note, "Sizes are measured with du (remembered for an hour) or by the tool's own dry "
                           "run. The two package-cache lines overlap, as do the two Gradle lines, so they "
                           "do not add up.")
        if self._again:
            self._again = False
            self.measure()

    def remeasure(self):
        """After a Clear: every row, since some overlap (keep-2 / keep-1, the two Gradle lines).
        The cleared item's own sizes were re-measured fresh by clear() itself."""
        self.refresh_disks()
        self.measure()

    def set_root_busy(self, on):
        self.root_busy = on
        for r in self.rows.values():
            if r.item["tier"] == "password" and r.m and not r.working:
                r.show(r.m)

    def _busy_tick(self):
        def work():
            running = C._running()
            return {iid: C.busy(C.BY_ID[iid], running) for iid in self.rows}

        def done(b):
            for iid, who in b.items():
                r = self.rows[iid]
                if r.m and r.m["busy"] != who:
                    r.show(dict(r.m, busy=who))
        in_thread(work, done)
        return True

    # -- orphans -------------------------------------------------------------------
    def _show_orphans(self, info):
        clear(self.orphans)
        names = info["orphans"]
        if not names:
            self.orphans.append(label("No orphaned packages.", "hint"))
        else:
            self.orphans.append(label(
                f"{len(names)} packages were installed as dependencies and nothing needs them now "
                f"({storage.human(info['orphans_size'])} in all). Review each one: open it to see its "
                "removal plan.", "hint", wrap=True))
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=6,
                               column_spacing=6, row_spacing=6)
            for n in names:
                b = Gtk.Button(label=n)
                b.connect("clicked", lambda _b, n=n: self.open_app(f"pacman:{n}"))
                flow.append(b)
            self.orphans.append(flow)
        if info["flatpak_unused"]:
            self.orphans.append(label(f"{len(info['flatpak_unused'])} unused Flatpak runtimes: "
                                      "`flatpak uninstall --unused` removes them.", "hint", wrap=True))
        return False

