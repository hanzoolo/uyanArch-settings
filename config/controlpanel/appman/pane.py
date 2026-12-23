"""Settings > Apps & Storage: what is installed, what it occupies, what is running, how to remove
it, and what can be cleared. Four tabs over one Store.

This used to be its own window (apps.py, retired 2026-11-18). It now lives inside Settings, so the
Store is loaded the first time the page is shown, not when Settings opens, and the running-apps
poll only ticks while the page is on screen.
"""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from .cleanup import StorageTab  # noqa: E402
from .common import Store, label, procs  # noqa: E402
from .installed import InstalledPage  # noqa: E402
from .overview import OverviewPage  # noqa: E402
from .running import RunningPage  # noqa: E402
from .uninstall import UninstallFlow  # noqa: E402

VIEWS = ("overview", "installed", "running", "storage")


class AppsPane(Gtk.Box):
    def __init__(self, store=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)
        self.store = store or Store()
        self.root_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True, vexpand=True)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True, vexpand=True)
        self.overview = OverviewPage(self.store, self.open_app, lambda: self.set_view("storage"))
        self.installed = InstalledPage(self.store, self.uninstall)
        self.running = RunningPage(self.store, self.open_app, self.toast)
        self.storage = StorageTab(self.open_app)
        self.stack.add_titled(self.overview, "overview", "Overview")
        self.stack.add_titled(self.installed, "installed", "Installed")
        self.stack.add_titled(self.running, "running", "Running")
        self.stack.add_titled(self.storage, "storage", "Storage & cleanup")

        bar = Gtk.Box(spacing=12, margin_top=12, margin_start=24, margin_end=24)
        bar.add_css_class("run-bar")
        bar.append(Gtk.StackSwitcher(stack=self.stack))
        self.scan = label("", "hint", hexpand=True, xalign=1)
        bar.append(self.scan)
        self.refresh_btn = Gtk.Button(label="Refresh",
                                      tooltip_text="Forget cached packages and sizes, and read everything again")
        self.refresh_btn.connect("clicked", lambda _b: self.refresh())
        bar.append(self.refresh_btn)

        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        main.append(bar)
        main.append(self.stack)
        self.root_stack.add_named(main, "main")
        self.append(self.root_stack)

        self.sampler = procs.Sampler()
        self.store.measure_listeners.append(lambda: self.scan.set_text(self.store.scan_state))
        self.store.listeners.append(self._loaded)
        self._poll_id, self._pending_open = 0, None
        self.connect("map", lambda *_: self._mapped())
        self.connect("unmap", lambda *_: self._unmapped())

    # -- lifecycle: nothing is read until the page is first shown ------------------
    def _mapped(self):
        if self.store.cat is None and not self.store.loading and self.store.error is None:
            self.store.load()
        if not self._poll_id:
            self._poll_id = GLib.timeout_add_seconds(8, self._poll)

    def _unmapped(self):
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0

    def refresh(self):
        self.store.load(refresh=True)
        if self.stack.get_visible_child() is self.storage:
            self.storage.measure(fresh=True)

    def _loaded(self):
        self.refresh_btn.set_sensitive(not self.store.loading)
        self.scan.set_text("Reading…" if self.store.loading else self.store.scan_state)
        if not self.store.loading and self.store.cat is not None:
            self._poll()
            if self._pending_open:
                rid, self._pending_open = self._pending_open, None
                self.installed.select(rid)

    def _poll(self):
        if self.get_mapped() and self.store.cat is not None and self.stack.get_visible_child() is not self.running:
            self.store.poll_running(self.sampler)
        return True

    # -- navigation ----------------------------------------------------------------
    def set_view(self, name):
        """Switch tab. During an uninstall the flow stays on screen; the tab shows after it."""
        if name in VIEWS:
            self.stack.set_visible_child_name(name)

    def busy(self):
        """True while the uninstall flow has the page: Esc must not close Settings then."""
        return self.root_stack.get_visible_child_name() == "uninstall"

    def open_app(self, rid):
        self.stack.set_visible_child_name("installed")
        if self.store.cat is None:
            self._pending_open = rid          # selected once the catalog has loaded
        else:
            self.installed.select(rid)

    def toast(self, text):
        self.scan.set_text(text)

    def uninstall(self, rec):
        old = self.root_stack.get_child_by_name("uninstall")
        if old:
            self.root_stack.remove(old)
        flow = UninstallFlow(self.store, rec, self._flow_done)
        self.root_stack.add_named(flow, "uninstall")
        self.root_stack.set_visible_child_name("uninstall")

    def _flow_done(self, changed):
        self.root_stack.set_visible_child_name("main")
        if changed:
            self.store.load(refresh=True)
