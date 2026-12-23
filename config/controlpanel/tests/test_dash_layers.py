#!/usr/bin/env python3
"""Settings > Dashboard ordering and the preview's map, without a display.

  cd ~/.config/controlpanel && python3 tests/test_dash_layers.py

- every Dashboard setting appears exactly once, every dashboard section switch is there;
- pages in the dashboard's rail order, Overview's left side before its right side;
- each section gets the region the dashboard colours it with;
- dash_preview.AREAS covers every Dashboard setting, and every widget it names exists in
  dashboard.py's Overview (a rename there fails here, not silently in the preview);
- dash_preview's sandbox moves every XDG path and the config into itself and copies the data
  (run in a child process with a fake "real" home, so nothing real is read or written).
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import schema as S  # noqa: E402
import dashboard_config as DC  # noqa: E402
import dash_preview as DP  # noqa: E402

SEP = " › "


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


SECTIONS = dict(S.PAGES)["Dashboard"]
IDS = [st.id for _sec, sts in SECTIONS for st in sts]


def region_of(parts):
    # imported lazily: pages_dashboard needs GTK, this logic does not
    import importlib.util
    spec = importlib.util.spec_from_file_location("_pd_src", os.path.join(HERE, "pages_dashboard.py"))
    src = read(spec.origin)
    body = src[src.index("def region_of("):src.index("\n\n\n", src.index("def region_of("))]
    ns = {}
    exec(body, ns)
    return ns["region_of"](parts)


class Order(unittest.TestCase):
    def test_each_setting_once(self):
        self.assertEqual(len(IDS), len(set(IDS)))

    def test_every_section_switch(self):
        self.assertEqual(set(DC.SECTION_KEYS) - set(IDS), set())

    def test_titles_are_paths(self):
        for sec, _sts in SECTIONS:
            self.assertIn(SEP, sec, sec)

    def test_page_order(self):
        tops = []
        for sec, _sts in SECTIONS:
            t = sec.split(SEP)[0]
            if not tops or tops[-1] != t:
                tops.append(t)
        self.assertEqual(tops, ["Whole dashboard", "Overview", "Tasks & Pomodoro", "Note graph"])

    def test_left_before_right(self):
        regions = [sec.split(SEP)[1] for sec, _ in SECTIONS if sec.startswith("Overview")]
        last_personal = max(i for i, r in enumerate(regions) if r == "Personal performance")
        first_system = min(i for i, r in enumerate(regions) if r == "System health")
        self.assertLess(last_personal, first_system)

    def test_personal_top_to_bottom(self):
        ids = [st.id for sec, sts in SECTIONS if "Personal performance" in sec for st in sts
               if st.id.startswith("show_")]
        self.assertEqual(ids, ["show_focus_rings", "show_consistency", "show_task_progress",
                               "show_tasks", "show_routine", "show_notes", "show_focus_charts"])

    def test_regions(self):
        want = {"dash_text": "whole", "show_notes": "personal", "show_hw_rings": "system",
                "show_cpu": "system", "show_fans": "system", "show_claude_week": "claude",
                "dash_claude_budget": "claude", "show_apps": "apps", "dash_graph_stale": "graph"}
        for sec, sts in SECTIONS:
            for st in sts:
                if st.id in want:
                    self.assertEqual(region_of(sec.split(SEP)), want[st.id], st.id)

    def test_search_shows_the_path(self):
        hit = next(h for h in S.search("claude token budget") if h.setting_id == "dash_claude_budget")
        self.assertEqual(hit.section, "Overview › System health › CLAUDE view")


class Areas(unittest.TestCase):
    def test_covers_every_setting(self):
        self.assertEqual(set(DP.AREAS), set(IDS))

    def test_widgets_exist_in_overview(self):
        src = read(os.path.join(DP.TASKBAR, "dashboard.py"))
        assigned = set(re.findall(r"self\.(\w+)(?:,\s*self\.\w+)*\s*=", src))
        assigned |= set(re.findall(r"self\.\w+,\s*self\.(\w+)\s*=", src))
        for sid, (_p, _v, attrs) in DP.AREAS.items():
            for a in attrs:
                if a != "*":
                    self.assertIn(a, assigned, f"{sid}: Overview has no {a}")

    def test_views_and_pages_valid(self):
        for sid, (p, v, _a) in DP.AREAS.items():
            self.assertIn(p, DC.PAGES, sid)
            self.assertIn(v, (None, "system", "claude", "apps"), sid)


class Sandbox(unittest.TestCase):
    def test_paths_move_into_the_sandbox(self):
        with tempfile.TemporaryDirectory() as fake:
            data = os.path.join(fake, "share", "taskbar")
            state = os.path.join(fake, "state", "ai-usage")
            os.makedirs(data)
            os.makedirs(state)
            write(os.path.join(data, "tasks.json"), '{"t": 1}')
            write(os.path.join(state, "claude.json"), '{"c": 1}')
            cfg = os.path.join(fake, "dashboard.json")
            write(cfg, '{"show_cpu": false}')
            run = os.path.join(fake, "run")
            os.makedirs(run)
            env = dict(os.environ, XDG_DATA_HOME=os.path.join(fake, "share"),
                       XDG_STATE_HOME=os.path.join(fake, "state"), XDG_RUNTIME_DIR=run,
                       DASHBOARD_CONFIG=cfg)
            code = ("import sys, os, json; sys.path.insert(0, %r); import dash_preview as DP\n"
                    "box = DP.make_sandbox()\n"
                    "print(json.dumps({k: os.environ[k] for k in ('XDG_DATA_HOME', 'XDG_STATE_HOME',"
                    " 'XDG_RUNTIME_DIR', 'XDG_CACHE_HOME', 'DASHBOARD_CONFIG')} | {'box': box}))\n"
                    % HERE)
            out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                                 text=True, check=True).stdout
            import json
            got = json.loads(out)
            box = got.pop("box")
            self.assertTrue(box.startswith(run))
            for k, v in got.items():
                self.assertTrue(v.startswith(box + os.sep), k)
            self.assertEqual(read(os.path.join(got["XDG_DATA_HOME"], "taskbar", "tasks.json")),
                             '{"t": 1}')
            self.assertEqual(read(os.path.join(got["XDG_STATE_HOME"], "ai-usage", "claude.json")),
                             '{"c": 1}')
            self.assertEqual(read(got["DASHBOARD_CONFIG"]), '{"show_cpu": false}')


if __name__ == "__main__":
    unittest.main(verbosity=1)
