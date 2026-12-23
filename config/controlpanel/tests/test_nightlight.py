#!/usr/bin/env python3
"""Night light tests: the shared model (nightlight_model.py) and waybar/scripts/nightlight.sh.
Run from ~/.config/controlpanel:

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_nightlight -v

Safe by construction: the script runs with a stub `hyprctl` (a fake hyprsunset kept in files),
stub `pgrep -x hyprsunset`, `hyprsunset`, `pkill` and `date`, first on PATH;
NIGHTLIGHT_STATE and XDG_RUNTIME_DIR point into a temp dir. The real daemon, the real
state.json and Waybar are never touched (checked by md5 / path asserts).
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import nightlight_model as M  # noqa: E402

SCRIPT = os.path.expanduser("~/.config/waybar/scripts/nightlight.sh")
REAL_STATE = os.path.expanduser("~/.local/state/nightlight/state.json")

STUBS = {
    # a fake hyprsunset: temperature / gamma / identity kept in $SB/sun/*; every call logged
    "hyprctl": r"""#!/bin/bash
echo "hyprctl $*" >> "$SB/calls"
[ "$1" = version ] && [ -e "$SB/hypr-dead" ] && exit 4
[ "$1" = hyprsunset ] || exit 0
[ -e "$SB/daemon" ] || { echo "Couldn't connect to /run/user/1000/hypr/x/.hyprsunset.sock"; exit 1; }
mkdir -p "$SB/sun"; cd "$SB/sun"
[ -e temperature ] || echo 6000 > temperature
[ -e gamma ] || echo 100 > gamma
[ -e identity ] || echo false > identity
case "$2" in
  temperature) if [ -n "${3:-}" ]; then echo "$3" > temperature; echo false > identity; echo ok
               else cat temperature; fi ;;
  gamma) if [ -n "${3:-}" ]; then echo "$3" > gamma; echo ok; else cat gamma; fi ;;
  identity) echo true > identity; echo ok ;;
esac
""",
    "pgrep": r"""#!/bin/bash
if [ "$*" = "-x hyprsunset" ]; then [ -e "$SB/proc" ] || [ -e "$SB/daemon" ]; exit; fi
exec /usr/bin/pgrep "$@"
""",
    "hyprsunset": r"""#!/bin/bash
echo "hyprsunset $*" >> "$SB/calls"
mkdir -p "$SB/sun"
echo 6000 > "$SB/sun/temperature"; echo false > "$SB/sun/identity"   # its defaults
while [ $# -gt 0 ]; do
  case "$1" in -t) echo "$2" > "$SB/sun/temperature"; shift ;; -i) echo true > "$SB/sun/identity" ;; esac
  shift
done
touch "$SB/proc"
if [ -n "${SLOW_SUN:-}" ]; then (sleep 0.4; touch "$SB/daemon") & else touch "$SB/daemon"; fi
""",
    "pkill": r"""#!/bin/bash
echo "pkill $*" >> "$SB/calls"
""",
    # the clock: $SB/now holds HH:MM (read on every call, so a running watcher sees changes)
    "date": r"""#!/bin/bash
if [ -e "$SB/now" ]; then
  case "$1" in +%H) cut -d: -f1 "$SB/now"; exit ;; +%M) cut -d: -f2 "$SB/now"; exit ;; esac
