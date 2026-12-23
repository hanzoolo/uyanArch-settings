#!/usr/bin/env python3
"""Terminal startup design (terminal_design.py) against temp copies of the live files.
Run from ~/.config/controlpanel:

    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_terminal_design -v

Safe by construction: every write goes to a temp copy; backups go to a temp dir; logos are
copied into a temp logos dir. fish -n / fastfetch run for real against the copies (read-only).
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import backends as B  # noqa: E402
import terminal_design as T  # noqa: E402

LIVE = {"design": T.DESIGN, "abbrs": T.ABBRS, "ff": T.FF, "keys": T.KEYS}


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="td-test-")
        self.p = {}
        for k, src in LIVE.items():
            self.p[k] = os.path.join(self.tmp, os.path.basename(src))
            shutil.copy(src, self.p[k])
        self.orig = {k: self.read(k) for k in self.p}
        self._root, B.BACKUP_ROOT = B.BACKUP_ROOT, os.path.join(self.tmp, "backups")
        self._logos, T.LOGOS = T.LOGOS, os.path.join(self.tmp, "logos")
        shutil.copytree(self._logos, T.LOGOS)
        B._backed_up.clear()

    def tearDown(self):
        B.BACKUP_ROOT, T.LOGOS = self._root, self._logos
        B._backed_up.clear()
        shutil.rmtree(self.tmp)

    def read(self, k):
        with open(self.p[k], encoding="utf-8") as fh:
            return fh.read()

    def diff(self, k):
        a, b = self.orig[k].split("\n"), self.read(k).split("\n")
        return [l for l in b if l not in a], [l for l in a if l not in b]


class Quoting(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(T.fish_tokens("git -C ~/.config"), ["git", "-C", "~/.config"])
        self.assertEqual(T.fish_tokens("'killall waybar; x'  # note"), ["killall waybar; x"])
        self.assertEqual(T.fish_tokens(r"'it\'s' \"a\" b\ c"), ["it's", '"a"', "b c"])

    def test_quote_roundtrip(self):
        for s in ["plain", "it's", r"back\slash", "a b; c | d", "󰣇", "$HOME"]:
            self.assertEqual(T.fish_tokens(T.fish_quote(s)), [s])


class Design(Sandbox):
    def test_read_matches_original_design(self):
        v = T.read_design(self.p["design"])
        self.assertEqual(v, {n: d for n, _k, d in T.DESIGN_VARS})

    def test_write_changes_only_that_line(self):
        T.write_design({"td_prompt_label": "HOME", "td_c_path": "brmagenta"}, self.p["design"])
        added, removed = self.diff("design")
        self.assertEqual(sorted(added), ["set -g td_c_path 'brmagenta'", "set -g td_prompt_label 'HOME'"])
        self.assertEqual(len(removed), 2)
        self.assertEqual(T.read_design(self.p["design"])["td_prompt_label"], "HOME")

    def test_quotes_survive(self):
        T.write_design({"td_prompt_label": "it's \\ me"}, self.p["design"])
        self.assertEqual(T.read_design(self.p["design"])["td_prompt_label"], "it's \\ me")

    def test_fishvar_bools(self):
        v = T.FishVar(self.p["design"], "td_show_box", bools=True)
        self.assertEqual(v.get(), "true")
        v.set("false")
        self.assertIn("set -g td_show_box 'no'", self.read("design"))
        self.assertEqual(v.get(), "false")

    def test_unchanged_write_touches_nothing(self):
        T.write_design(T.read_design(self.p["design"]), self.p["design"])
        self.assertEqual(self.read("design"), self.orig["design"])
        self.assertFalse(B._backed_up)

    def test_prompt_uses_draft_values(self):
        v = dict(T.read_design(self.p["design"]), td_prompt_label="ZZTOP", td_prompt_symbol="$")
        out = T.render_prompt(v)
        self.assertIn("ZZTOP", out)
        self.assertIn("$ ", out)
        plain = "".join(s for s, _f, _b in T.parse_ansi(out))
        self.assertTrue(plain.startswith("╭─ "))


class Abbrs(Sandbox):
    def test_read(self):
        a = dict(T.read_abbrs(self.p["abbrs"]))
        self.assertEqual(a["gs"], "git status")
        self.assertEqual(a["wbr"], "killall waybar; hyprctl dispatch exec waybar")

    def test_same_list_is_byte_identical(self):
        T.write_abbrs(T.read_abbrs(self.p["abbrs"]), self.p["abbrs"])
        self.assertEqual(self.read("abbrs"), self.orig["abbrs"])

    def test_edit_remove_add(self):
        a = T.read_abbrs(self.p["abbrs"])
        a = [(w, "git status -sb" if w == "gs" else e) for w, e in a if w != "gp"]
        a.append(("dash", "~/.config/taskbar/dashboard --toggle"))
        T.write_abbrs(a, self.p["abbrs"])
        added, removed = self.diff("abbrs")
        self.assertEqual(sorted(added), ["    abbr -a dash '~/.config/taskbar/dashboard --toggle'",
                                         "    abbr -a gs 'git status -sb'"])
        self.assertEqual(sorted(removed), ["    abbr -a gp  git push", "    abbr -a gs  git status"])
        self.assertIn("# the ~/.config dotfiles repository", self.read("abbrs"))
        self.assertEqual(dict(T.read_abbrs(self.p["abbrs"]))["dash"], "~/.config/taskbar/dashboard --toggle")

    def test_remove_all_then_add(self):
        T.write_abbrs([], self.p["abbrs"])
        T.write_abbrs([("x", "echo hi")], self.p["abbrs"])
        self.assertEqual(T.read_abbrs(self.p["abbrs"]), [("x", "echo hi")])

    def test_validation(self):
        for bad in ([("two words", "x")], [("a", "")], [("a", "x"), ("a", "y")], [("a", "x\ny")]):
            with self.assertRaises(B.ConfigError):
                T.write_abbrs(bad, self.p["abbrs"])
        self.assertEqual(self.read("abbrs"), self.orig["abbrs"])

    def test_option_lines_left_alone(self):
        with open(self.p["abbrs"], "a") as fh:
            fh.write("abbr -a --position anywhere -- L '| less'\n")
        before = self.read("abbrs")
        self.assertNotIn("--position", dict(T.read_abbrs(self.p["abbrs"])))
        T.write_abbrs(T.read_abbrs(self.p["abbrs"]) + [("zz", "echo z")], self.p["abbrs"])
        self.assertIn("abbr -a --position anywhere -- L '| less'", self.read("abbrs"))
        self.assertEqual(len(self.read("abbrs").split("\n")), len(before.split("\n")) + 1)

    def test_shadow_warning(self):
        self.assertTrue(T.shadows_command("ls"))
        self.assertFalse(T.shadows_command("zzq-not-a-command"))


def shipped_box(path):
    """Rewrite `path` with the info box body set to the shipped catalog lines (the live file's
    colours and lines are the user's, so tests must not depend on them)."""
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    mods = d["modules"]
    top = next(i for i, m in enumerate(mods) if T._is_border(m, "╭"))
    bot = next(i for i, m in enumerate(mods) if T._is_border(m, "╰"))
    d["modules"] = mods[:top + 1] + [m for _i, _l, m in T.CATALOG] + mods[bot:]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(d, indent=4, ensure_ascii=False) + "\n")


