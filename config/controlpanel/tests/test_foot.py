#!/usr/bin/env python3
"""Terminal page backends (FootKey / FootFont / FootPad) against a copy of foot.ini.
Run from ~/.config/controlpanel:

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_foot -v

Safe by construction: every test works on a temp copy of ~/.config/foot/foot.ini, and the
session backups go to a temp dir, so neither the live file nor controlpanel/backups/ is touched.
`foot --check-config` runs for real (read-only) against the temp copy.
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import backends as B  # noqa: E402
import themes  # noqa: E402

LIVE = os.path.join(os.path.expanduser("~"), ".config", "foot", "foot.ini")


class FootBackends(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cp-foot-test-")
        self.path = os.path.join(self.tmp, "foot.ini")
        shutil.copy(LIVE, self.path)
        self._root, B.BACKUP_ROOT = B.BACKUP_ROOT, os.path.join(self.tmp, "backups")
        B._backed_up.clear()
        self.orig = self.text()

    def tearDown(self):
        B.BACKUP_ROOT = self._root
        B._backed_up.clear()
        shutil.rmtree(self.tmp)

    def text(self):
        with open(self.path, encoding="utf-8") as fh:
            return fh.read()

    def changed_lines(self):
        a, b = self.orig.splitlines(), self.text().splitlines()
        self.assertEqual(len(a), len(b), "line count changed")
        return [(x, y) for x, y in zip(a, b) if x != y]

    def test_main_key_roundtrip_in_place(self):
        k = B.FootKey(self.path, None, "letter-spacing")
        self.assertEqual(k.get(), "0")
        k.set(1.5)
        self.assertEqual(k.get(), "1.5")
        self.assertEqual(self.changed_lines(), [("letter-spacing=0", "letter-spacing=1.5")])

    def test_float_written_short(self):
        B.FootKey(self.path, "scrollback", "lines").set(20000.0)
        self.assertIn("\nlines=20000\n", self.text())

    def test_alpha_leading_space_and_percent(self):
        k = B.FootKey(self.path, "colors-dark", "alpha", percent=True)
        self.assertEqual(k.get(), "75")
        k.set(90)
        self.assertEqual(self.changed_lines(), [(" alpha=0.75", " alpha=0.9")])
        self.assertEqual(k.get(), "90")

    def test_section_is_respected(self):
        # `style` exists only in [cursor]; asking for it in main must fail, not grab it
        with self.assertRaises(B.ConfigError):
            B.FootKey(self.path, None, "style").get()
        with self.assertRaises(B.ConfigError):
            B.FootKey(self.path, "nosuchsection", "x").get()

    def test_bools_yes_no(self):
        k = B.FootKey(self.path, "cursor", "blink", bools=True)
        self.assertEqual(k.get(), "false")
        k.set("true")
        self.assertEqual(self.changed_lines(), [("blink=no", "blink=yes")])
        self.assertEqual(k.get(), "true")

    def test_unset_comments_out_and_back(self):
        k = B.FootKey(self.path, None, "line-height", unset=0)
        self.assertEqual(k.get(), "0")
        k.set(12.0)
        self.assertEqual(self.changed_lines(), [("# line-height=", "line-height=12")])
        self.assertEqual(k.get(), "12")
        k.set(0.0)
        self.assertEqual(self.text(), self.orig)

    def test_commented_line_without_unset_is_missing(self):
        with self.assertRaises(B.ConfigError):
            B.FootKey(self.path, None, "line-height").get()

    def test_font_family_and_size(self):
        fam, size = B.FootFont(self.path, "family"), B.FootFont(self.path, "size")
        self.assertEqual((fam.get(), size.get()), ("JetBrainsMono Nerd Font", "8"))
        size.set(10.5)
        fam.set("DejaVu Sans Mono")
        self.assertEqual(self.changed_lines(),
                         [("font=JetBrainsMono Nerd Font:size=8", "font=DejaVu Sans Mono:size=10.5")])

    def test_pad_axes(self):
        x, y = B.FootPad(self.path, "x"), B.FootPad(self.path, "y")
        self.assertEqual((x.get(), y.get()), ("20", "20"))
        x.set(12.0)
        y.set(8)
        self.assertEqual(self.changed_lines(), [("pad=20x20", "pad=12x8")])

    def test_rejected_value_is_rolled_back(self):
        with self.assertRaises(B.ConfigError) as cm:
            B.FootKey(self.path, "cursor", "style").set("sparkly")
        self.assertIn("foot rejected", str(cm.exception))
        self.assertEqual(self.text(), self.orig)

    def test_backup_goes_to_sandbox(self):
        B.FootKey(self.path, "scrollback", "lines").set(5000)
        self.assertTrue(os.path.isdir(B.BACKUP_ROOT))
        self.assertTrue(B._backed_up[self.path].startswith(self.tmp))

    def test_theme_scan_unaffected(self):
        B.FootKey(self.path, "colors-dark", "alpha", percent=True).set(60)
        B.FootKey(self.path, None, "line-height", unset=0).set(14)
        before = [x[2] for x in themes.scan("foot/foot.ini", self.orig)]
        after = [x[2] for x in themes.scan("foot/foot.ini", self.text())]
        self.assertEqual(len(after), 18)
        self.assertEqual(before, after)


class Schema(unittest.TestCase):
    def test_page_in_sidebar_and_search(self):
        import schema as S
        self.assertIn("Terminal", [t for t, _ in S.PAGES])
        self.assertEqual(S.section_of("Terminal"), "Apps")
        for q in ("foot", "font", "opacity", "scrollback", "cursor blink"):
            hits = S.search(q)
            self.assertTrue(any(h.page == "Terminal" for h in hits), q)

    def test_live_values_are_offered(self):
        """Every choice row's current live value must be in its list (else the dropdown shows
        entry 0 and an edit elsewhere on the page would not touch it, but it would look wrong)."""
        import schema as S
        for _t, sections in S.PAGES:
            if _t != "Terminal":
                continue
            for _s, rows in sections:
                for st in rows:
                    if st.kind == "choice":
                        self.assertIn(st.backend.get(), [v for v, _l in st.choices], st.id)
                    elif st.backend:
                        st.backend.get()      # raises if a key is missing


if __name__ == "__main__":
    unittest.main()