fi
exec /usr/bin/date "$@"
""",
}


def md5(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.md5(fh.read()).hexdigest()
    except OSError:
        return None


# ---------------------------------------------------------------------- model
class Model(unittest.TestCase):
    def test_kelvin_matches_hyprsunset(self):
        r, g, b = M.kelvin_rgb(3500)
        self.assertEqual(r, 1.0)
        self.assertAlmostEqual(g, 0.755, places=2)
        self.assertAlmostEqual(b, 0.552, places=2)
        self.assertEqual(M.kelvin_rgb(1500)[2], 0.0)               # <= 1900 K: no blue at all
        self.assertTrue(all(c > 0.98 for c in M.kelvin_rgb(6500)))   # neutral
        self.assertEqual(M.kelvin_rgb(3550), M.kelvin_rgb(3500))     # C++ integer division

    def test_screen_factors_and_text(self):
        self.assertEqual(M.screen_factors(3500, 100, on=False), (1.0, 1.0, 1.0))
        self.assertAlmostEqual(M.screen_factors(3500, 50)[0], 0.5)
        self.assertEqual(M.strength_text(3500), "Blue −45 % · Green −24 %")
        self.assertEqual(M.preset_for(4500), "medium")
        self.assertEqual(M.preset_for(4400), "custom")

    def test_clean(self):
        d = M.clean({"warm_k": "99999", "dim": 5, "schedule": "true", "on_at": "25:00",
                     "junk": 1})
        self.assertEqual(d["warm_k"], M.K_MAX)
        self.assertEqual(d["dim"], M.DIM_MIN)
        self.assertIs(d["schedule"], True)
        self.assertEqual(d["on_at"], "21:00")
        self.assertNotIn("junk", d)

    def test_times(self):
        self.assertEqual(M.fmt_time("21:00"), "9:00 PM")
        self.assertEqual(M.fmt_time("00:30"), "12:30 AM")
        self.assertEqual(M.fmt_time("12:00"), "12:00 PM")
        self.assertEqual(len(M.time_choices()), 48)
        s = M.clean({"on_at": "21:00", "off_at": "07:00", "schedule": True})
        self.assertTrue(M.scheduled_on(s, 23 * 60))
        self.assertTrue(M.scheduled_on(s, 3 * 60))
        self.assertFalse(M.scheduled_on(s, 12 * 60))
        self.assertFalse(M.scheduled_on(s, 7 * 60))                  # off time itself is off
        day = M.clean({"on_at": "13:00", "off_at": "15:00"})
        self.assertTrue(M.scheduled_on(day, 14 * 60))
        self.assertFalse(M.scheduled_on(dict(day, off_at="13:00"), 13 * 60))
        nc = M.next_change(s, dt.datetime(2026, 12, 12, 23, 10))
        self.assertEqual((nc[0], nc[1]), (dt.datetime(2026, 12, 13, 7, 0), False))
        self.assertIn("next: off at 7:00 AM", M.schedule_text(s, dt.datetime(2026, 12, 12, 23, 10)))
        self.assertIsNone(M.next_change(dict(s, schedule=False)))


# ---------------------------------------------------------------------- script
class Script(unittest.TestCase):
    def setUp(self):
        self.real_md5 = md5(REAL_STATE)
        self.sb = tempfile.mkdtemp(prefix="nl-test-")
        os.makedirs(os.path.join(self.sb, "bin"))
        for name, body in STUBS.items():
            p = os.path.join(self.sb, "bin", name)
            with open(p, "w") as fh:
                fh.write(body)
            os.chmod(p, 0o755)
        os.makedirs(os.path.join(self.sb, "run", "hypr", "test-sig"))
        self.state = os.path.join(self.sb, "state.json")
        self.env = dict(os.environ, SB=self.sb, PATH=f"{self.sb}/bin:/usr/bin",
                        NIGHTLIGHT_STATE=self.state, XDG_RUNTIME_DIR=os.path.join(self.sb, "run"),
                        HYPRLAND_INSTANCE_SIGNATURE="test-sig")
        self.assertNotEqual(os.path.realpath(self.state), os.path.realpath(REAL_STATE))

    def tearDown(self):
        pidf = os.path.join(self.sb, "run", "nightlight-watch.pid")
        try:
            with open(pidf) as fh:
                os.kill(int(fh.read()), 15)
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
        shutil.rmtree(self.sb, ignore_errors=True)
        self.assertEqual(md5(REAL_STATE), self.real_md5, "the real state.json changed")

    # helpers
    def nl(self, *args):
        r = subprocess.run([SCRIPT, *args], env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def sun(self, key):
        try:
            with open(os.path.join(self.sb, "sun", key)) as fh:
                return fh.read().strip()
        except OSError:
            return None

    def saved(self):
        with open(self.state) as fh:
            return json.load(fh)

    def calls(self):
        try:
            with open(os.path.join(self.sb, "calls")) as fh:
                return fh.read().splitlines()
        except OSError:
            return []

    def wait_for(self, cond, secs=4.0):
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return cond()

    # tests
    def test_power_starts_daemon_neutral_and_applies_saved_choices(self):
        self.assertEqual(self.nl("is-on"), "false")
        with open(self.state, "w") as fh:
            json.dump({"warm_k": 4500, "dim": "85"}, fh)              # dim as Settings may save it
        self.nl("power", "true")
        self.assertIn("hyprsunset -t 6500 -i", self.calls())          # never its 6000 K default
        self.assertEqual((self.sun("temperature"), self.sun("gamma")), ("4500", "85"))
        self.assertEqual(self.nl("is-on"), "true")
        self.nl("power", "off")
        self.assertEqual((self.sun("temperature"), self.sun("identity"), self.sun("gamma")),
                         ("6500", "true", "100"))                    # dimming undone too
        self.assertEqual(self.nl("is-on"), "false")

    def test_set_saves_and_turns_on_dim_follows_only_when_on(self):
        self.nl("set", "4321")
        self.assertEqual(self.saved()["warm_k"], 4321)
        self.assertEqual(self.sun("temperature"), "4321")
        self.nl("set", "200")                                         # clamped
        self.assertEqual(self.saved()["warm_k"], 1500)
        self.nl("dim", "70")
        self.assertEqual(self.sun("gamma"), "70")
        self.nl("power", "off")
        self.nl("dim", "90")
        self.assertEqual(self.saved()["dim"], 90)
        self.assertEqual(self.sun("gamma"), "100")                    # off stays undimmed
        self.nl("toggle")
        self.assertEqual((self.sun("temperature"), self.sun("gamma")), ("1500", "90"))

    def test_step(self):
        self.nl("set", "5000")
        self.nl("step", "+")
        self.assertEqual((self.saved()["warm_k"], self.sun("temperature")), (4500, "4500"))
        self.nl("step", "-")
        self.nl("step", "-")                                          # 5500
        self.nl("step", "-")                                          # 6000
        self.nl("step", "-")                                          # past the max: off
        self.assertEqual(self.nl("is-on"), "false")
        self.assertEqual(self.saved()["warm_k"], 6000)

    def test_peek_unpeek(self):
        self.nl("set", "3000")
        self.nl("dim", "80")
        self.nl("peek")
        self.assertEqual((self.sun("identity"), self.sun("gamma")), ("true", "100"))
        self.nl("unpeek")
        self.assertEqual((self.sun("identity"), self.sun("temperature"), self.sun("gamma")),
                         ("false", "3000", "80"))

    def test_get(self):
        d = json.loads(self.nl("get"))
        self.assertEqual((d["available"], d["on"], d["warm_k"], d["watcher"]),
                         (True, False, 3500, False))
        self.nl("set", "4000")
        live = json.loads(self.nl("get"))
        self.assertEqual((live["on"], live["kelvin"], live["warm_k"]), (True, "4000", 4000))
        out = subprocess.run([sys.executable, "-c", "import json, nightlight_model as M; "
                              "print(json.dumps(M.live()))"], cwd=HERE, env=self.env,
                             capture_output=True, text=True, timeout=10).stdout
        d = json.loads(out)                                           # the model's parser
        self.assertEqual((d["on"], d["kelvin"], d["gamma"]), (True, 4000, 100))

    def test_schedule_watcher_edges(self):
        now = os.path.join(self.sb, "now")
        open(now, "w").write("12:00\n")
        self.nl("set", "4500")                                        # on by hand at noon
        with open(self.state) as fh:
            d = json.load(fh)
        d.update(schedule="true", on_at="21:00", off_at="07:00")      # as Settings writes it
        with open(self.state, "w") as fh:
            json.dump(d, fh)
        self.nl("apply")
        self.assertTrue(self.wait_for(lambda: json.loads(self.nl("get"))["watcher"]))
        time.sleep(0.4)
        self.assertEqual(self.nl("is-on"), "true", "a schedule switched on at noon turned it off")
        self.nl("apply")                                              # a second apply: no 2nd watcher
        time.sleep(0.3)
        n = subprocess.run(["/usr/bin/pgrep", "-f", f"{SCRIPT} watch"], capture_output=True,
                           text=True).stdout.split()
        n = [p for p in n if self.sb in open(f"/proc/{p}/environ", "rb").read().decode(errors="ignore")]
        self.assertEqual(len(n), 1, n)

        open(now, "w").write("12:01\n")                               # still day: no edge
        self.nl("power", "off")
        self.nl("apply")                                              # nudge
        time.sleep(0.4)
        self.assertEqual(self.nl("is-on"), "false")

        open(now, "w").write("21:00\n")                               # on time
        self.nl("apply")
        self.assertTrue(self.wait_for(lambda: self.nl("is-on") == "true"))
        self.assertEqual(self.sun("temperature"), "4500")

        self.nl("power", "off")                                       # off by hand at night…
        open(now, "w").write("23:00\n")
        self.nl("apply")
        time.sleep(0.4)
        self.assertEqual(self.nl("is-on"), "false")                   # …holds (no edge)

        open(now, "w").write("07:00\n")                               # off time: off edge
        self.nl("power", "on")
        self.nl("apply")
        self.assertTrue(self.wait_for(lambda: self.nl("is-on") == "false"))

        d = self.saved()
        d["schedule"] = "false"
        with open(self.state, "w") as fh:
            json.dump(d, fh)
        self.nl("apply")                                              # schedule off: watcher ends
        self.assertTrue(self.wait_for(lambda: not json.loads(self.nl("get"))["watcher"]))

    def test_login_without_schedule_does_nothing(self):
        self.nl("login")
        time.sleep(0.3)
        self.assertEqual(self.calls(), [])

    def test_slow_daemon_socket_first_command_not_lost(self):
        self.env["SLOW_SUN"] = "1"                   # process at once, socket 0.4 s later
        self.nl("set", "4000")
        self.assertEqual(self.sun("temperature"), "4000")
        self.assertEqual(self.nl("is-on"), "true")

    def test_fresh_daemon_reads_as_off(self):
        self.env["SLOW_SUN"] = "1"
        subprocess.run([os.path.join(self.sb, "bin", "hyprsunset"), "-t", "6500", "-i"],
                       env=self.env)                 # started, nothing else sent yet
        time.sleep(0.5)
        self.assertEqual(self.nl("is-on"), "false")

    def schedule(self, on_at="21:00", off_at="07:00", on="true"):
        d = self.saved() if os.path.exists(self.state) else {}
        d.update(schedule=on, on_at=on_at, off_at=off_at)
        with open(self.state, "w") as fh:
            json.dump(d, fh)

    def watcher(self):
        return json.loads(self.nl("get"))["watcher"]

    def test_bad_times_do_not_kill_the_watcher(self):
        open(os.path.join(self.sb, "now"), "w").write("22:00\n")
        self.schedule(on_at="21:00:00", off_at="7pm")         # hand-edited nonsense -> defaults
        self.nl("apply")
        self.assertTrue(self.wait_for(self.watcher))
        self.assertTrue(self.wait_for(lambda: self.nl("is-on") == "true"))   # 21:00-07:00 used
        time.sleep(0.3)
        self.assertTrue(self.watcher())

    def test_watcher_stops_when_its_hyprland_is_gone(self):
        open(os.path.join(self.sb, "now"), "w").write("12:00\n")
        self.schedule()
        self.nl("apply")
        self.assertTrue(self.wait_for(self.watcher))
        open(os.path.join(self.sb, "hypr-dead"), "w").close()
        self.nl("apply")                                       # nudge: it re-checks now
        self.assertTrue(self.wait_for(lambda: not self.watcher()))

    def test_login_replaces_a_running_watcher(self):
        open(os.path.join(self.sb, "now"), "w").write("12:00\n")
        self.schedule()
        self.nl("apply")
        self.assertTrue(self.wait_for(self.watcher))
        pidf = os.path.join(self.sb, "run", "nightlight-watch.pid")
        old = open(pidf).read()
        self.nl("login")
        self.assertTrue(self.wait_for(lambda: os.path.exists(pidf) and open(pidf).read() != old
                                      and self.watcher()))
        self.assertFalse(os.path.exists(f"/proc/{old}/cmdline")
                         and b"nightlight.sh" in open(f"/proc/{old}/cmdline", "rb").read())

    def test_quick_schedule_off_on_keeps_a_watcher(self):
        open(os.path.join(self.sb, "now"), "w").write("12:00\n")
        self.schedule()
        self.nl("apply")
        self.assertTrue(self.wait_for(self.watcher))
        self.schedule(on="false")
        self.nl("apply")
        self.schedule(on="true")
        self.nl("apply")                                       # at once: old one may hold the lock
        time.sleep(0.5)
        self.assertTrue(self.wait_for(self.watcher))

    def test_without_hyprsunset_choices_are_still_saved(self):
        os.remove(os.path.join(self.sb, "bin", "hyprsunset"))
        # PATH = the sandbox bin only (/usr/bin has the real hyprsunset), plus what the script needs
        for tool in ("bash", "jq", "cat", "mkdir", "mv", "rm", "dirname", "readlink", "tr", "grep"):
            os.symlink(shutil.which(tool), os.path.join(self.sb, "bin", tool))
        env = dict(self.env, PATH=f"{self.sb}/bin")
        r = subprocess.run([SCRIPT, "set", "4800"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.saved()["warm_k"], 4800)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
