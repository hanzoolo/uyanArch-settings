#!/usr/bin/env python3
"""Apps › Autostart, System › About / Date & time helpers and the ClockFormat backend
(2026-12-13). Pure Python on fixtures and sandbox copies; no real file is written:

  python3 tests/test_apps_system.py        (from ~/.config/controlpanel)
"""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="cp-apps-system-")
import backends as B  # noqa: E402

B.BACKUP_ROOT = os.path.join(TMP, "backups")
import pages_apps as A  # noqa: E402
import pages_system as Y  # noqa: E402

REAL = [os.path.expanduser(p) for p in ("~/.config/hypr/hyprland.conf",
                                        "~/.config/waybar/scripts/phrase.sh",
                                        "~/.config/hypr/hyprlock.conf")]
MD5 = {p: hashlib.md5(open(p, "rb").read()).hexdigest() for p in REAL if os.path.exists(p)}

HYPR = """# --- autostart ---
exec-once = waybar
# exec-once = old-thing --mine        (commented out by hand: never touched)
exec-once = ~/.config/waybar/scripts/autohide.sh
  exec-once = ~/.config/taskbar/dashboard --autostart
exec-once = foo-daemon --flag
# [off: Settings] exec-once = bar-daemon
exec-once = sh -c 'pkill -f "^wl-paste --watch cliphist" ; exec wl-paste --watch cliphist store'
"""


def sandbox(name, text):
    p = os.path.join(TMP, name)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)
    return p


class Hyprland(unittest.TestCase):
    def test_classify(self):
        e = {x["cmd"]: x for x in A.hypr_entries(HYPR)}
        self.assertNotIn("old-thing --mine", " ".join(e), "a line you commented out is not listed")
        self.assertEqual(e["waybar"]["kind"], "core")
        self.assertEqual(e["~/.config/waybar/scripts/autohide.sh"]["kind"], "managed",
                         "a script under waybar/ is not Waybar itself")
        self.assertEqual(e["~/.config/taskbar/dashboard --autostart"]["target"],
                         ("find", "dash_autostart"))
        self.assertEqual((e["foo-daemon --flag"]["kind"], e["foo-daemon --flag"]["on"]), ("free", True))
        self.assertEqual((e["bar-daemon"]["kind"], e["bar-daemon"]["on"]), ("free", False))
        cl = next(x for x in e.values() if "cliphist" in x["cmd"])
        self.assertEqual(cl["kind"], "core")

    def test_switch_round_trip(self):
        p = sandbox("hyprland.conf", HYPR)
        A.hypr_set(p, "foo-daemon --flag", False)
        t = open(p).read()
        self.assertIn("# [off: Settings] exec-once = foo-daemon --flag", t)
        A.hypr_set(p, "foo-daemon --flag", True)
        A.hypr_set(p, "bar-daemon", True)
        A.hypr_set(p, "bar-daemon", False)
        self.assertEqual(open(p).read(), HYPR, "off then on gives the file back byte for byte")
        A.hypr_set(p, "~/.config/taskbar/dashboard --autostart", False)   # indent kept
        self.assertIn("  # [off: Settings] exec-once = ~/.config/taskbar/dashboard", open(p).read())

    def test_core_refused(self):
        p = sandbox("hyprland2.conf", HYPR)
        with self.assertRaises(B.ConfigError):
            A.hypr_set(p, "waybar", False)
        self.assertEqual(open(p).read(), HYPR)

    def test_real_file_reads(self):
        e = A.hypr_entries(B._read(os.path.expanduser("~/.config/hypr/hyprland.conf")))
        names = {x["name"] for x in e}
        self.assertIn("Waybar (the bar)", names)
        self.assertNotIn("Waybar (the bar)",
                         {x["name"] for x in e if "scripts/" in x["cmd"]}, "substring trap")


