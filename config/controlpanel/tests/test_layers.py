#!/usr/bin/env python3
"""Layered pages and their previews, without a display.

  cd ~/.config/controlpanel && python3 tests/test_layers.py

- every setting id appears exactly once across all pages;
- every page in PAGE_HUES has path titles, and each section matches a hue entry on purpose
  (none falls through to the neutral default unless listed as neutral);
- EXTRA_AT names an existing (empty) section of its page;
- each drawn preview's TARGETS covers every row on its page, and rows it calls not visual have a
  sentence saying how to feel them instead;
- the screen arrangement follows monitor-profile's offsets.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import schema as S  # noqa: E402
import layers as L  # noqa: E402

PAGES = dict(S.PAGES)


class Schema(unittest.TestCase):
    def test_ids_unique(self):
        ids = [st.id for _t, secs in S.PAGES for _s, sts in secs for st in sts]
        self.assertEqual(len(ids), len(set(ids)))

    def test_hues_cover_every_section(self):
        for page, table in S.PAGE_HUES.items():
            self.assertIn(page, PAGES)
            hue_of = L.hue_lookup(table)
            for sec, _sts in PAGES[page]:
                parts = sec.split(L.SEP)
                self.assertGreater(len(parts), 1, f"{page}: '{sec}' is not a path")
                matched = any(L.SEP.join(parts[:n]) in table for n in range(len(parts), 0, -1))
                self.assertTrue(matched, f"{page}: no colour for '{sec}'")
                self.assertIn(hue_of(parts), L.palette(), f"{page}: unknown hue for '{sec}'")

    def test_extra_at(self):
        for page, sec in S.EXTRA_AT.items():
            secs = dict(PAGES[page])
            self.assertIn(sec, secs, page)
            self.assertEqual(secs[sec], [], f"{page}: the extra's section must be empty")

    def test_stripe_is_not_a_border(self):
        # a rounded row whose sides differ in border width/colour takes the cairo renderer's slow
        # path (60-80 ms a frame on a page of rows: the page fade stuttered)
        css = L.region_css()
        self.assertNotIn("border-left", css)
        self.assertIn("box-shadow: inset 3px 0", css)

    def test_no_amber_or_red(self):
        for page, table in S.PAGE_HUES.items():
            for key, hue in table.items():
                self.assertNotIn(hue, ("amber", "red"), f"{page} › {key}: kept for warnings")


class Targets(unittest.TestCase):
    def _check(self, page, module):
        import importlib
        mod = importlib.import_module(module)
        ids = [st.id for _s, sts in PAGES[page] for st in sts]
        missing = [i for i in ids if i not in mod.Preview.TARGETS]
        self.assertEqual(missing, [], f"{page}: rows without a preview target")
        for sid, target in mod.Preview.TARGETS.items():
            if target is None:
                self.assertIn(sid, mod.Preview.NOT_VISUAL, f"{page}: {sid} needs a sentence")

    def test_display(self):
        self._check("Display", "pages_display_preview")

    def test_input(self):
        self._check("Input", "pages_input_preview")

    def test_notifications(self):
        self._check("Notifications", "pages_notify_preview")

    def test_waybar(self):
        self._check("Waybar", "pages_waybar_preview")

    def test_night_light(self):
        self._check("Night light", "pages_night_preview")

    def test_waybar_presets_match_engine(self):
        # schema's WB_PRESETS (the rows' numbers) must be the look engine's presets
        import pages_waybar_preview as P
        for name, (h, f, i, sp) in S.WB_PRESETS.items():
            self.assertEqual(P.E.PRESETS[name],
                             {"height": h, "font_px": f, "icon_px": i, "spacing": sp}, name)


class Arrange(unittest.TestCase):
    def setUp(self):
        import pages_display_preview as P
        self.P = P
        self.lap = {"name": "eDP-1", "width": 1920, "height": 1080, "scale": 1.0}
        self.ext = {"name": "HDMI-A-1", "width": 1920, "height": 1080, "scale": 1.0}

    def pos(self, mons, prof):
        return {m["name"]: (x, y, st) for m, x, y, _w, _h, st in self.P.arrange(mons, prof)}

    def test_offsets_match_monitor_profile(self):
        two = [self.lap, self.ext]
        self.assertEqual(self.pos(two, "extend-right"),
                         {"eDP-1": (0, 0, "on"), "HDMI-A-1": (1920, 0, "on")})
        self.assertEqual(self.pos(two, "extend-left"),
                         {"HDMI-A-1": (0, 0, "on"), "eDP-1": (1920, 0, "on")})
        self.assertEqual(self.pos(two, "extend-top"),
                         {"HDMI-A-1": (0, 0, "on"), "eDP-1": (0, 1080, "on")})
        self.assertEqual(self.pos(two, "extend-bottom"),
                         {"eDP-1": (0, 0, "on"), "HDMI-A-1": (0, 1080, "on")})

    def test_single_screen(self):
        one = [self.lap]
        self.assertEqual(self.pos(one, "extend-right")["second screen"][2], "standin")
        self.assertEqual(self.pos(one, "laptop")["second screen"][2], "off")
        self.assertEqual(self.pos(one, "external")["eDP-1"][2], "off")


if __name__ == "__main__":
    unittest.main(verbosity=1)
