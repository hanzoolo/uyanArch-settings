"""The detail pane: one application's facts, storage and actions."""
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from sysadmin import packages  # noqa: E402
from sysadmin.apps import storage  # noqa: E402

from .common import (_section, card, clear, icon, in_thread, kv_wrap as kv, label,  # noqa: E402
                     launch_argv, measure_row, path_label, run_detached, say, status_label, tag)


def when(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else "Unknown"


class DetailPane(Gtk.ScrolledWindow):
    def __init__(self, store, on_uninstall):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.store, self.on_uninstall = store, on_uninstall
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=16, margin_bottom=16,
                           margin_start=16, margin_end=16)
        self.set_child(self.box)
        self.rec, self._token = None, 0
        self.show_app(None)

    def _expander(self, title, items):
        e = Gtk.Expander(label=f"{title} ({len(items)})")
        e.set_child(path_label(", ".join(items)))
        return e

    def show_app(self, rec):
        self.rec = rec
        self._token += 1
        b = self.box
        clear(b)
        if rec is None:
            b.append(label("Select an application to see its details.", "hint", wrap=True, margin_top=30,
                           xalign=0.5))
            return
        head = Gtk.Box(spacing=12)
        head.append(icon(rec["icon"], 48))
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        t.append(label(rec["name"], "detail-name", wrap=True))
        t.append(label(rec["desc"] or "", "hint", wrap=True))
        head.append(t)
        b.append(head)

        badges = Gtk.Box(spacing=12)
        badges.append(tag(rec["source_label"]))
        if rec["category"]:
            badges.append(tag(rec["category"]))
        if rec["running"]:
            ok = label("● running", "status")
            ok.add_css_class("ok")
            badges.append(ok)
        b.append(badges)

        actions = Gtk.Box(spacing=8)
        argv = launch_argv(rec)
        self.status = status_label()
        if argv:
            btn = Gtk.Button(label="Open")
            btn.connect("clicked", lambda _b, a=argv: self._open(a))
            actions.append(btn)
        rm = Gtk.Button(label="Uninstall…" if rec["removable_via"] else "How to remove…")
        rm.connect("clicked", lambda _b: self.on_uninstall(rec))
        actions.append(rm)
        b.append(actions)
        b.append(self.status)

        for n in rec["notes"]:
            b.append(label(n, "hint", wrap=True))

        b.append(_section("Information"))
        c = card()
        kv(c, "Version", rec["version"] or "Unknown")
        kv(c, "Source", rec["source_label"])
        kv(c, "Managed by", rec["managed_by"] or "Unknown")
        kv(c, "Installed", when(rec["installed_ts"]))
        if rec["install_reason"]:
            kv(c, "Reason", rec["install_reason"])
        kv(c, "Class", rec["kind_reason"] or rec["kind"])
        for key, title in (("pkg", "Package"), ("app_id", "App ID"), ("ref", "Ref"), ("runtime", "Runtime"),
                           ("license", "License"), ("url", "Website"), ("path", "Location")):
            if rec.get(key):
                kv(c, title, rec[key])
        b.append(c)

        if rec["guidance"]:
            b.append(_section("Management"))
            c = card()
            c.append(label(rec["guidance"], wrap=True, selectable=True))
            b.append(c)

        b.append(_section("Storage"))
        self.storage = card()
        self.storage.append(label("Measuring…", "hint"))
        b.append(self.storage)
        self.assoc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        b.append(self.assoc_box)

        if rec["pkg"]:
            b.append(_section("Package relationships"))
            c = card()
            names = lambda ds: sorted({packages.dep_name(d) for d in ds})  # noqa: E731
            if rec["depends"]:
                c.append(self._expander("Depends on", names(rec["depends"])))
            if rec["required_by"]:
                c.append(self._expander("Required by", rec["required_by"]))
            else:
                c.append(label("Nothing requires this package.", "hint"))
            if rec["optional_for"]:
                c.append(self._expander("Optional for", rec["optional_for"]))
            if rec["optdeps"]:
                c.append(self._expander("Optional dependencies", rec["optdeps"]))
            b.append(c)

        vis = [x for x in rec["launchers"]]
        if len(vis) > 1:
            b.append(_section("Launchers"))
            c = card()
            for x in vis:
                c.append(label(x["name"] + ("" if x["visible"] else " (hidden)")
                               + (" (added by a portal)" if x["portal"] else ""), wrap=True))
            b.append(c)

        token, cands = self._token, self.store.assoc.get(rec["id"])
        cat = self.store.cat
        in_thread(lambda: storage.breakdown(rec, cat, measure=True, cands=cands),
                  lambda res: self._storage(token, res))

    def _open(self, argv):
        run_detached(argv)
        say(self.status, "starting…")

    def _storage(self, token, b):
        if token != self._token:
            return
        c = self.storage
        clear(c)
        measure_row(c, "Installation", b["install"])
        if b["shared"]:
            s = b["shared"]
            line = f"{s['label']}: {len(s['items'])}, shared, not part of this app's size"
            if s["also_used_by"]:
                line += ". Also used by " + ", ".join(s["also_used_by"])
            c.append(label(line + ".", "hint", wrap=True))
            if s["size"]["value"]:
                measure_row(c, s["label"], s["size"])
        measure_row(c, "Configuration", b["config"])
        measure_row(c, "User data", b["data"])
        measure_row(c, "Cache", b["cache"])

        box = self.assoc_box
        clear(box)
        if b["candidates"]:
            box.append(_section("Associated folders"))
            c2 = card()
            for x in b["candidates"]:
                top = Gtk.Box(spacing=8)
                top.append(tag("verified" if x["confidence"] == "verified" else "name match"))
                top.append(label(x["category"], "hint"))
                top.append(label(storage.human(x.get("size")) if x.get("size") is not None else "Not measured",
                                 "metric-value", hexpand=True, xalign=1))
                c2.append(top)
                c2.append(path_label(x["path"]))
                for n in x["notes"]:
                    c2.append(label(n, "hint", wrap=True))
            box.append(c2)
