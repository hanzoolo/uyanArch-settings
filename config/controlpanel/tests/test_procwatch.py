#!/usr/bin/env python3
"""procwatch (the dashboard APPS view's reader) tests. Run from ~/.config/controlpanel:

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_procwatch -v

The command tests mock the sampler and terminate: no signal is sent. The stream tests run the
real helper, which only reads /proc and `hyprctl clients`.
"""
import json
import os
import select
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from sysadmin import procwatch  # noqa: E402


def group(key="app:x", name="X", protected=None, targets=((10, 1),)):
    return {"key": key, "name": name, "protected": protected, "targets": list(targets),
            "roots": list(targets), "windows": [], "state": "window"}


class Commands(unittest.TestCase):
    def setUp(self):
        self.out = []
        p = mock.patch.object(procwatch, "_emit", self.out.append)
        p.start()
        self.addCleanup(p.stop)
        self.w = procwatch.Watch(2)
        self.w.cat = object()
        self.groups = [group()]
        self.w.sampler = mock.Mock()
        self.w.sampler.sample.side_effect = lambda cat, pss=True: list(self.groups)

    def reply(self):
        return [m for m in self.out if m["t"] == "reply"][-1]

    def test_unknown_key_is_gone_not_a_failure(self):
        self.w.command({"op": "close", "key": "app:nope", "id": 1})
        r = self.reply()
        self.assertEqual((r["id"], r["gone"], r["refused"]), (1, True, []))

    def test_error_in_close_is_answered(self):
        with mock.patch.object(procwatch.terminate, "graceful", side_effect=OSError("boom")):
            self.w.command({"op": "close", "key": "app:x", "id": 2})
        r = self.reply()
        self.assertEqual(r["id"], 2)
        self.assertIn("boom", r["refused"][0])

    def test_close_acts_on_a_fresh_sample(self):
        """The app grew a process after the last emitted sample: close sees it."""
        self.groups = [group(targets=((10, 1), (11, 1)))]
        seen = {}
        with mock.patch.object(procwatch.terminate, "graceful",
                               side_effect=lambda g: seen.update(g=g) or {"alive": [], "refused": [], "sent": 2}):
            self.w.command({"op": "close", "key": "app:x", "id": 3})
        self.assertEqual(len(seen["g"]["targets"]), 2)
        self.assertEqual((self.reply()["alive"], self.reply()["name"]), (0, "X"))

    def test_force_uses_the_survivors(self):
        with mock.patch.object(procwatch.terminate, "graceful",
                               return_value={"alive": [(11, 1)], "refused": [], "sent": 1}):
            self.w.command({"op": "close", "key": "app:x", "id": 4})
        self.assertEqual(self.reply()["alive"], 1)
        with mock.patch.object(procwatch.terminate, "force",
                               return_value={"alive": [], "refused": [], "sent": 1}) as force:
            self.w.command({"op": "force", "key": "app:x", "id": 5})
        force.assert_called_once_with([(11, 1)])
        self.assertEqual(self.reply()["alive"], 0)

    def test_force_refuses_protected(self):
        self.groups = [group(protected="this window")]
        with mock.patch.object(procwatch.terminate, "force") as force:
            self.w.command({"op": "force", "key": "app:x", "id": 6})
        force.assert_not_called()
        self.assertEqual(self.reply()["refused"], ["this window"])


class Stream(unittest.TestCase):
    """The real helper process: pause, resume, a bad line, end of input."""

    def setUp(self):
        self.p = subprocess.Popen([sys.executable, "-m", "sysadmin.procwatch", "--every", "0.5"],
                                  cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.addCleanup(lambda: self.p.poll() is None and self.p.kill())

    def lines(self, seconds):
        got, end = [], time.monotonic() + seconds
        while time.monotonic() < end:
            if select.select([self.p.stdout], [], [], max(0, end - time.monotonic()))[0]:
                line = self.p.stdout.readline()
                if not line:
                    break
                got.append(json.loads(line))
        return got

    def send(self, obj):
        self.p.stdin.write((obj if isinstance(obj, str) else json.dumps(obj)).encode() + b"\n")
        self.p.stdin.flush()

    def test_lifecycle(self):
        first = self.lines(8)
        self.assertEqual(first[0]["t"], "loading")
        self.assertTrue(any(m["t"] == "sample" for m in first), "no sample within 8 s")
        sample = next(m for m in first if m["t"] == "sample")
        self.assertTrue(sample["mem"]["total"])
        self.assertTrue(all(a["state"] in ("window", "background") for a in sample["apps"]))
        self.send({"op": "pause"})
        self.lines(0.6)                          # a sample already in flight may still arrive
        self.assertEqual([m for m in self.lines(1.5) if m["t"] == "sample"], [])
        self.send("not json")
        self.assertEqual(self.lines(0.5)[0]["t"], "error")
        self.send({"op": "resume"})
        self.assertTrue(any(m["t"] == "sample" for m in self.lines(1.5)))
        self.p.stdin.close()
        self.assertEqual(self.p.wait(timeout=5), 0)


if __name__ == "__main__":
    unittest.main()