class Xdg(unittest.TestCase):
    def setUp(self):
        self.user = os.path.join(TMP, f"auto-user-{self.id()}")
        self.sys = os.path.join(TMP, f"auto-sys-{self.id()}")
        os.makedirs(self.user)
        os.makedirs(self.sys)

        def w(d, f, body):
            with open(os.path.join(d, f), "w") as fh:
                fh.write("[Desktop Entry]\nType=Application\n" + body)
        w(self.sys, "applet.desktop", "Name=Applet\nExec=applet\n")
        w(self.sys, "gnomeonly.desktop", "Name=G\nExec=g\nOnlyShowIn=GNOME;\n")
        w(self.sys, "notkde.desktop", "Name=N\nExec=n\nNotShowIn=KDE;GNOME;\n")
        w(self.sys, "skip.desktop", "Name=S\nExec=s\nX-systemd-skip=true\n")
        w(self.sys, "missing.desktop", "Name=M\nExec=m\nTryExec=surely-not-installed-xyz\n")
        w(self.sys, "phase.desktop", "Name=P\nExec=p\nX-GNOME-Autostart-Phase=Application\n")
        w(self.sys, "at-spi-dbus-bus.desktop", "Name=AT\nExec=at\n")
        w(self.user, "mine.desktop", "Name=Mine\nExec=mine\n\n[Desktop Action x]\nName=X\n")

    def entries(self):
        return {e["file"]: e for e in A.xdg_entries(self.user, [self.sys], which=shutil.which)}

    def test_filter_like_the_generator(self):
        e = self.entries()
        self.assertEqual(set(e), {"applet.desktop", "notkde.desktop", "phase.desktop",
                                  "mine.desktop", "at-spi-dbus-bus.desktop"})
        self.assertTrue(e["at-spi-dbus-bus.desktop"]["locked"])

    def test_system_entry_off_and_on(self):
        e = self.entries()["applet.desktop"]
        A.xdg_set(e, self.user, False)
        copy = os.path.join(self.user, "applet.desktop")
        self.assertIn("Hidden=true", open(copy).read())
        self.assertFalse(self.entries()["applet.desktop"]["on"])
        self.assertTrue(open(os.path.join(self.sys, "applet.desktop")).read().find("Hidden") < 0,
                        "the system file is never written")
        A.xdg_set(self.entries()["applet.desktop"], self.user, True)
        self.assertIn("Hidden=false", open(copy).read())
        self.assertTrue(self.entries()["applet.desktop"]["on"])

    def test_system_entry_off_in_its_own_file_can_be_switched_on(self):
        with open(os.path.join(self.sys, "off.desktop"), "w") as fh:
            fh.write("[Desktop Entry]\nType=Application\nName=O\nExec=o\n"
                     "X-GNOME-Autostart-enabled=false\n")
        e = self.entries()["off.desktop"]
        self.assertFalse(e["on"])
        self.assertEqual(A.xdg_set(e, self.user, True), os.path.join(self.user, "off.desktop"))
        t = open(os.path.join(self.user, "off.desktop")).read()
        self.assertIn("X-GNOME-Autostart-enabled=true", t)
        self.assertIn("Hidden=false", t)
        self.assertTrue(self.entries()["off.desktop"]["on"])
        self.assertIn("enabled=false", open(os.path.join(self.sys, "off.desktop")).read(),
                      "the system file is never written")

    def test_user_entry_key_goes_in_its_group(self):
        A.xdg_set(self.entries()["mine.desktop"], self.user, False)
        t = open(os.path.join(self.user, "mine.desktop")).read()
        self.assertLess(t.index("Hidden=true"), t.index("[Desktop Action x]"))

    def test_locked_refused(self):
        with self.assertRaises(B.ConfigError):
            A.xdg_set(self.entries()["at-spi-dbus-bus.desktop"], self.user, False)


class Units(unittest.TestCase):
    def test_list_and_flip(self):
        d = os.path.join(TMP, "units")
        os.makedirs(d, exist_ok=True)
        for f in ("a.service", "b.timer", "static.service", "hyprland-session.service"):
            with open(os.path.join(d, f), "w") as fh:
                fh.write("[Unit]\nDescription=Thing %s\n" % f)
        os.symlink("/dev/null", os.path.join(d, "masked.service"))
        state = {"a.service": "enabled", "b.timer": "disabled", "static.service": "static",
                 "hyprland-session.service": "enabled", "masked.service": "masked"}
        calls = []

        def fake(*args):
            calls.append(args)
            if args[0] == "is-enabled":
                return 0, state[args[1]] + "\n", ""
            return 0, "", ""
        e = {x["unit"]: x for x in A.unit_entries(d, fake)}
        self.assertEqual(set(e), {"a.service", "b.timer", "hyprland-session.service"})
        self.assertEqual(e["a.service"]["desc"], "Thing a.service")
        self.assertTrue(e["hyprland-session.service"]["locked"])
        A.unit_set("b.timer", True, fake)
        self.assertIn(("enable", "b.timer"), calls)
        with self.assertRaises(B.ConfigError):
            A.unit_set("hyprland-session.service", False, fake)


