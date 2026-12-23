#!/usr/bin/env python3
"""Storage & cleanup backend tests. Run from ~/.config/controlpanel:

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_cleanup -v

Safe by construction: SYSADMIN_HOME points the whole layer at a temp home (it replaces $HOME and
every XDG variable, so the real XDG_CACHE_HOME is never used), commands go to a fake Runner, and a
guard checks that the real cache folders this suite mirrors were not touched.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
_TMP = tempfile.mkdtemp(prefix="cleanup-test-")
os.environ["SYSADMIN_CACHE_DIR"] = os.path.join(_TMP, "ducache")

from sysadmin import cleanup as C  # noqa: E402
from sysadmin.apps import storage  # noqa: E402

REAL = os.path.expanduser("~")
GUARDED = [os.path.join(REAL, ".cache", d) for d in ("yay", "floorp", "thumbnails")] + \
          [os.path.join(REAL, ".gradle", "caches"), os.path.join(REAL, ".gradle", "wrapper", "dists")]


def _snap():
    out = {}
    for p in GUARDED:
        try:
            out[p] = (os.stat(p).st_mtime_ns, sorted(os.listdir(p)))
        except OSError:
            out[p] = None
    return out


_BEFORE = _snap()


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)
    assert _snap() == _BEFORE, "the real cache folders changed during the cleanup tests"


def write(path, n=10000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * n)


class FakeRunner:
    def __init__(self, rc=0):
        self.calls, self.rc = [], rc

    def run(self, argv, timeout=900):
        self.calls.append(argv)
        return self.rc, "", "" if self.rc == 0 else "failed"


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir=_TMP)
        self.env = mock.patch.dict(os.environ, {"SYSADMIN_HOME": self.home})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.cache = os.path.join(self.home, ".cache")
        self.outside = os.path.join(self.home, "precious")
        write(os.path.join(self.outside, "keep.txt"))
        storage.forget_measurements()
        # nothing is "running" unless a test says so
        p = mock.patch.object(C, "_running", return_value=[])
        p.start()
        self.addCleanup(p.stop)

    def test_roots_follow_the_sandbox(self):
        self.assertEqual(C.cache_root(), self.cache)
        self.assertEqual(C.gradle_root(), os.path.join(self.home, ".gradle"))
        self.assertNotEqual(C.cache_root(), os.path.join(REAL, ".cache"))

    def test_contents_removed_dir_kept(self):
        write(os.path.join(self.cache, "yay", "pkg1", "a.tar"))
        write(os.path.join(self.cache, "yay", "b.log"))
        res = C.clear("yay", FakeRunner())
        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.isdir(os.path.join(self.cache, "yay")))
        self.assertEqual(os.listdir(os.path.join(self.cache, "yay")), [])
        self.assertGreater(res["freed"], 0)

    def test_symlink_is_unlinked_not_followed(self):
        os.makedirs(os.path.join(self.cache, "yay"))
        os.symlink(self.outside, os.path.join(self.cache, "yay", "link"))
        res = C.clear("yay", FakeRunner())
        self.assertTrue(res["ok"], res)
        self.assertFalse(os.path.lexists(os.path.join(self.cache, "yay", "link")))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "keep.txt")))

    def test_symlinked_cache_dir_refused(self):
        os.makedirs(self.cache)
        os.symlink(self.outside, os.path.join(self.cache, "yay"))
        res = C.clear("yay", FakeRunner())
        self.assertFalse(res["ok"])
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "keep.txt")))

    def test_safe_target_rules(self):
        os.makedirs(os.path.join(self.cache, "x"))
        os.makedirs(os.path.join(self.cache, "controlpanel"))
        os.makedirs(os.path.join(self.home, ".gradle", "caches", "modules-2"))
        os.makedirs(os.path.join(self.home, ".gradle", "jdks", "j"))
        self.assertTrue(C.safe_target(os.path.join(self.cache, "x"))[0])
        for bad in (self.cache, self.home, self.outside, os.path.join(self.cache, "controlpanel"),
                    os.path.join(self.home, ".gradle", "caches", "modules-2"),
                    os.path.join(self.home, ".gradle", "jdks", "j"), "relative/path",
                    os.path.join(self.cache, "x", "..", "..", "precious")):
            self.assertFalse(C.safe_target(bad)[0], bad)

    def test_studio_only_named_subdirs(self):
        base = os.path.join(self.cache, "Google", "AndroidStudio2026.1.1")
        for d in ("index", "caches", "log", "plugins"):
            write(os.path.join(base, d, "f"))
        self.assertTrue(C.clear("studio", FakeRunner())["ok"])
        self.assertEqual(sorted(os.listdir(base)), ["plugins"])

    def test_gradle_keeps_versions_projects_use(self):
        g = os.path.join(self.home, ".gradle")
        for v in ("8.0.1", "9.1.0", "9.7.1"):
            write(os.path.join(g, "caches", v, "f"))
            write(os.path.join(g, "wrapper", "dists", f"gradle-{v}-bin", "z"))
        write(os.path.join(g, "caches", "modules-2", "lib.jar"))
        prop = os.path.join(self.home, "development", "app", "android", "gradle", "wrapper",
                            "gradle-wrapper.properties")
        os.makedirs(os.path.dirname(prop))
        with open(prop, "w") as f:
            f.write("distributionUrl=https\\://services.gradle.org/distributions/gradle-9.1.0-all.zip\n")
        prop2 = os.path.join(self.home, "AndroidStudioProjects", "p", "gradle", "wrapper",
                             "gradle-wrapper.properties")
        os.makedirs(os.path.dirname(prop2))
        with open(prop2, "w") as f:
            f.write("distributionUrl=https\\://services.gradle.org/distributions/gradle-9.7.1-bin.zip\n")
        self.assertEqual(C.gradle_versions_in_use(), {"9.1.0", "9.7.1"})
        self.assertTrue(C.clear("gradle_unused", FakeRunner())["ok"])
        self.assertEqual(sorted(os.listdir(os.path.join(g, "caches"))), ["9.1.0", "9.7.1", "modules-2"])
        self.assertEqual(sorted(os.listdir(os.path.join(g, "wrapper", "dists"))),
                         ["gradle-9.1.0-bin", "gradle-9.7.1-bin"])
        self.assertTrue(C.clear("gradle_build", FakeRunner())["ok"])
        self.assertEqual(os.listdir(os.path.join(g, "caches")), ["modules-2"])
        self.assertTrue(os.path.isfile(os.path.join(g, "caches", "modules-2", "lib.jar")))

    def test_busy_blocks(self):
        write(os.path.join(self.cache, "floorp", "p", "cache2", "x"))
        with mock.patch.object(C, "_running", return_value=[("/usr/lib/floorp/floorp", "floorp")]):
            self.assertEqual(C.measure(C.BY_ID["floorp"])["busy"], "Floorp")
            res = C.clear("floorp", FakeRunner())
        self.assertFalse(res["ok"])
        self.assertIn("close Floorp first", res["errors"][0])
        self.assertTrue(os.path.isfile(os.path.join(self.cache, "floorp", "p", "cache2", "x")))

    def test_gradle_daemon_found_by_cmdline(self):
        running = [("/usr/lib/jvm/java-21/bin/java", "java -cp x org.gradle.launcher.daemon.bootstrap.GradleDaemon")]
        self.assertEqual(C.busy(C.BY_ID["gradle_build"], running), "a Gradle daemon")

    def test_commands_go_through_runner(self):
        fr = FakeRunner()
        with mock.patch.object(C, "_run_cmd", return_value=(0, "==> finished dry run: 0 candidates", "")):
            res = C.clear("pacman_k2", fr)
        self.assertEqual(fr.calls, [["pkexec", "paccache", "-rk2"]])
        self.assertTrue(res["ok"])

    def test_pkexec_cancel(self):
        with mock.patch.object(C, "_run_cmd", return_value=(0, "", "")):
            res = C.clear("journal", FakeRunner(rc=126))
        self.assertTrue(res["cancelled"])

    def test_missing_dirs_not_available(self):
        m = C.measure(C.BY_ID["electron"])
        self.assertFalse(m["available"])

    def test_dry_run_cached_until_fresh(self):
        C._dry_mem.clear()
        calls = []

        def fake(argv, timeout=30):
            calls.append(argv)
            return 0, "finished dry run: 3 candidates (disk space saved: 2.00 MiB)", ""
        with mock.patch.object(C, "_run_cmd", fake):
            a = C.measure(C.BY_ID["pacman_k2"])["bytes"]
            b = C.measure(C.BY_ID["pacman_k2"])["bytes"]
            C.measure(C.BY_ID["pacman_k2"], fresh=True)
        self.assertEqual(a, b)
        self.assertEqual(a, 2 * 2**20)
        self.assertEqual(len(calls), 2)          # second read came from the cache, fresh bypassed it
        C._dry_mem.clear()

    def test_chrome_has_busy_hint(self):
        self.assertIn("ai-bridge", C.BY_ID["chrome"]["busy_hint"])

    def test_paccache_parse(self):
        self.assertEqual(C._paccache_bytes("finished dry run: 119 candidates (disk space saved: 1.64 GiB)"),
                         int(1.64 * 2**30))
        self.assertEqual(C._paccache_bytes("==> no candidate packages found for pruning"), 0)

    def test_every_item_is_well_formed(self):
        tiers = {t for t, _ in C.TIERS}
        for it in C.ITEMS:
            self.assertIn(it["tier"], tiers)
            for k in ("id", "title", "what", "after", "kind"):
                self.assertTrue(it.get(k), (it["id"], k))
            if it["kind"] == "cmd":
                self.assertIsInstance(it["argv"], list)


if __name__ == "__main__":
    unittest.main()