class Fetch(Sandbox):
    def setUp(self):
        super().setUp()
        self.live_ff = self.orig["ff"]
        shipped_box(self.p["ff"])
        self.orig["ff"] = self.read("ff")

    def test_live_file_roundtrips(self):
        """Opening the page and applying with no edit leaves the user's real file as it is."""
        with open(self.p["ff"], "w", encoding="utf-8") as fh:
            fh.write(self.live_ff)
        st = T.read_fetch(self.p["ff"])
        self.assertFalse([l for l in st["lines"] if l["kind"] == "raw"])
        self.assertEqual(T.render_fetch(st, self.p["ff"]), self.live_ff)

    def test_roundtrip_same_json(self):
        st = T.read_fetch(self.p["ff"])
        self.assertEqual(json.loads(T.render_fetch(st, self.p["ff"])), json.loads(self.orig["ff"]))

    def test_line_off_and_on_is_identical(self):
        st = T.read_fetch(self.p["ff"])
        for ln in st["lines"]:
            if ln.get("id") == "mem":
                ln["on"] = False
        T.write_fetch(st, self.p["ff"])
        self.assertNotIn("free -m", self.read("ff"))
        st = T.read_fetch(self.p["ff"])
        self.assertEqual(st["lines"][-1], {"kind": "builtin", "id": "mem", "on": False,
                                           "colours": T.original_colours("mem")})
        # turned on again at its old place
        mem = st["lines"].pop()
        mem["on"] = True
        st["lines"].insert(3, mem)
        T.write_fetch(st, self.p["ff"])
        self.assertEqual(json.loads(self.read("ff")), json.loads(self.orig["ff"]))

    def test_custom_line_is_box_width_and_reads_back(self):
        st = T.read_fetch(self.p["ff"])
        st["lines"].insert(0, {"kind": "custom", "icon": "", "label": "keys", "text": "SUPER+D dashboard"})
        T.write_fetch(st, self.p["ff"])
        st2 = T.read_fetch(self.p["ff"])
        self.assertEqual(st2["lines"][0], {"kind": "custom", "icon": "", "label": "keys",
                                           "text": "SUPER+D dashboard",
                                           "colours": {"icon": "", "label": "", "value": ""}})
        d = json.loads(self.read("ff"))
        d["logo"] = {"type": "none"}                 # whatever logo is live, measure the box alone
        out = T.render_fetch_output(json.dumps(d, ensure_ascii=False))
        plain = "".join(s for s, _f, _b in T.parse_ansi(out))
        rows = [l.rstrip() for l in plain.split("\n") if l.lstrip().startswith(("│", "╭", "╰"))]
        widths = {len(r.strip()) for r in rows}
        self.assertEqual(widths, {T.BOX_W}, rows)
        self.assertTrue(any("SUPER+D dashboard │" in r for r in rows))

    def test_roundtrip_byte_identical(self):
        st = T.read_fetch(self.p["ff"])
        self.assertEqual(T.render_fetch(st, self.p["ff"]), self.orig["ff"])

    def _box_rows(self):
        d = json.loads(self.read("ff"))
        d["logo"] = {"type": "none"}
        out = T.render_fetch_output(json.dumps(d, ensure_ascii=False))
        return out, [l for l in out.split("\n") if "│" in l or "╭" in l or "╰" in l]

    def test_line_colours_write_read_and_render(self):
        st = T.read_fetch(self.p["ff"])
        kern = next(l for l in st["lines"] if l.get("id") == "kernel")
        kern["colours"] = {"icon": "cyan", "label": "brblue", "value": "cyan"}
        st["lines"].insert(0, {"kind": "custom", "icon": "x", "label": "keys", "text": "hello",
                               "colours": {"icon": "", "label": "red", "value": "bryellow"}})
        T.write_fetch(st, self.p["ff"])
        st2 = T.read_fetch(self.p["ff"])
        self.assertEqual(next(l for l in st2["lines"] if l.get("id") == "kernel")["colours"],
                         {"icon": "cyan", "label": "brblue", "value": "cyan"})
        self.assertEqual(st2["lines"][0]["colours"], {"icon": "", "label": "red", "value": "bryellow"})
        self.assertEqual(st2["lines"][0]["text"], "hello")
        out, rows = self._box_rows()
        krow = next(r for r in rows if "kernel" in r)
        self.assertRegex(krow, r"\x1b\[36m.\x1b\[37m  \x1b\[94mkernel")
        self.assertIn("\x1b[36m", krow.split("kernel", 1)[1])
        self.assertTrue(krow.rstrip().endswith("\x1b[39m │\x1b[m"), repr(krow[-30:]))
        crow = next(r for r in rows if "hello" in r)
        self.assertIn("\x1b[31mkeys", crow)
        self.assertIn("\x1b[93m", crow)
        plain = "".join(s for s, _f, _b in T.parse_ansi(out))
        widths = {len(l.strip()) for l in plain.split("\n") if l.lstrip().startswith(("│", "╭", "╰"))}
        self.assertEqual(widths, {T.BOX_W})
        # back to the shipped colours: the file is the original again
        st2["lines"].pop(0)
        next(l for l in st2["lines"] if l.get("id") == "kernel")["colours"] = T.original_colours("kernel")
        T.write_fetch(st2, self.p["ff"])
        self.assertEqual(self.read("ff"), self.orig["ff"])

    def test_hand_set_colour_kept(self):
        d = json.loads(self.orig["ff"])
        top = next(i for i, m in enumerate(d["modules"]) if T._is_border(m, "╭"))
        d["modules"].insert(top + 1, {"type": "custom", "key": "│ {#38;5;200}x{#keys}  mine  ",
                                      "format": "{#38;5;200}                  pink{#output} │"})
        with open(self.p["ff"], "w", encoding="utf-8") as fh:
            fh.write(json.dumps(d, indent=4, ensure_ascii=False) + "\n")
        before = self.read("ff")
        st = T.read_fetch(self.p["ff"])
        self.assertEqual(st["lines"][0]["colours"]["icon"], "{#38;5;200}")
        self.assertEqual(T.render_fetch(st, self.p["ff"]), before)
        labels = dict(T.colour_choices("{#38;5;200}", ""))
        self.assertEqual(labels["{#38;5;200}"], "Hand-set (kept)")

    def test_legacy_keys_return_read_and_rewritten(self):
        st = T.read_fetch(self.p["ff"])
        for ln in st["lines"]:
            if ln.get("id") in ("kernel", "mem"):
                ln["colours"] = {"icon": "cyan", "label": "", "value": "magenta"}
        new = T.render_fetch(st, self.p["ff"])
        legacy = new.replace("{#output} │", "{#keys} │")        # as the first version wrote it
        self.assertNotEqual(new, legacy)
        with open(self.p["ff"], "w", encoding="utf-8") as fh:
            fh.write(legacy)
        st2 = T.read_fetch(self.p["ff"])
        self.assertFalse([l for l in st2["lines"] if l["kind"] == "raw"])
        self.assertEqual(next(l for l in st2["lines"] if l.get("id") == "mem")["colours"]["value"],
                         "magenta")
        T.write_fetch(st2, self.p["ff"])
        self.assertEqual(self.read("ff"), new)

    def test_hand_edited_legacy_line_kept_as_written(self):
        d = json.loads(self.orig["ff"])
        top = next(i for i, m in enumerate(d["modules"]) if T._is_border(m, "╭"))
        odd = {"type": "command", "key": "│ x  odd   ", "text": "echo hi",
               "format": "{#red}{>22}{#keys} │", "keyColor": "blue"}
        d["modules"].insert(top + 1, odd)
        with open(self.p["ff"], "w", encoding="utf-8") as fh:
            fh.write(json.dumps(d, indent=4, ensure_ascii=False) + "\n")
        st = T.read_fetch(self.p["ff"])
        self.assertEqual(st["lines"][0], {"kind": "raw", "module": odd})

    def test_dot_colours(self):
        pal = T.foot_palette()
        self.assertEqual(T.colour_hex("{#91}", pal), pal[9])
        self.assertIsNotNone(T.colour_hex("{#38;5;200}", pal))
        self.assertEqual(T.colour_hex("{$2}", pal, ["\x1b[37m", "\x1b[38;5;16m"]), "000000")
        self.assertIsNone(T.colour_hex("", pal))
        self.assertEqual(T.key_hex(pal, self.p["ff"]), pal[7])      # display.color "white"

    def test_unknown_colour_rejected(self):
        st = T.read_fetch(self.p["ff"])
        st["lines"][0]["colours"]["value"] = "pink; rm"
        self.assertIn("colour", T.validate_fetch(st))
        with self.assertRaises(B.ConfigError):
            T.write_fetch(st, self.p["ff"])
        self.assertEqual(self.read("ff"), self.orig["ff"])

    def test_original_colour_offered_back(self):
        vals = [v for v, _l in T.colour_choices("cyan", T.original_colours("kernel")["icon"])]
        self.assertEqual(vals[0], "")
        self.assertIn("{$2}", vals)
        self.assertEqual(len(vals), 18)

    def test_too_long_custom_rejected(self):
        st = T.read_fetch(self.p["ff"])
        st["lines"].append({"kind": "custom", "icon": "x", "label": "toolong!", "text": "t"})
        with self.assertRaises(B.ConfigError):
            T.write_fetch(st, self.p["ff"])
        self.assertEqual(self.read("ff"), self.orig["ff"])

    def test_logo_builtin_colour_gap(self):
        st = T.read_fetch(self.p["ff"])
        st.update(logo="builtin:arch_small", logo_color="brcyan", logo_gap=3)
        T.write_fetch(st, self.p["ff"])
        d = json.loads(self.read("ff"))
        self.assertEqual(d["logo"], {"type": "builtin", "source": "arch_small",
                                     "padding": {"right": 3}, "color": {"1": "light_cyan"}})
        st2 = T.read_fetch(self.p["ff"])
        self.assertEqual((st2["logo"], st2["logo_color"], st2["logo_gap"]), ("builtin:arch_small", "brcyan", 3))

    def test_custom_logo_file_copied_in(self):
        src = os.path.join(self.tmp, "mine.txt")
        with open(src, "w") as fh:
            fh.write("  /\\\n /  \\\n")
        st = dict(T.read_fetch(self.p["ff"]), logo="file:" + src)
        T.write_fetch(st, self.p["ff"])
        self.assertTrue(os.path.isfile(os.path.join(T.LOGOS, "mine.txt")))
        self.assertEqual(json.loads(self.read("ff"))["logo"]["source"], "~/.config/fastfetch/logos/mine.txt")

    def test_braces_rejected(self):
        st = T.read_fetch(self.p["ff"])
        st["lines"].append({"kind": "custom", "icon": "", "label": "x", "text": "a {{b}}"})
        self.assertIn("{", T.validate_fetch(st))

    def test_other_colour_slots_kept(self):
        d = json.loads(self.orig["ff"])
        d["logo"]["color"] = {"1": "cyan", "2": "red"}
        with open(self.p["ff"], "w") as fh:
            json.dump(d, fh, indent=4, ensure_ascii=False)
        st = T.read_fetch(self.p["ff"])
        st["logo_color"] = "default"
        self.assertEqual(json.loads(T.render_fetch(st, self.p["ff"]))["logo"]["color"], {"2": "red"})
        st["logo_color"] = "brgreen"
        self.assertEqual(json.loads(T.render_fetch(st, self.p["ff"]))["logo"]["color"],
                         {"1": "light_green", "2": "red"})

    def test_hand_edited_logo_untouched(self):
        d = json.loads(self.orig["ff"])
        d["logo"] = {"type": "kitty", "source": "/x.png", "color": {"1": "red"}}
        with open(self.p["ff"], "w") as fh:
            json.dump(d, fh, indent=4, ensure_ascii=False)
        st = T.read_fetch(self.p["ff"])
        self.assertTrue(st["logo"].startswith("raw:"))
        st["logo_gap"] = 9
        self.assertEqual(json.loads(T.render_fetch(st, self.p["ff"]))["logo"], d["logo"])

    def test_logo_same_name_other_art_not_reused(self):
        src_dir = os.path.join(self.tmp, "pick")
        os.makedirs(src_dir)
        src = os.path.join(src_dir, "predator.txt")          # same name as the shipped logo
        with open(src, "w") as fh:
            fh.write("different art\n")
        T.write_fetch(dict(T.read_fetch(self.p["ff"]), logo="file:" + src), self.p["ff"])
        self.assertEqual(json.loads(self.read("ff"))["logo"]["source"],
                         "~/.config/fastfetch/logos/predator-2.txt")
        with open(os.path.join(T.LOGOS, "predator.txt")) as fh:
            self.assertNotEqual(fh.read(), "different art\n")

    def test_checker_failure_rolls_back(self):
        old = self.read("ff")
        with self.assertRaises(B.ConfigError):
            T.checked_write(self.p["ff"], old, "{ not json", ["fastfetch", "-c", "{}", "--pipe", "true"])
        self.assertEqual(self.read("ff"), old)

    def test_comments_refused(self):
        with open(self.p["ff"], "a") as fh:
            fh.write("// note\n")
        with self.assertRaises(B.ConfigError):
            T.read_fetch(self.p["ff"])


