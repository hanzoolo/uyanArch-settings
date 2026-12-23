#!/usr/bin/env python3
"""Application Manager tests. Run from ~/.config/controlpanel:

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_appman -v

Safe by construction: pacman tests use a fixture database (SYSADMIN_PACMAN_DB) and a fake
Runner; Flatpak execution tests use a private FLATPAK_USER_DIR holding throwaway refs and skip
when those cannot be built; signal tests only target processes started here. Nothing here can
remove a real package or touch ~/.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
_TMP = tempfile.mkdtemp(prefix="appman-test-")
os.environ["SYSADMIN_CACHE_DIR"] = os.path.join(_TMP, "cache")
# libflatpak reads this once per process, so it must be set before the first Flatpak call.
os.environ["FLATPAK_USER_DIR"] = os.path.join(_TMP, "flatpak-user")

from sysadmin import packages, procs  # noqa: E402
from sysadmin.apps import aur, catalog, others, removal, storage, terminate  # noqa: E402
from sysadmin.apps import flatpak as FP  # noqa: E402


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


# ---------------------------------------------------------------------- pacman fixture
def add_pkg(db, name, ver="1.0-1", reason=0, depends=(), size=1048576, desc="fixture"):
    d = os.path.join(db, "local", f"{name}-{ver}")
    os.makedirs(d)
    deps = "".join(f"{x}\n" for x in depends)
    with open(os.path.join(d, "desc"), "w") as f:
        f.write(f"%NAME%\n{name}\n\n%VERSION%\n{ver}\n\n%BASE%\n{name}\n\n%DESC%\n{desc}\n\n%ARCH%\nany\n\n"
                f"%BUILDDATE%\n1700000000\n\n%INSTALLDATE%\n1700000000\n\n%PACKAGER%\nfixture\n\n%SIZE%\n{size}\n\n"
                f"%REASON%\n{reason}\n\n%LICENSE%\nMIT\n\n%VALIDATION%\nnone\n\n"
                + (f"%DEPENDS%\n{deps}\n" if deps else ""))
    with open(os.path.join(d, "files"), "w") as f:
        f.write("%FILES%\n")


def remove_pkg(db, name):
    for n in os.listdir(os.path.join(db, "local")):
        if n.startswith(name + "-") and n[len(name) + 1].isdigit():
            shutil.rmtree(os.path.join(db, "local", n))


def make_db():
    db = tempfile.mkdtemp(dir=_TMP)
    os.makedirs(os.path.join(db, "local"))
    os.makedirs(os.path.join(db, "sync"))
    with open(os.path.join(db, "local", "ALPM_DB_VERSION"), "w") as f:
        f.write("9\n")
    add_pkg(db, "appa", depends=["onlya", "sharedlib"], size=2097152)
    add_pkg(db, "appb", depends=["sharedlib"])
    add_pkg(db, "onlya", reason=1, size=3145728)
    add_pkg(db, "sharedlib", reason=1)
    add_pkg(db, "noguitool", desc="no launcher at all, still needed")
    add_pkg(db, "needsit", depends=["noguitool"])
    return db


class Fixture(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.env = mock.patch.dict(os.environ, {"SYSADMIN_PACMAN_DB": self.db})
        self.env.start()
        packages.invalidate()

    def tearDown(self):
        self.env.stop()
        packages.invalidate()

    def rec(self, name):
        r = catalog._pkg_rec(packages.index()[name])
        return r


class FakeRunner:
    """Records every argv. `effect` simulates what the real command would have done."""

    def __init__(self, rc=0, out="", effect=None, by_cmd=None):
        self.rc, self.out, self.effect, self.calls, self.by_cmd = rc, out, effect, [], by_cmd or {}

    def run(self, argv, on_line=None, extra=None):
        self.calls.append(list(argv))
        if self.effect:
            self.effect(argv)
        for k, v in self.by_cmd.items():
            if k in argv:
                return v
        return self.rc, self.out


# ---------------------------------------------------------------------- phase 1: cache
class Cache(Fixture):
    def test_repeat_calls_do_not_reparse(self):
        packages.index()
        before = packages.STATS["parses"]
        for _ in range(5):
            packages.index()
            packages.removal_preview("appb", True)
        self.assertEqual(packages.STATS["parses"], before)

    def test_install_invalidates(self):
        self.assertNotIn("newpkg", packages.index())
        add_pkg(self.db, "newpkg")
        self.assertIn("newpkg", packages.index())

    def test_remove_invalidates(self):
        self.assertIn("appb", packages.index())
        remove_pkg(self.db, "appb")
        self.assertNotIn("appb", packages.index())

    def test_reason_change_invalidates(self):
        """`pacman -D --asdeps` only rewrites desc; a directory mtime would miss it."""
        self.assertTrue(packages.index()["noguitool"]["explicit"])
        d = [n for n in os.listdir(os.path.join(self.db, "local")) if n.startswith("noguitool")][0]
        p = os.path.join(self.db, "local", d, "desc")
        s = open(p).read().replace("%REASON%\n0", "%REASON%\n1")
        time.sleep(0.01)
        open(p, "w").write(s)
        self.assertFalse(packages.index()["noguitool"]["explicit"])

    def test_disk_cache_survives_a_new_process(self):
        packages.index()
        packages._mem.update(sig=None, pkgs=None)
        hits, parses = packages.STATS["disk_hits"], packages.STATS["parses"]
        packages.index()
        self.assertEqual((packages.STATS["disk_hits"], packages.STATS["parses"]), (hits + 1, parses))

    def test_manual_refresh_rereads(self):
        packages.index()
        n = packages.STATS["parses"]
        packages.index(refresh=True)
        self.assertEqual(packages.STATS["parses"], n + 1)

    def test_returned_copies_cannot_corrupt_cache(self):
        packages.all_packages()[0]["name"] = "changed"
        self.assertNotIn("changed", packages.index())

    def test_size_and_date_parsed(self):
        p = packages.index()["appa"]
        self.assertEqual(p["size_bytes"], 2097152)
        self.assertEqual(p["installed_ts"], 1700000000)


class ParseHelpers(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(packages.parse_size("1.00 KiB"), 1024)
        self.assertEqual(packages.parse_size("2.00 GiB"), 2 * 2**30)
        self.assertIsNone(packages.parse_size(""))

    def test_dep_name(self):
        self.assertEqual(packages.dep_name("java-runtime>=8"), "java-runtime")
        self.assertEqual(packages.dep_name("libfoo.so=1-64"), "libfoo.so")


# ---------------------------------------------------------------------- phase 1: live catalog
class LiveCatalog(unittest.TestCase):
    """Reads the real system; asserts only what must always hold."""

    @classmethod
    def setUpClass(cls):
        packages.invalidate()
        cls.cat = catalog.get(refresh=True)

    def test_every_package_once(self):
        ids = [r["id"] for r in self.cat.records]
        self.assertEqual(len(ids), len(set(ids)))
        pk = [r["pkg"] for r in self.cat.records if r["pkg"]]
        self.assertEqual(sorted(pk), sorted(subprocess.run(["pacman", "-Qq"], capture_output=True, text=True)
                                            .stdout.split()))

    def test_flatpak_apps_match_cli(self):
        cli = subprocess.run(["flatpak", "list", "--app", "--columns=application"], capture_output=True,
                             text=True).stdout.split()
        self.assertEqual(sorted(r["app_id"] for r in self.cat.records if r["app_id"]), sorted(cli))

    def _named(self, needle):
        return [r for r in self.cat.records if r["kind"] == "graphical" and needle in r["name"].lower()]

    def test_named_dedupe(self):
        self.assertEqual(len(self._named("floorp")), 1)
        self.assertEqual(len(self._named("libreoffice")), 1)
        self.assertEqual(len(self._named("bottles")), 1)
        self.assertGreater(len(self.cat.find("libreoffice-fresh")["launchers"]), 3)

    def test_every_visible_launcher_lands_once(self):
        seen = {}
        for r in self.cat.records:
            for x in r["launchers"]:
                self.assertNotIn(x["id"], seen, f"{x['id']} on two records")
                seen[x["id"]] = r["id"]
        entries, _ = catalog.read_entries()
        for e in entries.values():
            if e["visible"]:
                self.assertIn(e["id"], seen, e["path"])

    def test_portal_launcher_groups_under_bottles(self):
        b = self.cat.by_id.get("flatpak:com.usebottles.bottles")
        if b is None:
            self.skipTest("Bottles not installed")
        self.assertTrue(any(x["portal"] for x in b["launchers"]))
        self.assertFalse(any(r["source"] == "user" and "factorio" in r["name"].lower() for r in self.cat.records))

    def test_owned_dirs_not_listed_as_manual(self):
        self.assertFalse(any(r["id"] == "other:manual:/opt/android-studio" for r in self.cat.records))

    def test_sizes_match_pacman(self):
        out = subprocess.run(["pacman", "-Qi", "steam", "bash", "fish"], capture_output=True, text=True,
                             env=dict(os.environ, LC_ALL="C")).stdout
        for block in out.strip().split("\n\n"):
            name = [ln.split(":", 1)[1].strip() for ln in block.splitlines() if ln.startswith("Name")][0]
            size = [ln.split(":", 1)[1].strip() for ln in block.splitlines() if ln.startswith("Installed Size")][0]
            self.assertEqual(self.cat.find(name)["size"]["value"], packages.parse_size(size), name)

    def test_flatpak_sizes_match_libflatpak_kind(self):
        for r in self.cat.records:
            if r["source"] == "flatpak":
                self.assertEqual(r["size"]["kind"], "exact")
                self.assertIsNotNone(r["size"]["value"])

    def test_classes_are_sensible(self):
        k = {n: self.cat.find(n)["kind"] for n in ("steam", "git", "linux", "glibc", "neovim")}
        self.assertEqual(k, {"steam": "graphical", "git": "tool", "linux": "system", "glibc": "system",
                             "neovim": "tool"})

    def test_kind_never_grants_removal(self):
        """removal.py must not look at launchers or kind at all."""
        src = open(removal.__file__).read()
        self.assertNotIn('rec["kind"]', src)
        self.assertNotIn('["launchers"]) ', src.replace('rec["launchers"]:', ""))

    def test_cli_commands_run(self):
        for args in (["apps", "--kind", "graphical"], ["app", "steam"], ["storage", "steam"], ["rmplan", "tty-clock"],
                     ["procs"], ["cache"], ["pkgs"], ["rmpreview", "tty-clock", "--deps"]):
            r = subprocess.run([sys.executable, "-m", "sysadmin"] + args, cwd=HERE, capture_output=True, text=True,
                               env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(r.returncode, 0, f"{args}: {r.stderr[-400:]}")


# ---------------------------------------------------------------------- phase 1: storage
class Storage(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir=_TMP)
        self.env = mock.patch.dict(os.environ, {"SYSADMIN_HOME": self.home})
        self.env.start()
        storage.forget_measurements()

    def tearDown(self):
        self.env.stop()
        storage.forget_measurements()

    def mk(self, rel, size=4096):
        p = os.path.join(self.home, rel)
        os.makedirs(p, exist_ok=True)
        with open(os.path.join(p, "f"), "wb") as f:
            f.write(b"x" * size)
        return p

    def base(self, **kw):
        r = catalog._blank("pacman:demo", "demo", "pacman")
        r.update(pkg="demo", kind="graphical", **kw)
        return r

    def test_unknown_is_never_zero(self):
        self.assertEqual(storage.show(storage.M(None, "unknown")), "Unknown")
        self.assertEqual(storage.show(storage.M(None, "pending")), "Not measured")
        m = storage._category_measure([], False, self.base())
        self.assertIsNone(m["value"])
        self.assertEqual(m["kind"], "unknown")

    def test_flatpak_empty_is_a_real_none(self):
        r = catalog._blank("flatpak:a", "a", "flatpak")
        m = storage._category_measure([], False, r)
        self.assertEqual((m["value"], m["kind"]), (0, "none"))
        self.assertEqual(storage.show(m), "None")

    def test_name_match_is_labelled(self):
        self.mk(".config/demo")
        c = storage.candidates(self.base())
        self.assertEqual([x["confidence"] for x in c], ["matched"])
        m = storage._category_measure(c, True, self.base())
        self.assertEqual(m["kind"], "matched")
        self.assertIn("name", m["note"].lower())

    def test_exact_names_only(self):
        self.mk(".config/demo-unrelated")
        self.mk(".config/mydemo")
        self.assertEqual(storage.candidates(self.base()), [])

    def test_flatpak_paths_are_verified(self):
        self.mk(".var/app/org.x.Y/data")
        self.mk(".var/app/org.x.Y/cache")
        r = catalog._blank("flatpak:org.x.Y", "Y", "flatpak")
        r["app_id"], r["kind"] = "org.x.Y", "graphical"
        c = storage.candidates(r)
        self.assertEqual({x["confidence"] for x in c}, {"verified"})
        self.assertEqual({x["category"] for x in c}, {"data", "cache"})

    def test_system_components_get_no_guesses(self):
        self.mk(".config/demo")
        self.assertEqual(storage.candidates(self.base() | {"kind": "system"}), [])

    def test_two_apps_claiming_a_path_counted_once(self):
        p = self.mk(".config/demo", 8192)
        one = storage.du(p)["bytes"]

        class C:
            records = []
        t = storage.totals(C(), {"a": [{"path": p, "category": "config", "confidence": "matched"}],
                                 "b": [{"path": p, "category": "config", "confidence": "matched"}]}, measure=True)
        self.assertEqual(t["user_files"]["config/matched"], one)

    def test_du_marks_unreadable_incomplete(self):
        p = self.mk(".config/demo")
        q = os.path.join(p, "locked")
        os.makedirs(q)
        os.chmod(q, 0)
        try:
            self.assertFalse(storage.du(p, fresh=True)["complete"])
        finally:
            os.chmod(q, 0o755)

    def test_safe_leftover(self):
        good = self.mk(".config/demo")
        self.assertTrue(storage.safe_leftover(good)[0])
        for rel in ("", ".config", ".local/share", ".cache", ".ssh", ".gnupg", "Documents", ".var/app"):
            p = os.path.join(self.home, rel)
            os.makedirs(p, exist_ok=True)
            self.assertFalse(storage.safe_leftover(p)[0], rel)
        self.assertFalse(storage.safe_leftover("/etc")[0])
        self.assertFalse(storage.safe_leftover("relative/path")[0])
        self.assertFalse(storage.safe_leftover(self.home + "/.config/../..")[0])
        self.assertFalse(storage.safe_leftover(os.path.join(self.home, "missing"))[0])

    def test_symlink_cannot_escape_home(self):
        out = tempfile.mkdtemp(dir=_TMP)
        ln = os.path.join(self.mk(".config/demo"), "link")
        os.symlink(out, ln)
        self.assertFalse(storage.safe_leftover(ln)[0])

    def test_core_config_is_never_offered(self):
        p = self.mk(".config/hypr")
        self.assertFalse(storage.safe_leftover(p)[0])


# ---------------------------------------------------------------------- phase 3: attribution
def P(pid, ppid, exe, argv=None, uid=None, comm=None, cgroup="", start=100):
    p = procs.Proc()
    p.pid, p.ppid, p.exe, p.argv = pid, ppid, exe, argv or [exe]
    p.comm = comm or os.path.basename(exe)[:15]
    p.state, p.ticks, p.start, p.rss = "S", 0, start, 4096
    p.uid = os.getuid() if uid is None else uid
    p.cgroup, p.kernel = cgroup, False
    return p


class FakeCat:
    def __init__(self):
        self.by_class = {"floorp": "pacman:floorp-bin"}
        self.by_stem = {}
        self.prefixes = [("/home/x/.local/share/claude", "other:manual:claude")]
        self.by_id = {i: dict(id=i, name=n, icon=None, kind=k) for i, n, k in (
            ("pacman:floorp-bin", "Floorp", "graphical"), ("pacman:foot", "Foot", "graphical"),
            ("pacman:fish", "fish", "tool"), ("pacman:notesnook", "Notesnook", "graphical"),
            ("pacman:gvfs", "gvfs", "system"), ("other:manual:claude", "Claude Code", "tool"))}


OWN = {"/usr/lib/floorp/floorp": "floorp-bin", "/usr/bin/foot": "foot", "/usr/bin/fish": "fish",
       "/usr/lib/notesnook/app.asar": "notesnook", "/usr/lib/gvfs/gvfsd-x": "gvfs"}


class Attribution(unittest.TestCase):
    def setUp(self):
        self.pat = mock.patch.object(packages, "owners", lambda paths, check=True: {p: OWN[p] for p in paths if p in OWN})
        self.pat.start()
        self.fi = mock.patch.object(procs, "_flatpak_id", lambda p: None)
        self.fi.start()

    def tearDown(self):
        self.pat.stop()
        self.fi.stop()

    def groups(self, tab, wins=()):
        tab = {p.pid: p for p in tab}
        tab.setdefault(1, P(1, 0, "/usr/lib/systemd/systemd", uid=0))
        return procs.attribute(tab, list(wins), FakeCat())

    def test_browser_children_are_one_app(self):
        g = self.groups([P(10, 1, "/usr/lib/floorp/floorp"),
                         P(11, 10, "/usr/lib/floorp/floorp", comm="Isolated Web Co"),
                         P(12, 10, "/usr/lib/floorp/floorp", comm="Web Content"),
                         P(13, 11, "/usr/bin/something-helper")],
                        [{"pid": 10, "class": "floorp", "title": "x", "address": "0x1"}])
        a = g["app:pacman:floorp-bin"]
        self.assertEqual((a.state, len(a.procs)), ("window", 4))

    def test_terminal_does_not_absorb_what_runs_in_it(self):
        g = self.groups([P(20, 1, "/usr/bin/foot"), P(21, 20, "/usr/bin/fish"),
                         P(22, 21, "/home/x/.local/share/claude/versions/2.0")],
                        [{"pid": 20, "class": "foot", "title": "t", "address": "0x2"}])
        self.assertEqual(len(g["app:other:manual:claude"].procs), 1)
        self.assertEqual(len(g["app:pacman:fish"].procs), 1)

    def test_own_window_is_listed_but_protected(self):
        """The caller's own window (SELF_PIDS: the dashboard, via procwatch) is a window group,
        not a hidden session one, and nothing will close it."""
        with mock.patch.object(procs, "SELF_PIDS", {os.getpid(), 40}):
            g = self.groups([P(40, 1, "/usr/lib/floorp/floorp")],
                            [{"pid": 40, "class": "floorp", "title": "me", "address": "0x4"}])
        a = g["app:pacman:floorp-bin"]
        self.assertEqual((a.state, a.protected), ("window", "this window"))
        r = terminate.graceful({"protected": a.protected, "targets": [(40, 100)], "roots": [(40, 100)],
                                "windows": a.windows})
        self.assertEqual(r["sent"], 0)
        self.assertTrue(r["refused"])

    def test_unknown_stays_unattributed(self):
        g = self.groups([P(30, 1, "/home/x/weird/daemon")])
        k = [x for x in g.values() if x.state == "unattributed"]
        self.assertEqual([x.name for x in k], ["daemon"])
        self.assertIsNone(k[0].id)

    def test_script_named_not_interpreter(self):
        path = os.path.join(_TMP, "myscript.py")
        open(path, "w").close()
        g = self.groups([P(31, 1, "/usr/bin/python3.14", [sys.executable, path])])
        self.assertTrue(any(x.name == "myscript.py" and x.state == "unattributed" for x in g.values()))

    def test_electron_is_looked_through(self):
        asar = os.path.join(_TMP, "app.asar")
        open(asar, "w").close()
        with mock.patch.dict(OWN, {os.path.realpath(asar): "notesnook"}):
            g = self.groups([P(32, 1, "/usr/lib/electron37/electron", ["/usr/lib/electron37/electron", asar])])
        self.assertIn("app:pacman:notesnook", g)

    def test_system_component_is_protected(self):
        g = self.groups([P(33, 1, "/usr/lib/gvfs/gvfsd-x")])
        self.assertEqual(g["app:pacman:gvfs"].state, "system")
        self.assertTrue(g["app:pacman:gvfs"].protected)

    def test_other_users_process_is_protected(self):
        g = self.groups([P(34, 1, "/usr/bin/dockerd", uid=0)])
        self.assertTrue(g["system:dockerd"].protected)

    def test_window_without_package_is_shown(self):
        g = self.groups([P(35, 1, "/usr/bin/python3.14", [sys.executable, "-m", "x"])],
                        [{"pid": 35, "class": "dev.me.Tool", "title": "My Tool", "address": "0x3"}])
        self.assertEqual(g["window:dev.me.Tool"].name, "My Tool")

    def test_children_of_waybar_stay_protected(self):
        g = self.groups([P(40, 1, "/usr/bin/waybar"), P(41, 40, "/usr/bin/bash", ["/usr/bin/bash"])])
        w = g["session:waybar"]
        self.assertEqual({p.pid for p in w.procs}, {40, 41})


class Protection(unittest.TestCase):
    def prot(self, p, tab=None):
        tab = tab or {}
        tab.setdefault(p.pid, p)
        return procs.is_protected(p, tab)

    def test_pid1(self):
        self.assertTrue(self.prot(P(1, 0, "/usr/lib/systemd/systemd", uid=0)))

    def test_names(self):
        for exe in ("/usr/bin/Hyprland", "/usr/bin/waybar", "/usr/bin/pipewire", "/usr/bin/wireplumber",
                    "/usr/bin/mako", "/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1",
                    "/usr/bin/hyprlock", "/usr/bin/Xwayland", "/usr/bin/dbus-broker"):
            self.assertTrue(self.prot(P(50, 1, exe)), exe)

    def test_ordinary_app_is_not(self):
        self.assertIsNone(self.prot(P(50, 1, "/usr/bin/gedit")))

    def test_compositor_chain(self):
        """The tty1 shell looks ordinary, but the session runs under it."""
        shell = P(60, 1, "/usr/bin/fish")
        hypr = P(61, 60, "/usr/bin/Hyprland", comm="Hyprland")
        self.assertTrue(self.prot(shell, {60: shell, 61: hypr}))

    def test_systemd_managed(self):
        cg = "/user.slice/user-1000.slice/user@1000.service/session.slice/foo.service"
        self.assertIn("foo.service", self.prot(P(70, 1, "/usr/bin/foo", cgroup=cg)))

    def test_catch_all_unit_is_not_managed(self):
        cg = "/user.slice/user-1000.slice/user@1000.service/session.slice/wayland-wm@hyprland.service"
        self.assertIsNone(self.prot(P(71, 1, "/usr/bin/gedit", cgroup=cg)))

    def test_self(self):
        self.assertEqual(self.prot(P(os.getpid(), 1, sys.executable)), "this window")


# ---------------------------------------------------------------------- phase 3: signals
class Termination(unittest.TestCase):
    def spawn(self, code):
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        p.stdout.readline()                      # wait until its handlers exist
        self.addCleanup(self._reap, p)
        return p

    def _reap(self, p):
        if p.poll() is None:
            p.kill()
        p.wait()
        p.stdout.close()

    def group(self, *ps, **kw):
        t = [(p.pid, procs.read_proc(p.pid).start) for p in ps]
        return {"targets": t, "roots": t, "windows": [], "protected": None, **kw}

    OBEDIENT = "import time; print('r', flush=True); time.sleep(60)"
    STUBBORN = ("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('r', flush=True); "
                "time.sleep(60)")

    @staticmethod
    def reaper(p):
        """A child of this test stays a zombie until waited for; a real app has another parent."""
        import threading
        threading.Thread(target=p.wait, daemon=True).start()

    def test_graceful(self):
        p = self.spawn(self.OBEDIENT)
        self.reaper(p)
        r = terminate.graceful(self.group(p), term_wait=3)
        self.assertEqual(r["alive"], [])
        self.assertEqual(r["sent"], 1)

    def test_stubborn_is_offered_then_forced(self):
        p = self.spawn(self.STUBBORN)
        self.reaper(p)
        g = self.group(p)
        r = terminate.graceful(g, term_wait=0.5)
        self.assertEqual(len(r["alive"]), 1, "graceful must not escalate on its own")
        self.assertIsNone(p.poll())
        f = terminate.force(r["alive"])
        self.assertEqual(f["alive"], [])

    def test_pid_reuse_is_refused(self):
        p = self.spawn(self.OBEDIENT)
        real = procs.read_proc(p.pid).start
        ok, why = terminate.send((p.pid, real - 1), signal.SIGTERM)
        self.assertFalse(ok)
        self.assertIn("reused", why)
        self.assertIsNone(p.poll())

    def test_gone_process(self):
        p = self.spawn(self.OBEDIENT)
        t = (p.pid, procs.read_proc(p.pid).start)
        p.kill()
        p.wait()
        self.assertFalse(terminate.send(t, signal.SIGTERM)[0])

    def test_protected_group_is_not_touched(self):
        p = self.spawn(self.OBEDIENT)
        r = terminate.graceful(self.group(p, protected="your panel"))
        self.assertEqual(r["sent"], 0)
        self.assertTrue(r["refused"])
        self.assertIsNone(p.poll())

    def test_recheck_at_signal_time(self):
        """A process that became protected after the list was built is still refused."""
        p = self.spawn(self.OBEDIENT)
        with mock.patch.object(procs, "is_protected", lambda *a, **k: "your panel"):
            r = terminate.force(self.group(p)["targets"])
        self.assertTrue(r["refused"])
        self.assertIsNone(p.poll())

    def test_pid1_and_root_refused_for_real(self):
        ok, why = terminate.send((1, procs.read_proc(1).start), signal.SIGTERM)
        self.assertFalse(ok)
        self.assertTrue(why)

    def test_compositor_refused_for_real(self):
        tab = procs.table()
        for p in tab.values():
            if p.comm.lower() == "hyprland" and p.uid == os.getuid():
                self.assertFalse(terminate.send((p.pid, p.start), 0)[0])   # signal 0 even if the check broke
                return
        self.skipTest("no compositor here")

    def test_windows_closed_first(self):
        p = self.spawn(self.OBEDIENT)
        self.reaper(p)
        calls = []

        def runner(argv):
            calls.append(argv)
            p.terminate()
            return 0
        terminate.graceful(self.group(p, windows=[{"address": "0xabc"}]), window_wait=2, runner=runner)
        self.assertEqual(calls, [["hyprctl", "dispatch", "closewindow", "address:0xabc"]])

    def test_group_includes_children_for_force(self):
        code = ("import subprocess,sys,signal,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "c=subprocess.Popen(['sleep','60'])\nprint(c.pid,flush=True)\ntime.sleep(60)")
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(self._reap, p)
        child = int(p.stdout.readline())
        self.reaper(p)
        ts = [(x, procs.read_proc(x).start) for x in (p.pid, child)]
        f = terminate.force(ts)
        self.assertEqual(f["refused"], [])
        self.assertFalse(terminate.alive(ts[0]))


class SamplerTest(unittest.TestCase):
    def test_busy_process_shows_cpu_and_pss_matches(self):
        p = subprocess.Popen([sys.executable, "-c", "while True: pass"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        cat = FakeCat()
        cat.records = []
        s = procs.Sampler()
        with mock.patch.object(packages, "owners", lambda paths, check=True: {}):
            s.sample(cat, wins=[])
            time.sleep(0.5)
            rows = s.sample(cat, wins=[])
        g = next(r for r in rows if p.pid in r["pids"])
        self.assertGreater(g["cpu"], 40)
        self.assertLess(g["cpu"], 160)
        self.assertEqual(g["memory"]["kind"], "pss")
        self.assertGreater(g["memory"]["value"], 0)

    def test_new_process_cpu_is_not_invented(self):
        s = procs.Sampler()
        cat = FakeCat()
        cat.records = []
        with mock.patch.object(packages, "owners", lambda paths, check=True: {}):
            rows = s.sample(cat, wins=[])
        self.assertTrue(all(r["cpu"] is None for r in rows))

    def test_other_users_memory_is_labelled_rss(self):
        s = procs.Sampler()
        cat = FakeCat()
        cat.records = []
        with mock.patch.object(packages, "owners", lambda paths, check=True: {}):
            rows = s.sample(cat, wins=[])
        self.assertTrue(any(r["memory"]["kind"] == "rss" for r in rows if not r["own"]))


# ---------------------------------------------------------------------- phase 4: pacman
class PacmanPlans(Fixture):
    def test_removes_exclusive_dep_keeps_shared(self):
        p = removal.plan(self.rec("appa"))
        self.assertEqual(p["blocked"], [])
        self.assertEqual(sorted(r["name"] for r in p["removes"]), ["appa", "onlya"])
        self.assertEqual([k["name"] for k in p["keeps"]], ["sharedlib"])
        self.assertIn("appb", p["keeps"][0]["why"])
        self.assertEqual(p["recover"], 2097152 + 3145728)

    def test_required_package_is_blocked_though_it_has_no_launcher(self):
        p = removal.plan(self.rec("noguitool"))
        self.assertTrue(p["blocked"])
        self.assertIn("needsit", " ".join(p["blocked"]))
        self.assertEqual(p["removes"], [])

    def test_no_launcher_is_not_removable_by_itself(self):
        a = self.rec("noguitool")
        for kind in ("graphical", "tool", "system"):
            a["kind"] = kind
            self.assertEqual(removal.plan(a)["fingerprint"], removal.plan(self.rec("noguitool"))["fingerprint"])

    def test_protected_blocks(self):
        add_pkg(self.db, "nvidia-utils")
        p = removal.plan(self.rec("nvidia-utils"))
        self.assertIn("nvidia-utils", p["protected"])
        self.assertTrue(p["blocked"])

    def test_holdpkg_blocks(self):
        add_pkg(self.db, "myheld")
        with mock.patch.object(packages, "hold_packages", lambda: {"myheld"}):
            self.assertIn("myheld", removal.plan(self.rec("myheld"))["protected"])

    def test_bad_names(self):
        for n in ("-Rdd", "--noconfirm", "a b", "a;rm", "$(x)", ""):
            r = catalog._blank("pacman:x", "x", "pacman")
            r.update(pkg=n, removable_via="pacman")
            p = removal.plan(r)
            self.assertTrue(p["blocked"], n)

    def test_plan_changes_nothing(self):
        before = sorted(packages.index())
        removal.plan(self.rec("appa"))
        self.assertEqual(before, sorted(packages.index()))


class PacmanExecute(Fixture):
    def go(self, rec, runner, **kw):
        return removal.execute(removal.plan(rec), rec, runner=runner, **kw)

    def test_success_exact_argv(self):
        rec = self.rec("appa")
        fr = FakeRunner(effect=lambda a: (remove_pkg(self.db, "appa"), remove_pkg(self.db, "onlya")))
        r = self.go(rec, fr)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(fr.calls, [["pkexec", "pacman", "-Rs", "--noconfirm", "--", "appa"]])

    def test_upgrade_between_plan_and_execute(self):
        rec = self.rec("appa")
        plan = removal.plan(rec)
        remove_pkg(self.db, "onlya")
        add_pkg(self.db, "onlya", ver="2.0-1", reason=1)
        fr = FakeRunner()
        r = removal.execute(plan, rec, runner=fr)
        self.assertEqual(r["status"], "changed")
        self.assertEqual(fr.calls, [])
        self.assertIn("plan", r)

    def test_new_dependent_between_plan_and_execute(self):
        rec = self.rec("appb")
        plan = removal.plan(rec)
        add_pkg(self.db, "dependsonb", depends=["appb"])
        fr = FakeRunner()
        self.assertEqual(removal.execute(plan, rec, runner=fr)["status"], "changed")
        self.assertEqual(fr.calls, [])

    def test_lock(self):
        rec = self.rec("appb")
        plan = removal.plan(rec)
        open(os.path.join(self.db, "db.lck"), "w").close()
        fr = FakeRunner()
        self.assertEqual(removal.execute(plan, rec, runner=fr)["status"], "locked")
        self.assertEqual(fr.calls, [])

    def test_cancel_and_denied(self):
        for rc, st in ((126, "cancelled"), (127, "denied")):
            self.assertEqual(self.go(self.rec("appb"), FakeRunner(rc=rc))["status"], st)

    def test_failure_is_reported(self):
        r = self.go(self.rec("appb"), FakeRunner(rc=1, out="error: something broke"))
        self.assertEqual(r["status"], "failed")
        self.assertIn("something broke", r["message"])

    def test_lock_race_during_run(self):
        r = self.go(self.rec("appb"), FakeRunner(rc=1, out="error: failed to init transaction (unable to lock database)"))
        self.assertEqual(r["status"], "locked")

    def test_exit_zero_is_not_proof(self):
        self.assertEqual(self.go(self.rec("appb"), FakeRunner(rc=0))["status"], "failed")

    def test_blocked_never_runs(self):
        rec = self.rec("noguitool")
        fr = FakeRunner()
        self.assertEqual(self.go(rec, fr)["status"], "blocked")
        self.assertEqual(fr.calls, [])

    def test_snapshot_runs_first(self):
        fr = FakeRunner(effect=lambda a: remove_pkg(self.db, "appb") if "pacman" in a else None)
        r = self.go(self.rec("appb"), fr, snapshot=True)
        self.assertEqual(r["status"], "ok")
        self.assertEqual([c[1] for c in fr.calls], ["timeshift", "pacman"])

    def test_snapshot_failure_stops_removal(self):
        fr = FakeRunner(rc=1, out="no space")
        r = self.go(self.rec("appb"), fr, snapshot=True)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(len(fr.calls), 1)

    def test_snapshot_cancel_stops_removal(self):
        fr = FakeRunner(rc=126)
        self.assertEqual(self.go(self.rec("appb"), fr, snapshot=True)["status"], "cancelled")
        self.assertEqual(len(fr.calls), 1)

    def test_unsupported(self):
        r = catalog._blank("other:x", "x", "npm")
        fr = FakeRunner()
        res = removal.execute(removal.plan(r), r, runner=fr)
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(fr.calls, [])

    def test_cache_refreshes_after_removal(self):
        rec = self.rec("appb")
        self.go(rec, FakeRunner(effect=lambda a: remove_pkg(self.db, "appb")))
        self.assertNotIn("appb", packages.index())


class SourceRules(unittest.TestCase):
    def test_forbidden_strings_absent(self):
        # sysadmin/cleanup.py is the one module that deletes (caches, on request); its own rules and
        # tests are in tests/test_cleanup.py, so only `rmtree(` is allowed there.
        roots = [os.path.join(HERE, "sysadmin"), os.path.join(HERE, "appman")]
        cleanup_py = os.path.join(HERE, "sysadmin", "cleanup.py")
        files = []
        for r in roots:
            if os.path.isfile(r):
                files.append(r)
            for d, _s, fs in os.walk(r):
                files += [os.path.join(d, f) for f in fs if f.endswith(".py")]
        bad = ('"-Rdd"', '"-Rc"', '"-Rsc"', '"-Rcs"', '"-d"', '"-dd"', '"--nodeps"', '"-Rn', "shell=True", '"rm"',
               "os.system(", "rmtree(", "os.remove(path", "--delete-data", '"--cascade"')
        for f in files:
            src = open(f).read()
            for b in bad:
                if f == cleanup_py and b == "rmtree(":
                    continue
                self.assertNotIn(b, src, f"{b} in {f}")


# ---------------------------------------------------------------------- phase 4: trash
class Trash(unittest.TestCase):
    def setUp(self):
        base = os.path.join(os.path.expanduser("~"), ".cache")
        self.home = tempfile.mkdtemp(dir=base, prefix="appman-test-")     # same filesystem as ~
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = mock.patch.dict(os.environ, {"SYSADMIN_HOME": self.home,
                                                "XDG_DATA_HOME": os.path.join(self.home, ".local/share")})
        self.env.start()
        self.addCleanup(self.env.stop)
        os.makedirs(os.path.join(self.home, ".config/demo"))
        self.path = os.path.join(self.home, ".config/demo")

    def test_refused_path_never_reaches_gio(self):
        fr = FakeRunner()
        r = removal.trash_paths(["/etc", self.home, "/home"], fr)
        self.assertEqual(fr.calls, [])
        self.assertTrue(all(not x["ok"] for x in r))

    def test_argv(self):
        fr = FakeRunner(effect=lambda a: os.rmdir(self.path))
        r = removal.trash_paths([self.path], fr)
        self.assertTrue(r[0]["ok"], r)
        self.assertEqual(fr.calls[0][1:], ["trash", "--", self.path])

    def test_failure_reported_and_others_continue(self):
        other = os.path.join(self.home, ".config/other")
        os.makedirs(other)
        fr = FakeRunner(rc=1, out="gio: boom")
        r = removal.trash_paths([self.path, other], fr)
        self.assertEqual(len(fr.calls), 2)
        self.assertIn("boom", r[0]["error"])

    def test_exit_zero_with_path_present_is_failure(self):
        self.assertFalse(removal.trash_paths([self.path], FakeRunner())[0]["ok"])

    def test_real_gio_trash_is_recoverable(self):
        r = removal.trash_paths([self.path], removal.Runner())
        self.assertTrue(r[0]["ok"], r)
        self.assertFalse(os.path.exists(self.path))
        tdir = os.path.join(self.home, ".local/share/Trash/files")
        self.assertIn("demo", os.listdir(tdir))


# ---------------------------------------------------------------------- phase 4: Flatpak
class FlatpakFixture(unittest.TestCase):
    """Real flatpak, real uninstalls, in a private FLATPAK_USER_DIR."""

    @classmethod
    def setUpClass(cls):
        if not FP.AVAILABLE or not shutil.which("flatpak"):
            raise unittest.SkipTest("flatpak unavailable")
        cls.dir = tempfile.mkdtemp(dir=_TMP)
        d = cls.dir

        def sh(*a):
            r = subprocess.run(a, capture_output=True, text=True, cwd=d)
            if r.returncode:
                raise unittest.SkipTest(f"fixture failed: {a}: {r.stderr[-200:]}")

        def rt(sub, name):
            os.makedirs(f"{d}/{sub}/files")
            os.makedirs(f"{d}/{sub}/usr")
            open(f"{d}/{sub}/usr/m", "w").write("x")
            open(f"{d}/{sub}/metadata", "w").write(f"[Runtime]\nname={name}\nruntime={name}/x86_64/1\nsdk={name}/x86_64/1\n")
            sh("flatpak", "build-export", "--runtime", "--disable-sandbox", "repo", sub, "1")

        def app(sub, name, runtime):
            os.makedirs(f"{d}/{sub}/files/bin")
            open(f"{d}/{sub}/files/bin/h", "w").write("#!/bin/sh\n")
            os.chmod(f"{d}/{sub}/files/bin/h", 0o755)
            open(f"{d}/{sub}/metadata", "w").write(
                f"[Application]\nname={name}\nruntime={runtime}/x86_64/1\nsdk={runtime}/x86_64/1\ncommand=h\n")
            sh("flatpak", "build-finish", "--command=h", sub)
            sh("flatpak", "build-export", "--disable-sandbox", "repo", sub, "stable")

        sh("ostree", "init", "--mode=archive", "--repo=repo")
        rt("rtA", "org.test.RtOnly")
        rt("rtS", "org.test.RtShared")
        sh("flatpak", "build-update-repo", "repo")
        sh("flatpak", "--user", "remote-add", "--no-gpg-verify", "fx", f"file://{d}/repo")
        sh("flatpak", "--user", "install", "-y", "--noninteractive", "fx", "runtime/org.test.RtOnly/x86_64/1",
           "runtime/org.test.RtShared/x86_64/1")
        app("a1", "org.test.Solo", "org.test.RtOnly")
        app("a2", "org.test.Pair1", "org.test.RtShared")
        app("a3", "org.test.Pair2", "org.test.RtShared")
        sh("flatpak", "build-update-repo", "repo")
        sh("flatpak", "--user", "install", "-y", "--noninteractive", "fx", "app/org.test.Solo/x86_64/stable",
           "app/org.test.Pair1/x86_64/stable", "app/org.test.Pair2/x86_64/stable")
        sh("flatpak", "--user", "pin", "--remove", "runtime/org.test.RtOnly/x86_64/1", "runtime/org.test.RtShared/x86_64/1")
        cls.sh = staticmethod(sh)

    def state(self):
        tree = subprocess.run(f"cd '{os.environ['FLATPAK_USER_DIR']}' && find . -type f -printf '%p %s %T@\\n' | sort | md5sum",
                              shell=True, capture_output=True, text=True).stdout   # test-only
        return tree, sorted(r["ref"] for r in FP.installed() if r["scope"] == "user")

    def rec(self, app):
        ref = f"app/{app}/x86_64/stable"
        info = next(f for f in FP.installed() if f["ref"] == ref and f["scope"] == "user")
        r = catalog._blank(f"flatpak:{app}", app, "flatpak")
        r.update(app_id=app, ref=ref, scope="user", removable_via="flatpak", runtime=info["runtime"], kind="graphical")
        return r

    def test_1_preview_changes_nothing(self):
        before = self.state()
        p = FP.preview_uninstall("app/org.test.Solo/x86_64/stable", "user")
        self.assertTrue(p["ok"], p)
        self.assertIn("app/org.test.Solo/x86_64/stable", p["refs"])
        self.assertEqual(before, self.state())

    def test_2_failing_ready_handler_still_aborts(self):
        before = self.state()
        with mock.patch.object(FP.Flatpak.Transaction, "get_operations", side_effect=RuntimeError("boom")):
            p = FP.preview_uninstall("app/org.test.Solo/x86_64/stable", "user")
        self.assertFalse(p["ok"])
        self.assertEqual(before, self.state())

    def test_3_would_be_unused_answers_the_hypothetical(self):
        self.assertEqual(FP.unused("user"), [])
        self.assertEqual(FP.would_be_unused(["app/org.test.Solo/x86_64/stable"], "user"),
                         ["runtime/org.test.RtOnly/x86_64/1"])
        self.assertEqual(FP.would_be_unused(["app/org.test.Pair1/x86_64/stable"], "user"), [])
        both = ["app/org.test.Pair1/x86_64/stable", "app/org.test.Pair2/x86_64/stable"]
        self.assertEqual(FP.would_be_unused(both, "user"), ["runtime/org.test.RtShared/x86_64/1"])
        self.assertEqual(FP.unused("user"), [], "the question must not change the answer")

    def test_4_plan_matches_reality(self):
        p = removal.plan(self.rec("org.test.Solo"))
        self.assertEqual(p["blocked"], [])
        self.assertEqual([u["name"] for u in p["unused_after"]], ["runtime/org.test.RtOnly/x86_64/1"])
        r = removal.execute(p, self.rec("org.test.Solo"), runner=removal.Runner())
        self.assertEqual(r["status"], "ok", r)
        left = self.state()[1]
        self.assertNotIn("app/org.test.Solo/x86_64/stable", left)
        self.assertIn("runtime/org.test.RtOnly/x86_64/1", left, "runtimes stay unless asked")
        self.assertEqual(FP.unused("user"), ["runtime/org.test.RtOnly/x86_64/1"], "prediction was right")
        self.sh("flatpak", "--user", "uninstall", "-y", "--noninteractive", "runtime/org.test.RtOnly/x86_64/1")

    def test_5_plan_changes_are_detected(self):
        rec = self.rec("org.test.Pair1")
        p = removal.plan(rec)
        self.assertEqual(p["unused_after"], [])
        self.sh("flatpak", "--user", "uninstall", "-y", "--noninteractive", "app/org.test.Pair2/x86_64/stable")
        fr = FakeRunner()
        r = removal.execute(p, rec, runner=fr)
        self.assertEqual(r["status"], "changed", "Pair1 now owns the runtime alone")
        self.assertEqual(fr.calls, [])

    def test_6_remove_unused_opt_in(self):
        rec = self.rec("org.test.Pair1")
        p = removal.plan(rec)
        self.assertEqual([u["name"] for u in p["unused_after"]], ["runtime/org.test.RtShared/x86_64/1"])
        r = removal.execute(p, rec, runner=removal.Runner(), remove_unused=True)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(self.state()[1], [])

    def test_7_system_install_untouched(self):
        self.assertTrue(any(f["scope"] == "system" for f in FP.installed()))


class FlatpakFailures(unittest.TestCase):
    def test_password_prompt_is_not_disabled(self):
        self.assertNotIn('--noninteractive"', open(removal.__file__).read())

    def rec(self):
        r = catalog._blank("flatpak:o.x.Y", "Y", "flatpak")
        r.update(app_id="o.x.Y", ref="app/o.x.Y/x86_64/stable", scope="user", removable_via="flatpak")
        return r

    def test_bad_ref(self):
        r = self.rec()
        r["ref"] = "--delete-data"
        self.assertTrue(removal.plan(r)["blocked"])

    def test_preview_failure_blocks(self):
        with mock.patch.object(FP, "preview_uninstall", lambda *a: {"ok": False, "refs": [], "error": "nope"}):
            self.assertTrue(removal.plan(self.rec())["blocked"])

    def test_nonzero_exit(self):
        p = {"ok": True, "refs": ["app/o.x.Y/x86_64/stable"], "error": ""}
        with mock.patch.object(FP, "preview_uninstall", lambda *a: p), mock.patch.object(FP, "installed", lambda: []), \
                mock.patch.object(FP, "would_be_unused", lambda *a: []):
            rec = self.rec()
            res = removal.execute(removal.plan(rec), rec, runner=FakeRunner(rc=1, out="error: authorization denied"))
        self.assertEqual(res["status"], "failed")
        self.assertIn("denied", res["message"])


# ---------------------------------------------------------------------- phase 5
AI_HEAD = b"\x7fELF\x02\x01\x01\0AI\x02" + b"\0" * 64


class OtherSources(Fixture):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp(dir=_TMP)
        self.e2 = mock.patch.dict(os.environ, {
            "SYSADMIN_HOME": self.home, "SYSADMIN_APP_DIRS": os.path.join(self.home, ".local/share/applications")})
        self.e2.start()
        self.addCleanup(self.e2.stop)
        os.makedirs(os.path.join(self.home, ".local/share/applications"))

    def write(self, rel, data=b"", mode=0o755):
        p = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        os.chmod(p, mode)
        return p

    def entry(self, name, execline, extra=""):
        self.write(f".local/share/applications/{name}.desktop",
                   f"[Desktop Entry]\nType=Application\nName={name}\nExec={execline}\n{extra}".encode(), 0o644)

    def build(self):
        with mock.patch.object(FP, "installed", lambda: []), mock.patch.object(others, "npm_globals", lambda: []):
            return catalog.build()

    def test_magic_decides_not_the_name(self):
        real = self.write("Applications/Thing-1.2.3-x86_64.AppImage", AI_HEAD)
        renamed = self.write("Applications/plainname", AI_HEAD)
        fake = self.write("Applications/Fake.AppImage", b"#!/bin/sh\n")
        elf = self.write("Applications/Other.AppImage", b"\x7fELF\x02\x01\x01\0\0\0" + b"\0" * 64)
        self.assertEqual(others.appimage_type(real), 2)
        self.assertEqual(others.appimage_type(renamed), 2)
        self.assertIsNone(others.appimage_type(fake))
        self.assertIsNone(others.appimage_type(elf))
        ids = {r["id"] for r in self.build().records if r["source"] == "appimage"}
        self.assertEqual(ids, {f"appimage:{os.path.realpath(real)}", f"appimage:{os.path.realpath(renamed)}"})

    def test_name_and_version_from_filename(self):
        self.assertEqual(others.appimage_name("/x/Foo_App-1.2.3-x86_64.AppImage"), ("Foo App", "1.2.3"))
        self.assertEqual(others.appimage_name("/x/thing.AppImage"), ("thing", None))

    def test_entry_merges_into_appimage(self):
        p = self.write("Applications/Thing-1.2.3.AppImage", AI_HEAD)
        self.entry("thing", p, "Icon=thing\nComment=Does things\n")
        cat = self.build()
        recs = [r for r in cat.records if r["source"] in ("appimage", "user")]
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["desc"], "Does things")

    def test_appimage_outside_usual_folders_found_through_entry(self):
        p = self.write("tools/deep/Thing.AppImage", AI_HEAD)
        self.entry("thing", p)
        self.assertEqual(len([r for r in self.build().records if r["source"] == "appimage"]), 1)

    def test_appimage_plan_and_trash(self):
        p = self.write(".local/bin/Thing.AppImage", AI_HEAD)
        self.entry("thing", p)
        cat = self.build()
        rec = next(r for r in cat.records if r["source"] == "appimage")
        plan = removal.plan(rec)
        self.assertEqual(plan["blocked"], [])
        self.assertEqual(plan["via"], "trash")
        self.assertEqual(len(plan["removes"]), 2, "the file and its launcher")

        def effect(a):
            os.remove(a[-1])
        fr = FakeRunner(effect=effect)
        res = removal.execute(plan, rec, runner=fr)
        self.assertEqual(res["status"], "ok", res)
        self.assertTrue(all(c[1] == "trash" for c in fr.calls))

    def test_replaced_file_blocks(self):
        p = self.write("Applications/Thing.AppImage", AI_HEAD)
        rec = next(r for r in self.build().records if r["source"] == "appimage")
        plan = removal.plan(rec)
        with open(p, "wb") as f:
            f.write(b"not an appimage any more")
        fr = FakeRunner()
        self.assertIn(removal.execute(plan, rec, runner=fr)["status"], ("changed", "blocked"))
        self.assertEqual(fr.calls, [])

    def test_stale_launcher(self):
        self.entry("gone", "/nonexistent/app")
        rec = next(r for r in self.build().records if r["id"] == "user:gone.desktop")
        self.assertIsNone(rec["removable_via"])
        self.assertTrue(rec["notes"])

    def test_wine_launcher_is_not_wine(self):
        wine = self.write("bin2/wine", b"#!/bin/sh\n")
        self.entry("Game", f'env WINEPREFIX=/x {wine} game.exe')
        self.assertTrue(any(r["id"] == "user:Game.desktop" for r in self.build().records))

    def test_hidden_entries_make_no_rows(self):
        self.entry("helper", "/nonexistent/x", "NoDisplay=true\n")
        self.assertFalse(any(r["id"] == "user:helper.desktop" for r in self.build().records))

    def test_other_sources_never_offer_removal(self):
        self.write(".local/share/uv/python/cpython-3.12.1-linux-x86_64-gnu/bin/python")
        self.write(".local/share/uv/tools/ruff/bin/ruff")
        self.write(".local/share/pipx/venvs/black/bin/black")
        self.write(".local/lib/python3.14/site-packages/requests-2.0.dist-info/METADATA")
        self.write(".cargo/bin/ripgrep")
        self.write(".cargo/bin/cargo")
        self.write("Unity/Hub/Editor/2023.1.0f1/Editor/Unity")
        self.write(".local/bin/mytool", b"#!/bin/sh\n")
        cat = self.build()
        rows = {r["id"]: r for r in cat.records if r["id"].startswith("other:")}
        names = " ".join(rows)
        for needle in ("uv-python", "uv-tool:ruff", "pipx:black", "pip:requests", "cargo:ripgrep", "unity:2023",
                       "mytool"):
            self.assertIn(needle, names)
        self.assertNotIn("cargo:cargo", names)
        for r in rows.values():
            self.assertIsNone(r["removable_via"], r["id"])
            self.assertTrue(r["guidance"], r["id"])
            p = removal.plan(r)
            self.assertFalse(p["supported"])
            fr = FakeRunner()
            self.assertEqual(removal.execute(p, r, runner=fr)["status"], "blocked")
            self.assertEqual(fr.calls, [])

    def test_a_failing_scanner_loses_only_itself(self):
        self.write(".cargo/bin/ripgrep")
        with mock.patch.object(others, "uv_pythons", side_effect=OSError("boom")):
            self.assertTrue(any("cargo:" in x["key"] for x in others.discover()))


class Aur(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=_TMP)
        self.env = mock.patch.dict(os.environ, {"SYSADMIN_CACHE_DIR": self.d})
        self.env.start()
        self.addCleanup(self.env.stop)

    def cat(self):
        class C:
            records = [dict(pkg="a", source="foreign", source_label="x", aur_verified=None),
                       dict(pkg="b", source="foreign", source_label="x", aur_verified=None)]
        return C()

    def test_only_positive_answers_become_aur(self):
        body = json.dumps({"type": "multiinfo", "results": [{"Name": "a", "Version": "1"}]}).encode()
        res, err = aur.lookup(["a", "b"], fetch=lambda u: body)
        self.assertIsNone(err)
        c = self.cat()
        aur.apply(c, res)
        self.assertEqual([r["source"] for r in c.records], ["aur", "foreign"])
        self.assertEqual(c.records[1]["source_label"], "Foreign (not in AUR)")

    def test_failure_changes_nothing(self):
        def boom(_u):
            raise OSError("no network")
        res, err = aur.lookup(["a"], fetch=boom)
        self.assertEqual(res, {})
        self.assertIn("no network", err)
        c = self.cat()
        aur.apply(c, res)
        self.assertEqual(c.records[0]["source"], "foreign")

    def test_results_persist(self):
        aur.lookup(["a"], fetch=lambda u: b'{"type":"multiinfo","results":[{"Name":"a"}]}')
        self.assertTrue(aur.load()["a"]["found"])

    def test_discovery_never_touches_the_network(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used")):
            catalog.build()


if __name__ == "__main__":
    unittest.main()
