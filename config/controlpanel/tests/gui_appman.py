#!/usr/bin/env python3
"""End-to-end drive of Apps & Storage (the Applications tabs plus Storage & cleanup), under Xvfb,
with a fixture pacman database, a sandboxed home and fake Runners. The last part builds the real
Settings window (app id overridden) to check the page is wired in. Run from ~/.config/controlpanel:

  env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE GDK_BACKEND=x11 \
      xvfb-run -a -s "-screen 0 1280x800x24" python3 tests/gui_appman.py [screenshot-dir]

Hovering and real clicks are not simulated: buttons' own handlers are called directly.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tests"))
TMP = tempfile.mkdtemp(prefix="appman-gui-")
os.environ.update(SYSADMIN_CACHE_DIR=os.path.join(TMP, "cache"), FLATPAK_USER_DIR=os.path.join(TMP, "fp"),
                  GSK_RENDERER="cairo")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
OUT = sys.argv[1] if len(sys.argv) > 1 else TMP

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import importlib.util  # noqa: E402

import test_appman as T  # noqa: E402

from appman.common import Store  # noqa: E402
from appman.pane import AppsPane  # noqa: E402
try:                                             # the look's shape + accent; plain style.css without it
    import design  # noqa: E402
except ImportError:
    design = None

from appman import running as RUN  # noqa: E402
from appman import uninstall as UN  # noqa: E402
from sysadmin import cleanup as C  # noqa: E402
from sysadmin import packages, procs  # noqa: E402
from sysadmin.apps import catalog, removal, storage  # noqa: E402

results = []


def check(name, ok, info=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info and not ok else ""), flush=True)


def spin(pred, timeout=25):
    """Run the main loop until pred() holds."""
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        if pred():
            return True
        time.sleep(0.02)
    return False


def settle(sec=0.25):
    end = time.monotonic() + sec
    spin(lambda: time.monotonic() > end, sec + 1)


def shot(win, name):
    p = Gtk.WidgetPaintable.new(win)
    s = Gtk.Snapshot()
    p.snapshot(s, win.get_width(), win.get_height())
    n = s.to_node()
    if n is None:
        return None
    path = f"{OUT}/{name}.png"
    win.get_renderer().render_texture(n, None).save_to_png(path)
    return path


def texts(w):
    out = []

    def walk(x):
        if isinstance(x, Gtk.Label):
            out.append(x.get_text())
        c = x.get_first_child()
        while c:
            walk(c)
            c = c.get_next_sibling()
    walk(w)
    return "\n".join(out)


def switches(w):
    out = []

    def walk(x):
        if isinstance(x, Gtk.Switch):
            out.append(x)
        c = x.get_first_child()
        while c:
            walk(c)
            c = c.get_next_sibling()
    walk(w)
    return out


def main():
    db = T.make_db()
    os.environ["SYSADMIN_PACMAN_DB"] = db
    home = os.path.join(os.path.expanduser("~"), ".cache", "appman-gui-" + str(os.getpid()))
    os.makedirs(os.path.join(home, ".config", "appa"))
    os.makedirs(os.path.join(home, ".local/share/applications"))
    open(os.path.join(home, ".config/appa/settings"), "w").write("keep me")
    os.environ.update(SYSADMIN_HOME=home, XDG_DATA_HOME=os.path.join(home, ".local/share"),
                      SYSADMIN_APP_DIRS=os.path.join(home, ".local/share/applications"))
    packages.invalidate()
    storage.forget_measurements()

    app = Gtk.Application(application_id="dev.test.appman.gui")
    assert app.get_application_id() not in ("dev.controlpanel.Applications", "dev.controlpanel.Settings")
    app.register(None)
    Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
    Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
    from gi.repository import Gdk
    prov, geo = Gtk.CssProvider(), Gtk.CssProvider()
    if design is not None:
        design.load(prov, os.path.join(HERE, "style.css"), "settings")
    else:
        prov.load_from_path(os.path.join(HERE, "style.css"))
    geo.load_from_path(os.path.join(HERE, "apps.css"))
    for pr in (prov, geo):
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), pr, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    store = Store()
    pane = AppsPane(store)
    win = Gtk.ApplicationWindow(application=app, title="Apps & Storage test")
    win.add_css_class("cp")
    win.set_child(pane)
    win.set_default_size(970, 760)               # Settings is 1200 wide, minus its 230 px sidebar
    check("nothing is read before the page is shown", store.cat is None and not store.loading)
    win.present()

    check("loading state shown first", store.loading or store.cat is None)
    check("catalog loads", spin(lambda: store.cat is not None and not store.loading))
    check("fixture packages listed", store.cat.find("appa") is not None)

    # ---------- Installed: filters and sorting
    ip = pane.installed
    pane.stack.set_visible_child_name("installed")
    settle()
    ip.kind.set_selected(3)
    settle()
    n_all = ip.sel.get_n_items()
    check("all-kinds shows every record", n_all == len(store.cat.records), n_all)
    ip.search.set_text("needsit")
    check("search narrows", spin(lambda: ip.sel.get_n_items() == 1))
    ip.search.set_text("qqqqnothing")
    check("empty state", spin(lambda: ip.stack.get_visible_child_name() == "empty"))
    ip.search.set_text("")
    spin(lambda: ip.sel.get_n_items() == n_all)
    ip.sort.set_selected(1)
    settle()
    vals = [store.size_of(ip.sel.get_item(i).rec)["value"] for i in range(ip.sel.get_n_items())]
    known = [v for v in vals if v is not None]
    check("size sort is descending", known == sorted(known, reverse=True))
    check("unknown sizes sort last", all(v is None for v in vals[len(known):]))
    ip.sort.set_selected(0)
    src = ip._sources.index("foreign") if "foreign" in ip._sources else 0
    ip.source.set_selected(src)
    settle()
    check("source filter", all(ip.sel.get_item(i).rec["source"] == "foreign" for i in range(ip.sel.get_n_items())))
    ip.source.set_selected(0)
    ip.select("pacman:appa")
    check("details open", spin(lambda: ip.detail.rec is not None and "Installation" in texts(ip.detail)))
    check("accuracy label shown", "exact" in texts(ip.detail))
    check("unknown shown as Unknown", "Unknown" in texts(ip.detail) or "1.0 MiB" in texts(ip.detail))

    # ---------- Uninstall: happy path, data left alone
    rec = store.cat.find("appa")
    rec["kind"] = "graphical"                    # the fixture has no launcher to earn it
    store.assoc[rec["id"]] = storage.candidates(rec)
    runner = T.FakeRunner(effect=lambda a: (T.remove_pkg(db, "appa"), T.remove_pkg(db, "onlya"))
                          if "pacman" in a else None)
    store.runner = runner

    def flow():
        return pane.root_stack.get_child_by_name("uninstall")

    pane.uninstall(rec)
    check("step 1 plan", spin(lambda: flow().plan is not None))
    settle(0.1)
    t = texts(flow())
    check("step 1 lists exclusive dep", "onlya" in t)
    check("step 1 lists kept dep", "sharedlib" in t)
    flow().step_data()
    t = flow()
    check("step 2 data is off by default", not t.data_switch.get_active() and not t.cand_box.get_sensitive())
    check("every leftover starts unchecked", not any(s.get_active() for s in switches(t) if s is not t.data_switch))
    path = os.path.join(home, ".config/appa")
    # Choosing a folder while the master switch is off must not count.
    item = [s for s in switches(t) if s is not t.data_switch][0]
    item.set_active(True)
    check("master switch off ignores picks", t.data_paths() == [])
    item.set_active(False)
    t.step_confirm()
    check("step 3 verifies", spin(lambda: "still matches" in texts(flow())))
    check("step 3 says no data touched", "No data will be touched" in texts(flow()))
    flow().run()
    check("removal finishes", spin(lambda: "Done" in texts(flow()), 10), texts(flow())[:200])
    check("two-package plan snapshots first, then exact argv", runner.calls[-1] == ["pkexec", "pacman", "-Rs", "--noconfirm", "--", "appa"]
          and runner.calls[0][:2] == ["pkexec", "timeshift"] and len(runner.calls) == 2, runner.calls)
    check("user data untouched", os.path.exists(os.path.join(path, "settings")))
    flow().on_done(True)
    check("catalog refreshes after removal", spin(lambda: not store.loading and store.cat.find("appa") is None))

    # ---------- plan changes between steps
    rec = store.cat.find("appb")
    pane.uninstall(rec)
    spin(lambda: flow().plan is not None)
    flow().step_data()
    T.add_pkg(db, "dependent", depends=["appb"])
    runner.calls.clear()
    flow().step_confirm()
    check("changed plan is caught at step 3", spin(lambda: "plan changed" in texts(flow())))
    check("changed plan ran nothing", runner.calls == [])
    pane._flow_done(False)
    T.remove_pkg(db, "dependent")
    packages.invalidate()

    # ---------- cancelled password prompt
    store.cat = catalog.get(True)
    rec = store.cat.find("appb")
    store.runner = T.FakeRunner(rc=126)
    pane.uninstall(rec)
    spin(lambda: flow().plan is not None)
    flow().step_data()
    flow().step_confirm()
    spin(lambda: "still matches" in texts(flow()))
    flow().run()
    check("cancel reports cancelled", spin(lambda: "cancelled" in texts(flow()).lower()))
    check("cancel does not refresh as changed", flow().changed is False)
    check("package survives cancel", "appb" in packages.index())
    pane._flow_done(False)

    # ---------- data only after success, only what was chosen
    T.add_pkg(db, "appz", desc="has data")
    os.makedirs(os.path.join(home, ".config/appz"))
    os.makedirs(os.path.join(home, ".cache/appz"))
    packages.invalidate()
    store.cat = catalog.get(True)
    store.assoc = storage.associate_all(store.cat)
    rec = store.cat.find("appz")
    rec["kind"] = "graphical"
    store.assoc[rec["id"]] = storage.candidates(rec)
    fail = T.FakeRunner(rc=1, out="error: broke")
    store.runner = fail
    pane.uninstall(rec)
    spin(lambda: flow().plan is not None)
    flow().step_data()
    f = flow()
    f.data_switch.set_active(True)
    settle(0.1)
    target = os.path.join(home, ".config/appz")
    pick = [s for s in switches(f) if s is not f.data_switch]
    check("two leftovers offered", len(pick) == 2, len(pick))
    pick[0].set_active(True)
    check("one path chosen", len(f.data_paths()) == 1, f.data_paths())
    chosen = f.data_paths()[0]
    f.step_confirm()
    spin(lambda: "still matches" in texts(flow()))
    check("step 3 repeats the chosen path", chosen in texts(flow()))
    flow().run()
    check("failure reported", spin(lambda: "broke" in texts(flow())))
    check("failed removal leaves data alone", os.path.exists(chosen) and not any("trash" in c for c in fail.calls))
    pane._flow_done(False)

    calls = []

    def ok_effect(a):
        calls.append(a)
        if "pacman" in a:
            T.remove_pkg(db, "appz")
        elif "trash" in a:
            os.rmdir(a[-1])
    store.runner = T.FakeRunner(effect=ok_effect)
    packages.invalidate()
    store.cat = catalog.get(True)
    rec = store.cat.find("appz")
    rec["kind"] = "graphical"
    store.assoc[rec["id"]] = storage.candidates(rec)
    pane.uninstall(rec)
    spin(lambda: flow().plan is not None)
    flow().step_data()
    f = flow()
    f.data_switch.set_active(True)
    settle(0.1)
    [s for s in switches(f) if s is not f.data_switch][0].set_active(True)
    chosen = f.data_paths()[0]
    f.step_confirm()
    spin(lambda: "still matches" in texts(flow()))
    with mock.patch.object(UN, "confirm", lambda _w, _h, d, _b, pick: (check("data has its own confirmation", chosen in d), pick(1))):
        flow()._ask()
    check("removal then trash", spin(lambda: "Done" in texts(flow()), 10), texts(flow())[:200])
    kinds = ["pacman" if "pacman" in c else "trash" if "trash" in c else "?" for c in calls]
    check("package first, data second", kinds == ["pacman", "trash"], calls)
    others_left = [p for p in (target, os.path.join(home, ".cache/appz")) if p != chosen]
    check("unchosen path stays", all(os.path.exists(p) for p in others_left))
    pane._flow_done(False)

    # ---------- guidance only / blocked
    packages.invalidate()
    store.cat = catalog.get(True)
    r = catalog._blank("other:npm:x", "x", "npm")
    r.update(guidance="npm uninstall -g x", managed_by="npm")
    pane.uninstall(r)
    spin(lambda: flow().plan is not None)
    settle(0.1)
    check("guidance shown, no remove button", "npm uninstall -g x" in texts(flow()) and "Next" not in texts(flow().buttons))
    pane._flow_done(False)
    rec = store.cat.find("noguitool")
    pane.uninstall(rec)
    spin(lambda: flow().plan is not None)
    settle(0.1)
    check("blocked plan has no Next", "needsit" in texts(flow()) and "Next" not in texts(flow().buttons))
    pane._flow_done(False)

    # ---------- Running
    rp = pane.running
    pane.stack.set_visible_child_name("running")
    check("running rows appear", spin(lambda: len(rp.rows) > 5))
    prot = [r for r in rp.rows.values() if r.g["protected"]]
    check("protected rows have Close disabled", prot and all(not r.close_btn.get_sensitive() for r in prot))
    check("protected rows explain why", all(r.close_btn.get_tooltip_text() for r in prot))
    settle(2.3)
    check("cpu sampled", any(r.g["cpu"] is not None for r in rp.rows.values()))

    # A disposable stubborn process through the real page code.
    code = ("import signal,time\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\nprint('r',flush=True)\ntime.sleep(60)")
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    threading.Thread(target=p.wait, daemon=True).start()
    st = procs.read_proc(p.pid).start
    g = {"name": "disposable", "count": 1, "windows": [], "terminal": False, "targets": [(p.pid, st)],
         "roots": [(p.pid, st)], "protected": None}
    asked = []
    with mock.patch.object(RUN, "confirm", lambda _w, h, _d, b, pick: asked.append((h, b, pick))):
        rp.close_app(g)
        check("close asks first", spin(lambda: len(asked) == 1))
        asked.pop()[2](1)
        check("stubborn process offers force", spin(lambda: len(asked) == 1, 12) and "Force quit" in asked[0][1],
              asked)
        check("force not applied automatically", p.poll() is None)
        asked.pop()[2](1)
        check("force quit stops it", spin(lambda: p.poll() is not None, 6))
    settle(0.2)

    # ---------- error state
    with mock.patch.object(catalog, "get", side_effect=RuntimeError("database exploded")):
        store.load(True)
        check("error state", spin(lambda: store.error is not None and not store.loading))
    pane.stack.set_visible_child_name("installed")
    settle()
    check("error shown in list", ip.stack.get_visible_child_name() == "error" and "exploded" in texts(ip))
    store.load(True)
    check("retry recovers", spin(lambda: store.error is None and not store.loading))

    # ---------- large catalog
    many = []
    for i in range(6000):
        r = catalog._blank(f"x:{i}", f"Synthetic app {i}", "pacman")
        r["desc"] = "generated"
        r["kind"] = "graphical"
        r["size"] = {"value": i * 1000, "kind": "exact", "note": ""}
        many.append(r)
    t0 = time.monotonic()
    store.cat = catalog.Catalog(many)
    store.assoc, store.files = {}, {}
    ip.render()
    t1 = time.monotonic()
    ip.search.set_text("app 5999")
    spin(lambda: ip.sel.get_n_items() == 1, 5)
    t2 = time.monotonic()
    ip.search.set_text("")
    ip.sort.set_selected(1)
    settle(0.05)
    t3 = time.monotonic()
    check("6000 rows: load stays usable (under 1 s)", t1 - t0 < 1, t1 - t0)
    check("6000 rows: search stays usable (under 1 s)", t2 - t1 < 1, t2 - t1)
    check("6000 rows: sort stays usable (under 1 s)", t3 - t2 < 1, t3 - t2)
    print(f"timing: load {t1 - t0:.3f}s search {t2 - t1:.3f}s sort {t3 - t2:.3f}s", flush=True)
    ip.sort.set_selected(0)

    storage_tab(app, pane, win, home)
    settings_window(app, home)

    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)} passed, {len(bad)} failed", flush=True)
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(1 if bad else 0)


class CleanRunner:
    def __init__(self, rc=0):
        self.calls, self.rc = [], rc

    def run(self, argv, timeout=900):
        self.calls.append(argv)
        return self.rc, "", ""


def storage_tab(app, pane, win, home):
    """Storage & cleanup against the sandbox home's cache dir; commands go to a fake Runner."""
    cache = os.path.join(home, ".cache")
    for d, f in (("yay/pkg", "a.tar"), ("floorp/prof/cache2", "x"), ("thumbnails/large", "t.png")):
        os.makedirs(os.path.join(cache, d), exist_ok=True)
        with open(os.path.join(cache, d, f), "wb") as fh:
            fh.write(b"x" * 50000)
    outside = os.path.join(home, "precious")
    os.makedirs(outside)
    open(os.path.join(outside, "keep"), "w").write("keep")
    os.symlink(outside, os.path.join(cache, "yay", "link-out"))
    check("cleanup roots are the sandbox", C.cache_root() == cache)
    storage.forget_measurements()
    tab = pane.storage
    tab.runner = CleanRunner()
    floorp_running = [("/usr/lib/floorp/floorp", "floorp")]
    with mock.patch.object(C, "_running", return_value=floorp_running):
        pane.set_view("storage")
        check("storage tab shown", spin(lambda: pane.stack.get_visible_child() is tab))
        check("items measured", spin(lambda: tab.rows["yay"].m is not None, 40))
        check("disk meters shown", tab.disks.get_first_child() is not None)
        y, fl, el = tab.rows["yay"], tab.rows["floorp"], tab.rows["electron"]
        check("missing cache hidden", not el.get_visible())
        check("present cache shown with a size", y.get_visible() and y.size.get_text() not in ("…", "unknown"),
              y.size.get_text())
        check("busy app disables its row", not fl.btn.get_sensitive() and "Close Floorp" in fl.status.get_text())
        y.btn.emit("clicked")
        check("Clear asks inline first", y.sure.get_visible() and "Free" in y.q.get_text()
              and "permanently" in y.q.get_text())
        check("recommended button is primary", y.yes.has_css_class("primary"))
        shot(win, "apps-storage-confirm")
        y.yes.emit("clicked")
        k1_before = tab.rows["pacman_k1"].m
        check("clear finishes", spin(lambda: "freed" in y.status.get_text(), 20), y.status.get_text())
        check("every row re-measured after a clear (overlapping lines)",
              spin(lambda: not tab._measuring and tab.rows["pacman_k1"].m is not k1_before, 30))
        check("result message survives the re-measure", "freed" in y.status.get_text() and y.m["bytes"] == 0,
              (y.status.get_text(), y.m))
        # a clear that raises must not leave the row stuck on "clearing…"
        th = tab.rows["thumbnails"]
        with mock.patch.object(C, "clear", side_effect=RuntimeError("disk on fire")):
            th.btn.emit("clicked")
            th.yes.emit("clicked")
            check("raising clear is reported", spin(lambda: "disk on fire" in th.status.get_text(), 10),
                  th.status.get_text())
        check("raising clear unlocks the row", not th.working and spin(lambda: th.btn.get_sensitive(), 30))
        with mock.patch.object(C, "measure_all", side_effect=OSError("no proc")):
            tab.measure()
            check("raising measure is reported", spin(lambda: "measuring failed" in tab.note.get_text(), 10))
        check("measure unlocked after a failure", not tab._measuring)
        tab.measure()
        spin(lambda: not tab._measuring and "measuring failed" not in tab.note.get_text(), 30)
        # Chrome: the busy message says why it stays busy
        ch = tab.rows["chrome"]
        ch.show({"id": "chrome", "bytes": 10**6, "available": True, "busy": "Chrome", "targets": []})
        check("Chrome busy message names the AI bridge", "ai-bridge" in ch.status.get_text(), ch.status.get_text())
        ch.show({"id": "chrome", "bytes": 10**6, "available": True, "busy": "", "targets": []})
        check("busy message clears when the app closes", "Close" not in ch.status.get_text())
    check("cache emptied, dir kept", os.path.isdir(os.path.join(cache, "yay")) and os.listdir(os.path.join(cache, "yay")) == [])
    check("symlinked folder outside untouched", os.path.isfile(os.path.join(outside, "keep")))
    check("other caches untouched", os.path.isfile(os.path.join(cache, "thumbnails/large/t.png")))
    jr = tab.rows["journal"]
    with mock.patch.object(C, "_running", return_value=[]):
        spin(lambda: jr.m is not None, 20)
        if jr.btn.get_sensitive():
            jr.btn.emit("clicked")
            check("password item says so", "password" in jr.q.get_text())
            jr.yes.emit("clicked")
            check("password item goes through the Runner",
                  spin(lambda: tab.runner.calls and tab.runner.calls[-1][:2] == ["pkexec", "journalctl"], 20),
                  tab.runner.calls)
        else:
            check("journal row readable", jr.m["bytes"] is not None or jr.m["available"])
    # one password job at a time
    k2 = tab.rows["pacman_k2"]
    fake_m = {"id": "pacman_k2", "bytes": 10**9, "available": True, "busy": "", "targets": []}
    k2.show(fake_m)
    tab.set_root_busy(True)
    check("password rows locked while one runs", not k2.btn.get_sensitive())
    n_calls = len(tab.runner.calls)
    k2._go()
    check("second password job refused", len(tab.runner.calls) == n_calls and "Another system cleanup"
          in k2.status.get_text())
    tab.set_root_busy(False)
    check("password rows unlock after", k2.btn.get_sensitive())
    check("orphans card filled", spin(lambda: "Checking" not in texts(tab.orphans), 20))
    shot(win, "apps-storage-tab")
    # Overview's cleanup button leads here
    pane.set_view("overview")
    settle()
    btn = []

    def walk(x):
        if isinstance(x, Gtk.Button) and x.get_label() == "Clear caches and old packages…":
            btn.append(x)
        c = x.get_first_child()
        while c:
            walk(c)
            c = c.get_next_sibling()
    spin(lambda: (btn.clear(), walk(pane.overview), bool(btn))[-1], 20)
    check("Overview offers the cleanup", bool(btn))
    if btn:
        btn[0].emit("clicked")
        check("Overview button opens Storage & cleanup", pane.stack.get_visible_child() is tab)
    win.close()
    settle()