class Clock(unittest.TestCase):
    def test_round_trip_on_copies(self):
        wb = os.path.join(TMP, "phrase.sh")
        lk = os.path.join(TMP, "hyprlock.conf")
        shutil.copy(REAL[1], wb)
        shutil.copy(REAL[2], lk)
        o1, o2 = open(wb).read(), open(lk).read()
        c = B.ClockFormat(wb, lk)
        before = c.get()
        c.set("true")
        self.assertEqual(c.get(), "true")
        self.assertIn("printf -v ttime '%(%H:%M)T'", open(wb).read())
        self.assertRegex(open(lk).read(), r"(?m)^\s*text\s*=\s*\$TIME\s*$")
        c.set(before)
        self.assertEqual((open(wb).read(), open(lk).read()), (o1, o2), "byte-identical")

    def test_missing_clock_refused(self):
        wb = sandbox("nofmt.sh", "printf -v tdate '%(%a)T' -1\n")
        lk = sandbox("lock.conf", "label {\n    text = $TIME12\n}\n")
        with self.assertRaises(B.ConfigError):
            B.ClockFormat(wb, lk).get()
        with self.assertRaises(B.ConfigError):
            B.ClockFormat(wb, lk).set("true")
        self.assertIn("$TIME12", open(lk).read(), "nothing written when one file has no clock")


class About(unittest.TestCase):
    def test_parsers(self):
        cpuinfo = ("processor\t: 0\nmodel name\t: Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz\n"
                   "physical id\t: 0\ncpu cores\t: 6\n\nprocessor\t: 1\nmodel name\t: x\n"
                   "physical id\t: 0\ncpu cores\t: 6\n")
        self.assertEqual(Y.cpu_info(cpuinfo), ("Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz", 2, 6))
        lspci = ('00:02.0 "VGA compatible controller" "Intel Corporation" "UHD 630" -p00 "Acer" "x"\n'
                 '00:1f.3 "Audio device" "Intel Corporation" "Cannon Lake" "Acer" "y"\n'
                 '01:00.0 "3D controller" "NVIDIA Corporation" "TU117M" -ra1 "Acer" "z"\n')
        self.assertEqual(Y.gpus(lspci), ["Intel UHD 630", "NVIDIA TU117M"])
        self.assertEqual(Y.nvidia_driver("NVRM version: NVIDIA UNIX Open Kernel Module for x86_64  "
                                         "620.73.04  Release Build"), "620.73.04")
        lsblk = ('{"blockdevices":[{"name":"sda","size":"238G","model":"SSD ","type":"disk",'
                 '"tran":"sata","children":[{"name":"sda2","size":"234G","fstype":"ext4",'
                 '"mountpoints":["/"]},{"name":"sda3","size":"4G","fstype":"swap",'
                 '"mountpoints":[null]}]},{"name":"loop0","type":"loop"}]}')
        d = Y.disks(lsblk)
        self.assertEqual(d, [("sda", "238G", "SSD", "SATA",
                              [("sda2", "234G", "ext4", ["/"]), ("sda3", "4G", "swap", [])])])
        self.assertEqual(Y.disks("not json"), [])

    def test_about_runs_and_copies_as_text(self):
        data = Y.about()
        text = Y.about_text(data)
        for want in ("## Device", "CPU:", "Kernel:", os.uname().release):
            self.assertIn(want, text)


class RealFilesUntouched(unittest.TestCase):
    def test_md5(self):
        for p, m in MD5.items():
            self.assertEqual(hashlib.md5(open(p, "rb").read()).hexdigest(), m, p)


if __name__ == "__main__":
    unittest.main(verbosity=1)
