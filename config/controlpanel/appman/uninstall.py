"""The uninstall flow: Plan → Leftovers → Confirm → Run → Result.

Each step only shows what sysadmin.apps.removal says. The confirm step re-runs the preview and
execute() does so again, so what ran is what was shown. User data is a separate decision: it is
off by default, every folder starts off, and it goes to the Trash only after the removal worked.
"""
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from sysadmin.apps import removal, storage  # noqa: E402

from .common import (_page_box, _section, _title, banner, card, clear, confirm, icon, in_thread,  # noqa: E402
                     label, path_label, say, status_label, tag)


class UninstallFlow(Gtk.Box):
    def __init__(self, store, rec, on_done):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        self.store, self.rec, self.on_done = store, rec, on_done
        self.plan, self.chosen, self.changed = None, {}, False
        self.want_data = False
        self.snapshot, self.remove_unused = False, False
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.page = _page_box()
        self.page.set_margin_start(60)
        self.page.set_margin_end(60)
        self.scroll.set_child(self.page)
        self.append(self.scroll)
        self.buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=8, margin_bottom=14, margin_end=60)
        self.append(self.buttons)
        self._head("Reading the removal plan…")
        self.page.append(Gtk.Spinner(spinning=True, halign=Gtk.Align.START))
        self._btns(("Cancel", lambda: self.on_done(False), False))
        rec_, cat = rec, store.cat
        in_thread(lambda: self._safe(lambda: removal.plan(rec_, cat)), self._planned)

    @staticmethod
    def _safe(fn):
        try:
            return fn()
        except Exception as e:                   # noqa: BLE001 - shown as a blocked plan
            return e

    def _head(self, sub):
        clear(self.page)
        row = Gtk.Box(spacing=12)
        row.append(icon(self.rec["icon"], 40))
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        t.append(_title(self.rec["name"]))
        t.append(label(sub, "hint"))
        row.append(t)
        self.page.append(row)

    def _btns(self, *specs):
        clear(self.buttons)
        for text, fn, primary in specs:
            b = Gtk.Button(label=text)
            if primary:
                b.add_css_class("primary")
            b.connect("clicked", lambda _b, f=fn: f())
            self.buttons.append(b)
            if primary:
                self.primary = b

    # ---------------------------------------------------------------- step 1
    def _planned(self, p):
        if isinstance(p, Exception):
            self._head("The plan could not be read")
            self.page.append(banner(str(p)))
            self._btns(("Close", lambda: self.on_done(False), False))
            return
        self.plan = p
        self.step_plan()

    def _list_removes(self, box, p):
        c = card()
        for r in p["removes"]:
            row = Gtk.Box(spacing=10)
            row.append(label(r["name"] + (f"  {r['version']}" if r.get("version") else ""), hexpand=True,
                             wrap=True, selectable=True))
            row.append(label(storage.human(r.get("size")) if r.get("size") is not None else "", "metric-value"))
            c.append(row)
        box.append(c)

    def _plan_body(self, p):
        box = self.page
        if p["removes"]:
            box.append(_section("Will be removed"))
            self._list_removes(box, p)
            box.append(label(f"Space recovered: {storage.human(p['recover'])} ({p['recover_kind']})"
                             + (" once the Trash is emptied" if p["via"] == "trash" else ""), "metric-value"))
        if p["keeps"]:
            box.append(_section("Dependencies that stay"))
            c = card()
            shown = p["keeps"][:30]
            for k in shown:
                c.append(label(f"{k['name']}: {k['why']}", "hint", wrap=True))
            if len(p["keeps"]) > len(shown):
                c.append(label(f"…and {len(p['keeps']) - len(shown)} more", "hint"))
            box.append(c)
        if p["unused_after"]:
            box.append(_section("Runtimes this app alone uses"))
            c = card()
            for u in p["unused_after"]:
                c.append(label(f"{u['name']}  {storage.human(u.get('size'))}", "hint", wrap=True))
            c.append(label("Flatpak would consider these unused afterwards. They stay unless you choose "
                           "otherwise in the last step.", "hint", wrap=True))
            box.append(c)
        if p["concerns"]:
            box.append(_section("Worth knowing"))
            c = card()
            for x in p["concerns"]:
                c.append(label(x, wrap=True))
            box.append(c)

    def step_plan(self):
        p = self.plan
        self._head("Step 1 of 3: Removal plan" if p["supported"] else "Removal guidance")
        if not p["supported"]:
            c = card()
            c.append(label(p.get("guidance") or "No verified way to remove this from here.", wrap=True,
                           selectable=True))
            c.append(label("This window offers removal only where a package manager, or a single verified "
                           "file, makes the result certain.", "hint", wrap=True))
            self.page.append(c)
            self._btns(("Close", lambda: self.on_done(False), False))
            return
        if p["blocked"]:
            self.page.append(_section("Cannot be removed"))
            for b in p["blocked"]:
                self.page.append(banner(b))
        self._plan_body(p)
        if p["blocked"]:
            self._btns(("Close", lambda: self.on_done(False), False))
        else:
            self._btns(("Cancel", lambda: self.on_done(False), False), ("Next", self.step_data, True))

    # ---------------------------------------------------------------- step 2
    def step_data(self):
        self._head("Step 2 of 3: Leftover data")
        self.cands = storage.candidates(self.rec) if self.rec["id"] not in self.store.assoc \
            else self.store.assoc[self.rec["id"]]
        box = self.page
        box.append(label("Uninstalling never touches these. Everything here stays unless you choose "
                         "otherwise, and what you choose goes to the Trash, where it can be restored.",
                         wrap=True))
        if not self.cands:
            box.append(card())
            box.get_last_child().append(label(
                "No folders were found for this app. That does not prove there are none.", "hint", wrap=True))
            self._btns(("Back", self.step_plan, False), ("Next", self.step_confirm, True))
            return
        top = card()
        row = Gtk.Box(spacing=12)
        row.append(label("Also move data to the Trash", "setting-label", hexpand=True))
        self.data_switch = Gtk.Switch(active=self.want_data, valign=Gtk.Align.CENTER)
        row.append(self.data_switch)
        top.append(row)
        box.append(top)
        self.cand_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, sensitive=self.want_data)
        box.append(self.cand_box)
        self.data_switch.connect("notify::active", self._data_toggled)
        for c in self.cands:
            ok, why = storage.safe_leftover(c["path"])
            e = storage.du_cached(c["path"])
            b = card()
            head = Gtk.Box(spacing=8)
            head.append(tag("verified path" if c["confidence"] == "verified" else "name match only"))
            head.append(label(c["category"], "hint"))
            head.append(label(storage.human(e["bytes"]) if e and e["bytes"] is not None else "Not measured",
                              "metric-value", hexpand=True, xalign=1))
            sw = Gtk.Switch(active=c["path"] in self.chosen, sensitive=ok, valign=Gtk.Align.CENTER)
            sw.connect("notify::active", self._pick, c)
            head.append(sw)
            b.append(head)
            b.append(path_label(c["path"], None))
            b.append(label(c["reason"], "hint", wrap=True))
            for n in c["notes"]:
                b.append(label(n, "hint", wrap=True))
            if not ok:
                b.append(label(f"Not offered: {why}", "hint", wrap=True))
            self.cand_box.append(b)
        self._btns(("Back", self.step_plan, False), ("Next", self.step_confirm, True))

    def _data_toggled(self, sw, _p):
        self.want_data = sw.get_active()
        self.cand_box.set_sensitive(self.want_data)

    def _pick(self, sw, _p, c):
        if sw.get_active():
            self.chosen[c["path"]] = c
        else:
            self.chosen.pop(c["path"], None)

    def data_paths(self):
        return list(self.chosen) if self.want_data else []

    # ---------------------------------------------------------------- step 3
    def step_confirm(self):
        self._head("Step 3 of 3: Final confirmation")
        self.page.append(label("Checking the plan is still accurate…", "hint"))
        self.page.append(Gtk.Spinner(spinning=True, halign=Gtk.Align.START))
        self._btns(("Back", self.step_data, False))
        rec, cat = self.rec, self.store.cat
        in_thread(lambda: self._safe(lambda: removal.plan(rec, cat)), self._verified)

    def _verified(self, fresh):
        if isinstance(fresh, Exception):
            self._head("The plan could not be checked")
            self.page.append(banner(str(fresh)))
            self._btns(("Close", lambda: self.on_done(False), False))
            return
        if fresh["fingerprint"] != self.plan["fingerprint"]:
            self.plan = fresh
            self._head("The plan changed")
            self.page.append(banner("Packages changed since this plan was made. Nothing has been removed. "
                                    "Review the updated plan."))
            self._btns(("Cancel", lambda: self.on_done(False), False), ("Review", self.step_plan, True))
            return
        p = self.plan
        self._head("Step 3 of 3: Final confirmation")
        box = self.page
        ok = label("✓ Checked just now: the preview still matches.", "status")
        ok.add_css_class("ok")
        box.append(ok)
        self._plan_body(p)
        if p["via"] == "pacman":
            box.append(self._switch_row("Create a Timeshift snapshot first",
                                        "Slower, and needs your password a second time.",
                                        len(p["removes"]) > 1, "snapshot"))
        if p["unused_after"]:
            box.append(self._switch_row(f"Also remove the {len(p['unused_after'])} runtimes listed above",
                                        "Only those still unused after the app is gone.", False, "remove_unused"))
        paths = self.data_paths()
        box.append(_section("Your data"))
        c = card()
        if paths:
            c.append(label(f"{len(paths)} folder(s) will go to the Trash after the removal succeeds:", wrap=True))
            for x in paths:
                c.append(path_label(x))
        else:
            c.append(label("No data will be touched.", wrap=True))
        box.append(c)
        n = len(p["removes"])
        verb = "Move to Trash" if p["via"] == "trash" else f"Remove {n} package{'s' if n != 1 else ''}" \
            if p["via"] == "pacman" else "Remove"
        self._btns(("Back", self.step_data, False), (verb, self._ask, True))

    def _switch_row(self, title, hint, active, attr):
        setattr(self, attr, active)
        c = card()
        row = Gtk.Box(spacing=12)
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        t.append(label(title, "setting-label", wrap=True))
        t.append(label(hint, "hint", wrap=True))
        row.append(t)
        sw = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
        sw.connect("notify::active", lambda s, _p: setattr(self, attr, s.get_active()))
        row.append(sw)
        c.append(row)
        return c

    def _ask(self):
        paths = self.data_paths()
        if not paths:
            self.run()
            return
        confirm(self, "Also move this data to the Trash?",
                f"{len(paths)} folder(s), after {self.rec['name']} has been removed:\n\n" + "\n".join(paths),
                ["Cancel", "Move to Trash"], lambda _i: self.run())

    # ---------------------------------------------------------------- run
    def run(self):
        self._head("Working…")
        clear(self.buttons)
        self.page.append(Gtk.Spinner(spinning=True, halign=Gtk.Align.START))
        self.log = label("", "log", wrap=True, selectable=True)
        self.page.append(self.log)
        self.lines = []
        threading.Thread(target=self._work, daemon=True).start()

    def _line(self, text):
        def add():
            self.lines = (self.lines + [text])[-14:]
            self.log.set_text("\n".join(self.lines))
            return False
        GLib.idle_add(add)

    def _work(self):
        res = self._safe(lambda: removal.execute(self.plan, self.rec, self.store.cat, runner=self.store.runner,
                                                 on_line=self._line, remove_unused=self.remove_unused,
                                                 snapshot=self.snapshot))
        if isinstance(res, Exception):
            res = removal.result("failed", str(res))
        items = []
        paths = self.data_paths()
        if res["status"] == "ok" and paths:
            items = removal.trash_paths(paths, self.store.runner, self._line)
        GLib.idle_add(self._done, res, items)

    def _done(self, res, items):
        st = res["status"]
        self.changed = st in ("ok", "partial")
        self._head("Done" if st == "ok" else "Not completed")
        s = status_label()
        self.page.append(s)
        if st == "ok":
            say(s, "✓ " + res["message"], "ok")
        elif st in ("cancelled", "denied"):
            say(s, res["message"])
        else:
            say(s, "✗ " + res["message"], "err")
        for i in items:
            self.page.append(label(("✓ " if i["ok"] else "✗ ") + i["path"] + (f": {i['error']}" if i["error"] else ""),
                                   "hint", wrap=True))
        if items:
            self.page.append(label("Restore anything from the Trash in Thunar. The space comes back when the "
                                   "Trash is emptied.", "hint", wrap=True))
        if res.get("output"):
            exp = Gtk.Expander(label="Output")
            exp.set_child(label(res["output"][-4000:], "log", wrap=True, selectable=True))
            self.page.append(exp)
        if st == "changed" and res.get("plan"):
            self.plan = res["plan"]
            self._btns(("Close", lambda: self.on_done(False), False), ("Review new plan", self.step_plan, True))
        else:
            self._btns(("Close", lambda: self.on_done(self.changed), True))
        return False
