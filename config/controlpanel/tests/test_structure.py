#!/usr/bin/env python3
"""Keeps Settings tidy as features are added (2026-12-13). Pure Python, no window:

  python3 tests/test_structure.py        (from ~/.config/controlpanel)

What it holds the schema to (the rule itself: dotfiles/controlpanel.md › "Where a new setting goes"):
- Home has 4–8 section tiles; every page sits in exactly one section (2–6 pages each, unique
  labels, a Nerd Font glyph), so a new feature lands inside a section, not on Home;
- a page with more than TAB_MAX_ROWS rows on show (not under "More options") is split into tabs,
  and every section of a tabbed page lands in exactly one tab;
- setting ids are unique; ADVANCED names real rows; old --page names still lead somewhere;
- search finds every page by its name.
A failure names what to fix; it is never a reason to loosen the numbers without asking.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import schema as S  # noqa: E402

# pages app.py builds by hand (not from schema.PAGES). gui_home.py checks the real window has no
# "Other" group, which is what catches a page added in app.py but not here or in CATEGORIES.
HAND_BUILT = ["Appearance", "Sound", "Network", "Updates", "Snapshots", S.APPS_PAGE, "Fan",
              "About", "Default apps", "Autostart"]
MIN_PAGES, MAX_PAGES = 2, 6           # per section
MIN_SECTIONS, MAX_SECTIONS = 4, 8     # Home tiles


def all_pages():
    return [t for t, _s in S.PAGES] + HAND_BUILT


def all_settings():
    return [(page, sec, st) for page, secs in S.PAGES for sec, sts in secs for st in sts]


class Structure(unittest.TestCase):
    def test_every_page_in_exactly_one_section(self):
        pages = S.home_pages()
        for page in all_pages():
            self.assertEqual(pages.count(page), 1,
                             f"{page!r} must be in exactly one section (schema.SECTIONS)")
        for page in pages:
            self.assertIn(page, all_pages(), f"section entry {page!r} opens no page")
        self.assertNotIn(S.PROFILE_PAGE, pages, "Profile opens from the user card, not a section")

    def _glyph(self, what, glyph):
        self.assertEqual(len(glyph), 1, f"{what}: glyph is one Nerd Font character")
        self.assertTrue(0xE000 <= ord(glyph) <= 0xF8FF or ord(glyph) >= 0xF0000,
                        f"{what}: glyph should be a Nerd Font (private-use) codepoint")

    def test_sections_and_tiles(self):
        n = len(S.SECTIONS)
        self.assertTrue(MIN_SECTIONS <= n <= MAX_SECTIONS,
                        f"Home has {n} section tiles; keep {MIN_SECTIONS}–{MAX_SECTIONS}: put a new "
                        "feature inside a section instead of adding a tile")
        names = [sec for sec, _g, _b, _p in S.SECTIONS]
        self.assertEqual(len(names), len(set(names)), "duplicate section names")
        for sec, glyph, blurb, pages in S.SECTIONS:
            self._glyph(sec, glyph)
            self.assertTrue(blurb.strip() and len(blurb) <= 48, f"{sec}: one short blurb")
            self.assertTrue(MIN_PAGES <= len(pages) <= MAX_PAGES,
                            f"section {sec!r} has {len(pages)} pages; keep {MIN_PAGES}–{MAX_PAGES} "
                            "(merge a one-page section, split a crowded one)")
            labels = [lab for _p, _g, lab in pages]
            self.assertEqual(len(labels), len(set(labels)), f"{sec}: duplicate labels")
            for page, glyph, lab in pages:
                self._glyph(f"{sec} › {page}", glyph)
                self.assertTrue(lab.strip(), f"{page}: needs a side-panel label")

    def test_long_pages_have_tabs(self):
        for page, secs in S.PAGES:
            shown = sum(1 for _s, sts in secs for st in sts if not st.advanced)
            if shown > S.TAB_MAX_ROWS:
                self.assertIn(page, S.PAGE_TABS,
                              f"{page!r} shows {shown} rows (> {S.TAB_MAX_ROWS}): split it into "
                              "PAGE_TABS, or move fine-tuning rows to ADVANCED")

    def test_every_section_in_exactly_one_tab(self):
        titles = dict(S.PAGES)
        for page, tabs in S.PAGE_TABS.items():
            self.assertIn(page, all_pages(), f"PAGE_TABS names unknown page {page!r}")
            names = [t for t, _p in tabs]
            self.assertEqual(len(names), len(set(names)), f"{page}: duplicate tab names")
            used = {t: 0 for t in names}
            for sec, _sts in titles.get(page, []):
                hits = [t for t, pres in tabs
                        if any(sec == p or sec.startswith(p + S.SEP) for p in pres)]
                self.assertEqual(len(hits), 1, f"{page}: section {sec!r} is in tabs {hits}")
                used[hits[0]] += 1
            for tab, pres in tabs:
                if pres:                           # an empty prefix list = a hand-built tab
                    self.assertTrue(used[tab], f"{page}: tab {tab!r} has no section")

    def test_unique_ids_and_advanced(self):
        ids = [st.id for _p, _s, st in all_settings()]
        dup = {i for i in ids if ids.count(i) > 1}
        self.assertFalse(dup, f"duplicate setting ids: {dup}")
        missing = S.ADVANCED - set(ids)
        self.assertFalse(missing, f"ADVANCED names unknown ids: {missing}")
        for _p, _s, st in all_settings():
            if st.advanced:
                self.assertNotEqual(st.kind, "button", f"{st.id}: keep buttons visible")

    def test_old_names_lead_somewhere(self):
        pages = set(all_pages()) | {S.PROFILE_PAGE}
        for old, (page, view) in S.OLD_PAGES.items():
            self.assertIn(page, pages, f"--page {old!r} -> unknown page {page!r}")
            self.assertNotIn(old, pages, f"{old!r} is a live page name and an alias")
            if view is None:
                continue
            if page == S.APPS_PAGE:
                self.assertIn(view, S.APPS_TABS.values(), f"--page {old!r}: unknown view {view!r}")
            else:
                self.assertIn(view, [t for t, _p in S.PAGE_TABS.get(page, [])],
                              f"--page {old!r}: {page} has no tab {view!r}")

    def test_search_extras_and_page_names(self):
        pages = set(all_pages()) | {S.PROFILE_PAGE}
        for page, _sec, label, _kw in S.SEARCH_EXTRA:
            self.assertIn(page, pages, f"SEARCH_EXTRA {label!r} points at unknown page {page!r}")
        for page in pages:
            hits = S.search(page)
            self.assertTrue(hits and hits[0].page == page,
                            f"searching {page!r} should open that page first")

    def test_section_lookup(self):
        for sec, _g, _b, pages in S.SECTIONS:
            self.assertEqual(S.first_page(sec), pages[0][0])
            for page, _pg, lab in pages:
                self.assertEqual(S.section_of(page), sec)
                self.assertEqual(S.label_of(page), lab)
        self.assertIsNone(S.section_of(S.PROFILE_PAGE))


if __name__ == "__main__":
    unittest.main(verbosity=1)