def settings_window(app, home):
    """The real Settings window: page wired in, sidebar, search → tab, Esc during an uninstall."""
    from gi.repository import Gdk
    spec = importlib.util.spec_from_file_location("settings_app", os.path.join(HERE, "app.py"))
    SA = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(SA)
    import schema as S
    w = SA.Window(app)
    w.present()
    check("Apps & Storage is a Home tile", S.APPS_PAGE in S.home_pages())
    check("old Storage / Applications entries gone",
          w.stack.get_child_by_name("Storage") is None and w.stack.get_child_by_name("Applications") is None)
    check("Settings renders with cairo", os.environ.get("GSK_RENDERER") == "cairo")
    check("old --page names map", S.OLD_PAGES["Storage"] == (S.APPS_PAGE, "storage"))
    w.search.set_text("gradle cache")
    w._run_search()
    idx = next((i for i, h in enumerate(w._hits) if h.page == S.APPS_PAGE and h.view == "storage"), None)
    check("search finds the cleanup", idx is not None, [h.label for h in w._hits][:5])
    if idx is not None:
        w._open_hit(idx)
        settle()
        check("search hit opens the right tab", w.stack.get_visible_child() is w.apps
              and w.apps.stack.get_visible_child_name() == "storage")
    w.search.set_text("")
    settle(0.3)
    w.stack.set_visible_child_name(S.APPS_PAGE)
    check("pane loads when shown", spin(lambda: w.apps.store.cat is not None and not w.apps.store.loading, 30))
    for v in ("overview", "installed", "running", "storage"):
        w.apps.set_view(v)
        settle(0.6)
        shot(w, f"settings-apps-{v}")
    th = w.apps.storage.rows["thumbnails"]
    if th.btn.get_sensitive():
        th.btn.emit("clicked")
        settle(0.3)
        shot(w, "settings-apps-storage-confirm")
        th._ask(False)
    heads = w.apps.storage.tier_heads
    check("empty tier has no heading", not heads["redownload"].get_visible() and heads["safe"].get_visible())
    rec = w.apps.store.cat.find("appb")
    w.apps.uninstall(rec)
    settle(0.3)
    check("uninstall flow is busy", w.apps.busy())
    handled = w._key(None, Gdk.KEY_Escape, 0, 0)
    settle()
    check("Esc during uninstall keeps Settings open", not handled and w.get_visible())
    w.apps._flow_done(False)
    check("flow done leaves busy", not w.apps.busy())
    w.close()
    settle()


main()