class Keys(Sandbox):
    def test_read_live_defaults(self):
        self.assertEqual(T.read_key("$mainMod", self.p["keys"]), "design")
        self.assertEqual(T.read_key("$mainMod SHIFT", self.p["keys"]), "plain")

    def test_swap_and_off(self):
        T.write_key("$mainMod", "plain", self.p["keys"])
        T.write_key("$mainMod SHIFT", "off", self.p["keys"])
        added, _removed = self.diff("keys")
        self.assertEqual(sorted(added), sorted([
            "bind = $mainMod, Return, exec, env TERMINAL_PLAIN=1 $terminal    #: [Applications] Terminal without the logo + info box",
            "# bind = $mainMod SHIFT, Return, exec, env TERMINAL_PLAIN=1 $terminal    #: [Applications] Terminal without the logo + info box"]))
        self.assertEqual(T.read_key("$mainMod SHIFT", self.p["keys"]), "off")
        T.write_key("$mainMod SHIFT", "plain", self.p["keys"])
        T.write_key("$mainMod", "design", self.p["keys"])
        self.assertEqual(self.read("keys"), self.orig["keys"])


class Ansi(unittest.TestCase):
    def test_sgr(self):
        segs = T.parse_ansi("\x1b[m\x1b[1m\x1b[36mA\x1b[38;5;17mB\x1b[34;1mC\x1b[mD\x1b[38;2;1;2;3mE")
        self.assertEqual(segs, [("A", 6, True), ("B", 17, True), ("C", 4, True), ("D", None, False),
                                ("E", "010203", False)])

    def test_256(self):
        pal = T.foot_palette()
        self.assertEqual(T.colour_256(16, pal), "000000")
        self.assertEqual(T.colour_256(17, pal), "00005f")
        self.assertEqual(T.colour_256(232, pal), "080808")


if __name__ == "__main__":
    unittest.main()
