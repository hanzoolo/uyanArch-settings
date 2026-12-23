#!/usr/bin/env python3
"""Refresh-rate tests: the panel's parser and the hypr monitor scripts it drives.
Run from ~/.config/controlpanel:

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_refresh -v

Safe by construction: the scripts run with HOME pointing at a temp dir and a stub `hyprctl`
(fed fixture JSON) first on PATH, with `pkill` / `notify-send` stubbed, so no real monitor,
Waybar or state file is touched.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)

import pages_display as PD  # noqa: E402

SCRIPTS = os.path.join(os.path.expanduser("~"), ".config", "hypr", "scripts", "monitors")


def mon(name, desc, rates, cur, x=0, focused=False, transform=0, mirror="none", w=1920, h=1080):
    return {"name": name, "description": desc, "width": w, "height": h, "refreshRate": cur,
            "x": x, "y": 0, "scale": 1, "transform": transform, "focused": focused,
            "mirrorOf": mirror, "availableModes": [f"1920x1080@{r}Hz" for r in rates] + ["1280x720@60.00Hz"]}


INTERNAL = mon("eDP-1", "LG Display 0x061E", ["144.00", "60.00"], 60.003)
EXTERNAL = mon("HDMI-A-1", "Media4 Inc N2455 Pro 0000000000000",
               ["60.00", "100.00", "75.00", "50.00", "59.94"], 60.0, x=1920, focused=True)


class Parse(unittest.TestCase):
    def test_parse(self):
        text = json.dumps([{"name": "HDMI-A-1", "description": "Media4 Inc N2455 Pro 0000000000000",
                            "current": 60, "mirror": False, "rates": [100, 50, 60, 60, 75]}])
        (m,) = PD.parse_monitors(text)
        self.assertEqual(m["rates"], [50, 60, 75, 100])     # sorted, de-duplicated
        self.assertEqual(m["desc"], "Media4 Inc N2455 Pro")  # serial-number tail dropped
        self.assertFalse(m["mirror"])

    def test_parse_keeps_short_hex_ids(self):
        (m,) = PD.parse_monitors(json.dumps([{"name": "eDP-1", "description": "LG Display 0x061E",
                                              "current": 60, "rates": [60, 144]}]))
        self.assertEqual(m["desc"], "LG Display 0x061E")

    def test_parse_rejects_garbage(self):
        for bad in ("", "not json", '{"a": 1}', '[{"name": "x"}]', '[{"name":"x","current":"fast"}]'):
            with self.assertRaises(ValueError, msg=bad):
                PD.parse_monitors(bad)

    def test_title(self):
        self.assertEqual(PD.title_for("eDP-1"), "Laptop screen (eDP-1)")
        self.assertEqual(PD.title_for("HDMI-A-1"), "External screen (HDMI-A-1)")


class Scripts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="refresh-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.home)
        os.makedirs(self.bin)
        self.log = os.path.join(self.tmp, "log")
        open(self.log, "w").close()
        self.state = os.path.join(self.home, ".local", "state", "hypr-monitors")
        self.layers = os.path.join(self.state, "layers")
        self.set_monitors([INTERNAL, EXTERNAL])
        stub = (f'#!/usr/bin/env bash\ncase "$1" in\n'
                f'  monitors) if [[ "$2" == all ]]; then cat "{self.tmp}/all.json"; '
                f'else jq "map(select(.disabled != true))" "{self.tmp}/all.json"; fi ;;\n'
                f'  keyword) echo "keyword $2 $3" >> "{self.log}" ;;\n'
                f'  reload) echo reload >> "{self.log}" ;;\n'
                f'  *) echo "UNEXPECTED hyprctl $*" >> "{self.log}" ;;\nesac\n')
        self._exe("hyprctl", stub)
        self._exe("pkill", "#!/bin/sh\nexit 0\n")
        self._exe("notify-send", "#!/bin/sh\nexit 0\n")

    def _exe(self, name, body):
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write(body)
        os.chmod(p, 0o755)

    def set_monitors(self, mons):
        with open(os.path.join(self.tmp, "all.json"), "w") as f:
            json.dump(mons, f)

    def run_script(self, *args):
        env = dict(os.environ, HOME=self.home, PATH=self.bin + os.pathsep + os.environ["PATH"])
        return subprocess.run([os.path.join(SCRIPTS, args[0]), *args[1:]], env=env,
                              capture_output=True, text=True, timeout=20)

    def logged(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def file(self, rel):
        with open(os.path.join(self.state, rel)) as f:
            return f.read()

    def monitor_lines(self, rel):
        return [ln for ln in self.file(rel).splitlines() if ln.startswith("monitor=")]

    def write_rates(self, text):
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "rates"), "w") as f:
            f.write(text)

    # -- monitor-rate -------------------------------------------------------------------------
    def test_list(self):
        r = self.run_script("monitor-rate", "--list")
        self.assertEqual(r.returncode, 0, r.stderr)
        mons = PD.parse_monitors(r.stdout)
        self.assertEqual([m["name"] for m in mons], ["eDP-1", "HDMI-A-1"])
        self.assertEqual(mons[0]["rates"], [60, 144])
        self.assertEqual(mons[1]["rates"], [50, 60, 75, 100])   # 59.94 folds into 60
        self.assertEqual(mons[0]["current"], 60)

    def test_set_unfocused_monitor(self):
        r = self.run_script("monitor-rate", "--monitor", "eDP-1", "144")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.logged(), ["keyword monitor eDP-1,1920x1080@144,0x0,1"])
        self.assertEqual(self.file("rates").strip(), "eDP-1=144")
        self.assertEqual(self.monitor_lines("layers/15-overrides.conf"),
                         ["monitor=eDP-1,1920x1080@144,0x0,1"])

    def test_try_changes_live_only(self):
        r = self.run_script("monitor-rate", "--try", "--monitor", "eDP-1", "144")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.logged(), ["keyword monitor eDP-1,1920x1080@144,0x0,1"])
        self.assertFalse(os.path.exists(os.path.join(self.state, "rates")))
        self.assertFalse(os.path.exists(os.path.join(self.layers, "15-overrides.conf")))
        r = self.run_script("monitor-rate", "--monitor", "eDP-1", "--try", "100")   # still validated
        self.assertEqual(r.returncode, 1)

    def test_try_does_not_patch_mirror_layer(self):
        self.write_rates("eDP-1=144\n")
        self.run_script("monitor-mirror", "on")
        self.run_script("monitor-rate", "--try", "--monitor", "eDP-1", "60")
        self.assertEqual(self.monitor_lines("layers/25-mirror.conf")[0], "monitor=eDP-1,1920x1080@144,0x0,1")

    def test_two_monitors_keep_separate_rates(self):
        self.run_script("monitor-rate", "--monitor", "eDP-1", "144")
        self.run_script("monitor-rate", "--monitor", "HDMI-A-1", "75")
        self.assertEqual(sorted(self.file("rates").split()), ["HDMI-A-1=75", "eDP-1=144"])
        self.run_script("monitor-rate", "--monitor", "eDP-1", "60")      # replaces, not appends
        self.assertEqual(sorted(self.file("rates").split()), ["HDMI-A-1=75", "eDP-1=60"])

    def test_rejects_bad_requests_without_side_effects(self):
        cases = [("--monitor", "eDP-1", "100"), ("--monitor", "eDP-1", "abc"),
                 ("--monitor", "eDP-1", "6 0"), ("--monitor", "eDP-1", "-5"),
                 ("--monitor", "nope", "60"), ("--monitor",)]
        for args in cases:
            r = self.run_script("monitor-rate", *args)
            self.assertEqual(r.returncode, 1, args)
            self.assertTrue(r.stderr.startswith("monitor-rate:"), (args, r.stderr))
        self.assertEqual(self.logged(), [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "rates")))

    def test_focused_cycling_unchanged(self):
        self.run_script("monitor-rate")                      # focused = HDMI @60 -> next is 75
        self.run_script("monitor-rate", "--reverse")         # -> 50
        self.run_script("monitor-rate", "100")               # direct, no --monitor
        self.assertEqual(self.logged(), ["keyword monitor HDMI-A-1,1920x1080@75,1920x0,1",
                                         "keyword monitor HDMI-A-1,1920x1080@50,1920x0,1",
                                         "keyword monitor HDMI-A-1,1920x1080@100,1920x0,1"])

    def test_rotated_monitor_keeps_transform(self):
        rot = copy.deepcopy(INTERNAL)
        rot.update(transform=1, width=1080, height=1920)
        self.set_monitors([rot])
        r = self.run_script("monitor-rate", "--monitor", "eDP-1", "144")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.logged(), ["keyword monitor eDP-1,1920x1080@144,0x0,1,transform,1"])

    def test_mirrored_monitor_refused(self):
        ext = copy.deepcopy(EXTERNAL)
        ext["mirrorOf"] = "eDP-1"
        self.set_monitors([INTERNAL, ext])
        r = self.run_script("monitor-rate", "--monitor", "HDMI-A-1", "75")
        self.assertEqual(r.returncode, 1)
        self.assertIn("mirroring", r.stderr)
        self.assertEqual(self.logged(), [])
        (_, e) = PD.parse_monitors(self.run_script("monitor-rate", "--list").stdout)
        self.assertTrue(e["mirror"])

    # -- profile / mirror persistence ---------------------------------------------------------
    def test_profile_uses_saved_rates_and_survives_reapply(self):
        self.write_rates("eDP-1=144\nHDMI-A-1=75\n")
        want = ["monitor=eDP-1,1920x1080@144,0x0,1", "monitor=HDMI-A-1,1920x1080@75,1920x0,1"]
        self.run_script("monitor-profile", "extend-right")
        self.assertEqual(self.monitor_lines("layers/10-profile.conf"), want)
        self.run_script("monitor-profile", "reapply")                # what a hotplug triggers
        self.assertEqual(self.monitor_lines("layers/10-profile.conf"), want)
        self.assertEqual(sorted(self.file("rates").split()), ["HDMI-A-1=75", "eDP-1=144"])

    def test_other_profiles_use_saved_rates(self):
        self.write_rates("eDP-1=144\nHDMI-A-1=75\n")
        self.run_script("monitor-profile", "external")
        self.assertEqual(self.monitor_lines("layers/10-profile.conf"),
                         ["monitor=eDP-1,disable", "monitor=HDMI-A-1,1920x1080@75,0x0,1"])
        self.run_script("monitor-profile", "laptop")
        self.assertEqual(self.monitor_lines("layers/10-profile.conf"),
                         ["monitor=eDP-1,1920x1080@144,0x0,1", "monitor=HDMI-A-1,disable"])

    def test_default_when_nothing_saved_stale_or_garbled(self):
        for text in (None, "eDP-1=240\n", "garbage\neDP-1=\n=60\n", "eDP-1=14x\n", "eDP-1=1e2\n"):
            if text is not None:
                self.write_rates(text)
            self.run_script("monitor-profile", "laptop")
            self.assertEqual(self.monitor_lines("layers/10-profile.conf")[0],
                             "monitor=eDP-1,1920x1080@60,0x0,1", text)

    def test_unplugged_monitor_does_not_break_profile(self):
        self.write_rates("HDMI-A-1=75\neDP-1=144\n")
        self.set_monitors([INTERNAL])                                # external gone
        r = self.run_script("monitor-profile", "extend-right")       # falls back to laptop
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.monitor_lines("layers/10-profile.conf")[0],
                         "monitor=eDP-1,1920x1080@144,0x0,1")

    def test_mirror_uses_and_follows_saved_rate(self):
        self.write_rates("eDP-1=144\n")
        self.run_script("monitor-mirror", "on")
        self.assertEqual(self.monitor_lines("layers/25-mirror.conf"),
                         ["monitor=eDP-1,1920x1080@144,0x0,1",
                          "monitor=HDMI-A-1,preferred,auto,1,mirror,eDP-1"])
        # a rate change while mirroring must patch the mirror layer, or `hyprctl reload` undoes it
        self.run_script("monitor-rate", "--monitor", "eDP-1", "60")
        self.assertEqual(self.monitor_lines("layers/25-mirror.conf"),
                         ["monitor=eDP-1,1920x1080@60,0x0,1",
                          "monitor=HDMI-A-1,preferred,auto,1,mirror,eDP-1"])


if __name__ == "__main__":
    unittest.main()
