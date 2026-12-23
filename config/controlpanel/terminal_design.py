"""Terminal startup design: what SUPER+Enter shows, as data the Settings → Terminal page edits.

Native files stay the truth (same rule as backends.py):
  fish/conf.d/terminal-design.fish   `set -g td_*` values: prompt text/colours, show the box
  fish/functions/fish_prompt.fish    the prompt code (reads td_*; never edited here)
  fish/conf.d/abbreviations.fish     `abbr -a WORD EXPANSION` command short-words
  fastfetch/config.jsonc             logo + the ╭──╮ info box
  hypr/conf.d/keybinds.conf          SUPER+Enter / SUPER+SHIFT+Enter

Every write goes through backends._write (session backup + atomic replace) and is then checked
by the program that will read it (fish -n, fastfetch); a rejected file is put back.

The preview half (draft_*, render_*, parse_ansi, foot_palette) builds the same files in a temp
dir and runs the real fastfetch / fish_prompt on them, so the preview is the real output.
No GTK in this module: tests import it directly.
"""

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile

import backends as B

HOME = os.path.expanduser("~")
FISH = os.path.join(B.CONF, "fish")
DESIGN = os.path.join(FISH, "conf.d", "terminal-design.fish")
ABBRS = os.path.join(FISH, "conf.d", "abbreviations.fish")
PROMPT = os.path.join(FISH, "functions", "fish_prompt.fish")
FF = os.path.join(B.CONF, "fastfetch", "config.jsonc")
LOGOS = os.path.join(B.CONF, "fastfetch", "logos")
KEYS = os.path.join(B.CONF, "hypr", "conf.d", "keybinds.conf")
FOOT = os.path.join(B.CONF, "foot", "foot.ini")

ANSI = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]
COLOURS = ANSI + ["br" + c for c in ANSI]          # fish set_color names, palette slots 0-15
COLOUR_LABELS = {c: c.capitalize() for c in ANSI}
COLOUR_LABELS.update({"br" + c: "Bright " + c for c in ANSI})
COLOUR_LABELS["brblack"] = "Grey (bright black)"

# td_* variables: (name, kind, default = the original design)
DESIGN_VARS = [
    ("td_show_box", "bool", "yes"),
    ("td_prompt_icon", "text", "󰣇"),
    ("td_prompt_label", "text", "ARCH"),
    ("td_prompt_symbol", "text", "❯"),
    ("td_prompt_git", "bool", "yes"),
    ("td_c_frame", "colour", "brblack"),
    ("td_c_icon", "colour", "cyan"),
    ("td_c_label", "colour", "black"),
    ("td_c_user", "colour", "white"),
    ("td_c_path", "colour", "blue"),
    ("td_c_symbol", "colour", "green"),
]


# ------------------------------------------------------------------ fish quoting
def fish_quote(s):
    return "'" + str(s).replace("\\", "\\\\").replace("'", "\\'") + "'"


def fish_tokens(text):
    """Split a fish argument list the way fish would (quotes, backslashes, # comment).
    Enough for `set -g` values and `abbr -a` lines; no variable or command expansion."""
    out, cur, have, i, n = [], [], False, 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t":
            if have:
                out.append("".join(cur))
                cur, have = [], False
            i += 1
        elif c == "#" and not have:
            break
        elif c == "'":
            have, i = True, i + 1
            while i < n and text[i] != "'":
                if text[i] == "\\" and i + 1 < n and text[i + 1] in "\\'":
                    i += 1
                cur.append(text[i])
                i += 1
            i += 1
        elif c == '"':
            have, i = True, i + 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n and text[i + 1] in '\\"$':
                    i += 1
                cur.append(text[i])
                i += 1
            i += 1
        elif c == "\\" and i + 1 < n:
            cur.append(text[i + 1])
            have, i = True, i + 2
        else:
            cur.append(c)
            have, i = True, i + 1
    if have:
        out.append("".join(cur))
    return out


def checked_write(path, old, new, check):
    """Write `new` (backed up first), run `check` (argv with {} = path); on failure put `old`
    back and raise ConfigError with the checker's last line."""
    if new == old:
        return
    B._write(path, new)
    cmd = [path if a == "{}" else a for a in check]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    err = r.returncode != 0 or "Error:" in (r.stderr or "")
    if err:
        B._write(path, old)
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise B.ConfigError(f"{os.path.basename(check[0])} rejected it: "
                            + (msg[-1] if msg else "invalid"))


# ------------------------------------------------------------------ fish variables
class FishVar(B.Backend):
    """`set -g NAME 'value'` in a fish file, rewritten in place. bools: true/false <-> yes/no."""

    def __init__(self, path, name, bools=False):
        self.path, self.name, self.bools, self.files = path, name, bools, (path,)
        self._rx = rf"(?m)^([ \t]*set -g {re.escape(name)}[ \t]+)(.*?)[ \t]*$"

    def get(self):
        m = re.search(self._rx, B._read(self.path))
        if not m:
            raise B.ConfigError(f"{self.name} not found")
        v = " ".join(fish_tokens(m.group(2)))
        if self.bools:
            return "false" if v.lower() in ("no", "false", "0", "off") else "true"
        return v

    def set(self, value):
        if self.bools:
            value = "yes" if B.to_bool(value) else "no"
        if "\n" in str(value):
            raise B.ConfigError("one line only")
        old = B._read(self.path)
        new = B._sub_once(self._rx, lambda m: m.group(1) + fish_quote(value), old)
        checked_write(self.path, old, new, ["fish", "--no-config", "-n", "{}"])


def read_design(path=None):
    """{td_name: value} for every DESIGN_VARS entry; missing ones fall back to the original."""
    path = path or DESIGN
    out = {}
    for name, kind, default in DESIGN_VARS:
        try:
            v = FishVar(path, name).get()
        except (B.ConfigError, OSError):
            v = default
        out[name] = v
    return out


def write_design(values, path=None):
    """Rewrite only the td_* lines whose value changed; one checked write for all of them."""
    path = path or DESIGN
    old = B._read(path)
    new = old
    for name, _kind, _d in DESIGN_VARS:
        if name not in values:
            continue
        rx = rf"(?m)^([ \t]*set -g {re.escape(name)}[ \t]+)(.*?)[ \t]*$"
        m = re.search(rx, new)
        if not m:
            raise B.ConfigError(f"{name} not found in {os.path.basename(path)}")
        if " ".join(fish_tokens(m.group(2))) == str(values[name]):
            continue
        if "\n" in str(values[name]):
            raise B.ConfigError("one line only")
        new = new[:m.start(2)] + fish_quote(values[name]) + new[m.end(2):]
    checked_write(path, old, new, ["fish", "--no-config", "-n", "{}"])


# ------------------------------------------------------------------ abbreviations
# `abbr -a WORD …` only: a line with options (`abbr -a --position anywhere …`) is not ours to
# rewrite, so it is neither listed nor touched
ABBR_LINE = re.compile(r"^([ \t]*)abbr -a[ \t]+([^-\s]\S*)[ \t]+(.*?)[ \t]*$")
WORD_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")


def read_abbrs(path=None):
    """[(word, expansion)] in file order."""
    path = path or ABBRS
    out = []
    for line in B._read(path).split("\n"):
        m = ABBR_LINE.match(line)
        if m:
            out.append((m.group(2), " ".join(fish_tokens(m.group(3)))))
    return out


def validate_abbrs(entries):
    """-> error text or ''."""
    seen = set()
    for word, exp in entries:
        if not WORD_OK.match(word or ""):
            return f"“{word}”: a short-word is letters, digits, _ . - only, no spaces"
        if word in seen:
            return f"“{word}” is listed twice"
        if not (exp or "").strip():
            return f"“{word}” has no command"
        if "\n" in exp:
            return f"“{word}”: one line only"
        seen.add(word)
    return ""


def write_abbrs(entries, path=None):
    """entries: [(word, expansion)] in the wanted order. Unchanged lines (and every comment) stay
    byte-identical; a changed entry is rewritten in place; removed ones are dropped; new ones go
    after the last abbr line (or before the block's `end`)."""
    path = path or ABBRS
    err = validate_abbrs(entries)
    if err:
        raise B.ConfigError(err)
    old = B._read(path)
    lines = old.split("\n")
    current = [(i, ABBR_LINE.match(l)) for i, l in enumerate(lines)]
    current = [(i, m) for i, m in current if m]
    by_word = {m.group(2): (i, m) for i, m in current}
    wanted = dict(entries)
    out, last_abbr, indent = [], None, "    "
    for i, line in enumerate(lines):
        m = ABBR_LINE.match(line)
        if not m:
            out.append(line)
            continue
        indent = m.group(1)
        word = m.group(2)
        if word not in wanted:
            continue                                   # removed
        if " ".join(fish_tokens(m.group(3))) != wanted[word]:
            line = f"{m.group(1)}abbr -a {word} {fish_quote(wanted[word])}"
        out.append(line)
        last_abbr = len(out) - 1
    new_lines = [f"{indent}abbr -a {w} {fish_quote(e)}" for w, e in entries if w not in by_word]
    if new_lines:
        if last_abbr is None:                          # no abbr left: before the block's end
            ends = [k for k, l in enumerate(out) if l.strip() == "end"]
            if not ends:
                raise B.ConfigError("no `if status is-interactive … end` block found")
            last_abbr = ends[-1] - 1
        out[last_abbr + 1:last_abbr + 1] = new_lines
    checked_write(path, old, "\n".join(out), ["fish", "--no-config", "-n", "{}"])


def shadows_command(word):
    """True when `word` is also a real command (the short-word would hide it while typing)."""
    return shutil.which(word) is not None


# ------------------------------------------------------------------ fastfetch
BOX_W = 37            # ╭ + 35 + ╮ ; an info line: "│ " icon "  " label(6) "  " value(22) " │"
LABEL_W, VALUE_W = 6, 22

# The original info lines, exactly as shipped (2026-11-18): a line turned off and on again
# comes back byte-identical. (label shown in the editor, module)
CATALOG = [
    ("kernel", "Kernel version", {"type": "kernel", "key": "│ {$2}{$1}  kernel",
                                  "format": "{$2}{release>22}{$1} │"}),
    ("uptime", "Uptime", {"type": "command", "key": "│   uptime",
                          "text": "uptime -p | cut -d ' ' -f 2-", "format": "{>22} │"}),
    ("shell", "Shell", {"type": "shell", "key": "│ {$2}{$1}  shell ",
                        "format": "{$2}{pretty-name>22}{$1} │"}),
    ("mem", "Memory used", {"type": "command", "key": "│ {$3}{$1}  mem   ",
                            "text": "free -m | awk 'NR==2{printf \"%.2f GiB / %.2f GiB\",$3/1024,$2/1024}'",
                            "format": "{$3}{>22}{$1} │"}),
    ("pkgs", "Installed packages", {"type": "packages", "key": "│   pkgs  ",
                                    "format": "{all>22} │"}),
    ("user", "User name", {"type": "command", "key": "│ {$2}{$1}  user  ",
                           "text": "echo $USER", "format": "{$2}{>22}{$1} │"}),
    ("hname", "Computer name", {"type": "command", "key": "│   hname ",
                                "text": "hostnamectl hostname", "format": "{>22} │"}),
    ("distro", "Distribution", {"type": "os", "key": "│ {$4}\U000f0ec0{$1}  distro",
                                "format": "{$4}{pretty-name>22}{$1} │"}),
]
CATALOG_IDS = [c[0] for c in CATALOG]
CATALOG_LABEL = {c[0]: c[1] for c in CATALOG}

LOGO_BUILTIN = [("builtin:arch", "Arch logo (large)"), ("builtin:arch_small", "Arch logo (small)"),
                ("none", "No logo")]
# fastfetch colour names: our brX = fastfetch light_X (bright_X means bold there)
_FF_COLOUR = {c: c for c in ANSI}
_FF_COLOUR.update({"br" + c: "light_" + c for c in ANSI})
_FF_COLOUR_BACK = {v: k for k, v in _FF_COLOUR.items()}

# ---- line colours. An info line is  "│ " [c]icon[kret] "  " [c]label  |  [c]value[vret] " │"
# where [c] is a fastfetch colour token. [kret] = {#keys} goes back to the key colour (bold kept)
# so the left frame matches; [vret] = {#output} goes back to the output colour (\e[39m when none
# is set), so the right │ matches the uncoloured lines ({#keys} there gave palette white, not the
# terminal foreground). After a shipped {$N} token both are {$1}, as shipped.
# Line state colours: "" = Default (no token), a COLOURS name (-> {#red} / {#light_red}), or a
# raw token kept as it is ({$2} = display.constants[1], as shipped; a hand-written {#38;5;200}).
PARTS = ("icon", "label", "value")
_TOK = r"\{#[0-9a-z_;]+\}|\{\$\d+\}"
_KRET = r"\{\$1\}|\{#keys\}"
_VRET = r"\{\$1\}|\{#output\}|\{#keys\}"       # {#keys}: written by the first version (2026-11-19)
LINE_KEY = re.compile(rf"^│ (?:(?P<ic>{_TOK})(?P<i1>.)(?:{_KRET})|(?P<i2>.))  "
                      rf"(?P<lc>{_TOK})?(?P<lab>.{{{LABEL_W}}})$")
LINE_FMT = re.compile(rf"^(?:(?P<vc>{_TOK})(?P<v1>.*?)(?:{_VRET})|(?P<v2>.*?)) │$")
LEGACY_VRET = re.compile(r"^(\{#[0-9a-z_;]+\}.*)\{#keys\} │$")
RAW_TOK = re.compile(rf"^(?:{_TOK})$")


def _tok(c):
    """line-state colour -> fastfetch token."""
    if not c:
        return ""
    return "{#" + _FF_COLOUR[c] + "}" if c in _FF_COLOUR else c


def _untok(t):
    """fastfetch token -> line-state colour."""
    if not t:
        return ""
    name = t[2:-1] if t.startswith("{#") else None
    return _FF_COLOUR_BACK.get(name, t)


def _wrap(t, s, ret):
    return t + s + ("{$1}" if t.startswith("{$") else ret) if t else s


def line_module(base, icon, label, value, colours=None):
    """The fastfetch module for one info line. `label` is already LABEL_W wide, `value` is the
    padded text or a placeholder like {release>22}; `base` holds type (+ text for commands)."""
    col = {p: _tok((colours or {}).get(p, "")) for p in PARTS}
    out = {"type": base["type"],
           "key": "│ " + _wrap(col["icon"], icon, "{#keys}") + "  " + col["label"] + label}
    out.update({k: v for k, v in base.items() if k != "type"})
    out["format"] = _wrap(col["value"], value, "{#output}") + " │"
    return out


def _modernise(m):
    """A value ending `{#…}…{#keys} │` (the first version's return) reads as `{#output}`, so
    those lines stay ours and the next write fixes their right frame."""
    if isinstance(m, dict) and isinstance(m.get("format"), str):
        lm = LEGACY_VRET.match(m["format"])
        if lm:
            return dict(m, format=lm.group(1) + "{#output} │")
    return m


def parse_line(m):
    """module -> {base, icon, label, value, colours}, or None when it isn't an info line."""
    if not isinstance(m, dict) or not {"type", "key", "format"} <= set(m):
        return None
    k = LINE_KEY.match(str(m["key"]))
    f = LINE_FMT.match(str(m["format"]))
    if not (k and f):
        return None
    return {"base": {a: b for a, b in m.items() if a not in ("key", "format")},
            "icon": k.group("i1") if k.group("ic") else k.group("i2"),
            "label": k.group("lab"),
            "value": f.group("v1") if f.group("vc") else f.group("v2"),
            "colours": {"icon": _untok(k.group("ic")), "label": _untok(k.group("lc")),
                        "value": _untok(f.group("vc"))}}


# catalog parts, derived from the shipped modules (so the icons are never retyped)
CATALOG_PARTS = {}
for _id, _l, _m in CATALOG:
    _p = parse_line(_m)
    assert _p and line_module(_p["base"], _p["icon"], _p["label"], _p["value"], _p["colours"]) == _m, _id
    CATALOG_PARTS[_id] = _p


def builtin_module(bid, colours=None):
    p = CATALOG_PARTS[bid]
    return line_module(p["base"], p["icon"], p["label"], p["value"],
                       p["colours"] if colours is None else colours)


def original_colours(bid):
    return dict(CATALOG_PARTS[bid]["colours"])


def colour_choices(current="", original=""):
    """[(value, label)] for one colour picker: Default, the 16 palette colours, plus the shipped
    colour and a hand-set token when they aren't palette colours (so both can be picked back)."""
    out = [("", "Default")] + [(c, COLOUR_LABELS[c]) for c in COLOURS]
    for raw, label in ((original, "Original (as shipped)"), (current, "Hand-set (kept)")):
        if raw and raw not in [v for v, _l in out]:
            out.append((raw, label))
    return out


def read_constants(path=None):
    """display.constants of config.jsonc (what {$1} {$2} … stand for); [] when unreadable."""
    try:
        return list((_load_ff(path or FF).get("display") or {}).get("constants") or [])
    except (B.ConfigError, OSError):
        return []


def colour_hex(c, pal, constants=()):
    """line-state colour -> 'rrggbb' for showing it in the editor; None = the default colour."""
    if c in COLOURS:
        return pal.get(COLOURS.index(c), "ffffff")
    esc = None
    m = re.fullmatch(r"\{\$(\d+)\}", c or "")
    if m and 0 < int(m.group(1)) <= len(constants):
        esc = constants[int(m.group(1)) - 1]
    m = re.fullmatch(r"\{#([0-9;]+)\}", c or "")       # hand-set SGR numbers, e.g. {#38;5;200}
    if m:
        esc = "\x1b[" + m.group(1) + "m"
    if esc:
        segs = parse_ansi(esc + "x")
        fg = segs[0][1] if segs else None
        if fg is not None:
            return fg if isinstance(fg, str) else colour_256(fg, pal)
    return None


def key_hex(pal, path=None):
    """'rrggbb' of the key colour (display.color, a string or {"keys": …}); None if unknown."""
    try:
        col = (_load_ff(path or FF).get("display") or {}).get("color")
    except (B.ConfigError, OSError):
        return None
    if isinstance(col, dict):
        col = col.get("keys")
    return colour_hex(_FF_COLOUR_BACK.get(col, ""), pal) if isinstance(col, str) else None


def _is_border(m, ch):
    return isinstance(m, dict) and m.get("type") == "custom" and str(m.get("key", "")).startswith(ch)


def custom_module(icon, label, text, colours=None):
    icon = (icon or " ")[:1]
    return line_module({"type": "custom"}, icon, f"{label[:LABEL_W]:<{LABEL_W}}",
                       f"{text[:VALUE_W]:>{VALUE_W}}", colours)


def _load_ff(path):
    text = B._read(path)
    if re.search(r'(?m)^\s*//|/\*', text):
        raise B.ConfigError("config.jsonc has comments; edit it by hand (the panel would drop them)")
    try:
        return json.loads(text)
    except ValueError as e:
        raise B.ConfigError(f"config.jsonc is not valid JSON: {e}")


def logo_choices():
    """[(value, label)]: every *.txt in logos/, then the built-ins."""
    out = []
    try:
        names = sorted(f for f in os.listdir(LOGOS) if f.endswith(".txt"))
    except OSError:
        names = []
    for f in names:
        out.append((f"file:~/.config/fastfetch/logos/{f}", f"{f[:-4].capitalize()} (text art)"))
    return out + LOGO_BUILTIN


def read_fetch(path=None):
    """-> state dict the editor works on (see module doc)."""
    path = path or FF
    d = _load_ff(path)
    logo = d.get("logo", {})
    kind = logo.get("type", "auto")
    if kind == "file":
        lv = "file:" + logo.get("source", "")
    elif kind == "builtin":
        lv = "builtin:" + logo.get("source", "")
    elif kind == "none":
        lv = "none"
    else:
        lv = "raw:" + json.dumps(logo)
    col = (logo.get("color") or {}).get("1")
    mods = d.get("modules", [])
    top = next((i for i, m in enumerate(mods) if _is_border(m, "╭")), None)
    bot = next((i for i, m in enumerate(mods) if _is_border(m, "╰")), None)
    if top is None or bot is None or bot < top:
        raise B.ConfigError("info box borders (╭ … ╰) not found in config.jsonc")
    lines, seen = [], set()
    for orig_m in mods[top + 1:bot]:
        m = _modernise(orig_m)                         # only for matching; raw stays as written
        p = parse_line(m)
        bid = None
        if p:
            bid = next((k for k, c in CATALOG_PARTS.items()
                        if (c["base"], c["icon"], c["label"], c["value"]) ==
                           (p["base"], p["icon"], p["label"], p["value"])), None)
        # ours only if it rebuilds exactly (anything else written by hand is kept as "raw")
        if bid and bid not in seen and builtin_module(bid, p["colours"]) == m:
            seen.add(bid)
            lines.append({"kind": "builtin", "id": bid, "on": True, "colours": p["colours"]})
            continue
        if (p and set(m) == {"type", "key", "format"} and m["type"] == "custom"
                and not any(ch in p[k] for k in ("icon", "label", "value") for ch in "{}")
                and custom_module(p["icon"].strip(), p["label"].rstrip(), p["value"].lstrip(" "),
                                  p["colours"])["key"] == m["key"]):
            lines.append({"kind": "custom", "icon": p["icon"].strip(), "label": p["label"].rstrip(),
                          "text": p["value"].lstrip(" "), "colours": p["colours"]})
        else:
            lines.append({"kind": "raw", "module": orig_m})
    for bid in CATALOG_IDS:
        if bid not in seen:
            lines.append({"kind": "builtin", "id": bid, "on": False, "colours": original_colours(bid)})
    return {"logo": lv, "logo_color": _FF_COLOUR_BACK.get(col, col) if col else "default",
            "logo_gap": int((logo.get("padding") or {}).get("right", 0)), "lines": lines}


def render_fetch(state, path=None):
    """The config.jsonc text for `state`, built on the live file (everything else kept)."""
    path = path or FF
    d = _load_ff(path)
    logo = copy.deepcopy(d.get("logo", {}))
    lv = state["logo"]
    if lv.startswith("file:"):
        logo.update(type="file", source=lv[5:])
    elif lv.startswith("builtin:"):
        logo.update(type="builtin", source=lv[8:])
    elif lv == "none":
        logo = {"type": "none"}
    if lv.startswith(("file:", "builtin:")):           # a hand-edited ("raw:") logo is left alone
        col = logo.get("color") if isinstance(logo.get("color"), dict) else {}
        if state.get("logo_color", "default") == "default":
            col.pop("1", None)
        else:
            c = state["logo_color"]
            col["1"] = _FF_COLOUR.get(c, c)            # other colour slots ("2", …) are kept
        if col:
            logo["color"] = col
        else:
            logo.pop("color", None)
        logo.setdefault("padding", {})["right"] = int(state.get("logo_gap", 0))
    d["logo"] = logo
    mods = d.get("modules", [])
    top = next(i for i, m in enumerate(mods) if _is_border(m, "╭"))
    bot = next(i for i, m in enumerate(mods) if _is_border(m, "╰"))
    body = []
    for ln in state["lines"]:
        if ln["kind"] == "builtin":
            if ln["on"]:
                body.append(builtin_module(ln["id"], ln.get("colours")))
        elif ln["kind"] == "custom":
            body.append(custom_module(ln.get("icon", ""), ln.get("label", ""), ln.get("text", ""),
                                      ln.get("colours")))
        else:
            body.append(ln["module"])
    d["modules"] = mods[:top + 1] + body + mods[bot:]
    return json.dumps(d, indent=4, ensure_ascii=False) + "\n"


def validate_fetch(state):
    for ln in state["lines"]:
        for part, c in (ln.get("colours") or {}).items():
            if part not in PARTS or not (c == "" or c in COLOURS or RAW_TOK.match(str(c))):
                return f"unknown {part} colour “{c}”"
        if ln["kind"] == "custom":
            if len(ln.get("label", "")) > LABEL_W:
                return f"label “{ln['label']}” is longer than {LABEL_W} letters"
            if len(ln.get("text", "")) > VALUE_W:
                return f"text “{ln['text']}” is longer than {VALUE_W} letters"
            if len(ln.get("icon", "")) > 1:
                return "an icon is one character"
            if any(ch in ln.get(k, "") for k in ("icon", "label", "text") for ch in "{}"):
                return "{ and } are not allowed in a line (fastfetch reads them as placeholders)"
    return ""


def write_fetch(state, path=None):
    path = path or FF
    err = validate_fetch(state)
    if err:
        raise B.ConfigError(err)
    lv = state["logo"]
    if lv.startswith("file:"):                         # a picked file outside logos/: copy it in
        src = os.path.expanduser(lv[5:])
        if os.path.dirname(os.path.abspath(src)) != os.path.abspath(LOGOS):
            if not os.path.isfile(src):
                raise B.ConfigError(f"logo file not found: {src}")
            os.makedirs(LOGOS, exist_ok=True)
            stem = os.path.basename(src)
            stem = stem[:-4] if stem.endswith(".txt") else stem
            with open(src, "rb") as fh:
                data = fh.read()
            dest, n = os.path.join(LOGOS, stem + ".txt"), 1
            while os.path.exists(dest):                # same name, other art: never reuse it
                with open(dest, "rb") as fh:
                    if fh.read() == data:
                        break
                n += 1
                dest = os.path.join(LOGOS, f"{stem}-{n}.txt")
            if not os.path.exists(dest):
                shutil.copy(src, dest)
            state = dict(state, logo="file:~/.config/fastfetch/logos/" + os.path.basename(dest))
    old = B._read(path)
    checked_write(path, old, render_fetch(state, path),
                  ["fastfetch", "-c", "{}", "--pipe", "true", "--logo", "none"])


# ------------------------------------------------------------------ terminal keys
KEY_COMBOS = [("$mainMod", "SUPER + Enter"), ("$mainMod SHIFT", "SUPER + SHIFT + Enter")]
KEY_CHOICES = [("design", "Terminal with logo + info box"),
               ("plain", "Plain terminal (prompt only)"), ("off", "Nothing (key unused)")]
_KEY_CMD = {"design": "$terminal", "plain": "env TERMINAL_PLAIN=1 $terminal"}
_KEY_DESC = {"design": "Terminal (foot)", "plain": "Terminal without the logo + info box"}


def _key_rx(mods):
    return re.compile(rf"(?m)^([ \t]*)(#[ \t]*)?(bind[ \t]*=[ \t]*{re.escape(mods)},[ \t]*Return,"
                      rf"[ \t]*exec,[ \t]*)(.*?)([ \t]*#:[ \t]*)((?:\[[^\]]*\][ \t]*)?)(.*)$")


def read_key(mods, path=None):
    path = path or KEYS
    m = _key_rx(mods).search(B._read(path))
    if not m:
        raise B.ConfigError(f"no `bind = {mods}, Return` line")
    if m.group(2):
        return "off"
    cmd = m.group(4).strip()
    return {v: k for k, v in _KEY_CMD.items()}.get(cmd, "other")


def write_key(mods, value, path=None):
    path = path or KEYS
    if value == "other":
        return
    old = B._read(path)
    rx = _key_rx(mods)
    m = rx.search(old)
    if not m:
        raise B.ConfigError(f"no `bind = {mods}, Return` line")
    if value == "off":
        line = f"{m.group(1)}# {m.group(3)}{m.group(4)}{m.group(5)}{m.group(6)}{m.group(7)}"
        if m.group(2):
            line = m.group(0)
    else:
        line = (f"{m.group(1)}{m.group(3)}{_KEY_CMD[value]}{m.group(5)}{m.group(6)}"
                f"{_KEY_DESC[value]}")
    new = old[:m.start()] + line + old[m.end():]
    if new != old:
        B._write(path, new)


# ------------------------------------------------------------------ preview
def draft_design_fish(values):
    return "".join(f"set -g {k} {fish_quote(v)}\n" for k, v in values.items())


def _git_settings():
    """The git-prompt flags from config.fish, so the preview's git part matches."""
    try:
        text = B._read(os.path.join(FISH, "config.fish"))
    except OSError:
        return ""
    return "\n".join(l for l in text.split("\n") if l.startswith("set -g __fish_git_prompt"))


def render_prompt(values, cwd=HOME, timeout=5):
    """Real fish_prompt output (ANSI) for draft td_* values."""
    with tempfile.TemporaryDirectory(prefix="td-preview-") as tmp:
        f = os.path.join(tmp, "design.fish")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(draft_design_fish(values) + _git_settings() + "\n")
        r = subprocess.run(["fish", "--no-config", "-c",
                            f"source {fish_quote(f)}; source {fish_quote(PROMPT)}; fish_prompt"],
                           capture_output=True, text=True, cwd=cwd, timeout=timeout)
        return r.stdout


def render_fetch_output(json_text, cwd=HOME, timeout=8):
    """Real fastfetch output (ANSI) for a draft config. Run from fish so the `shell` line
    reports fish, as it does in a real terminal."""
    with tempfile.TemporaryDirectory(prefix="td-preview-") as tmp:
        f = os.path.join(tmp, "config.jsonc")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(json_text)
        r = subprocess.run(["fish", "--no-config", "-c",
                            f"fastfetch -c {fish_quote(f)} --pipe false"],
                           capture_output=True, text=True, cwd=cwd, timeout=timeout)
        return r.stdout


def foot_palette(path=None):
    """{'background','foreground', 0..15: 'rrggbb', 'alpha': float} from foot.ini [colors-dark]."""
    path = path or FOOT
    pal = {"background": "000000", "foreground": "ffffff", "alpha": 1.0}
    try:
        text = B._read(path)
    except OSError:
        return pal
    sect = re.search(r"(?ms)^\[colors-dark\]\n(.*?)(?=^\[|\Z)", text)
    body = sect.group(1) if sect else ""
    for m in re.finditer(r"(?m)^\s*([a-z]+[0-7]?|alpha)\s*=\s*([0-9a-fA-F.]+)\s*$", body):
        k, v = m.group(1), m.group(2)
        if k == "alpha":
            pal["alpha"] = float(v)
        elif k in ("background", "foreground"):
            pal[k] = v.lower()
        elif k[:-1] in ("regular", "bright"):
            pal[int(k[-1]) + (8 if k.startswith("bright") else 0)] = v.lower()
    return pal


def colour_256(n, pal):
    """Palette index -> 'rrggbb' (0-15 from foot.ini, 16-231 the xterm cube, 232-255 greys)."""
    if n < 16:
        return pal.get(n, "ffffff")
    if n < 232:
        n -= 16
        steps = [0, 95, 135, 175, 215, 255]
        return "%02x%02x%02x" % (steps[n // 36], steps[(n // 6) % 6], steps[n % 6])
    g = 8 + (n - 232) * 10
    return "%02x%02x%02x" % (g, g, g)


_SGR = re.compile(r"\x1b\[([0-9;]*)m")
_OTHER_ESC = re.compile(r"\x1b(\[[0-9;?]*[A-Za-ln-z]|\][^\x07]*\x07|[()][A-Z0-9])")


def parse_ansi(text):
    """-> [(text, fg, bold)] where fg is a palette index, 'rrggbb' or None (= foreground).
    Only colour/bold SGR is kept; other escapes (cursor moves, titles) are dropped."""
    text = _OTHER_ESC.sub("", text)
    out, fg, bold, pos = [], None, False, 0
    for m in _SGR.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], fg, bold))
        pos = m.end()
        codes = [int(c) if c else 0 for c in (m.group(1) or "0").split(";")]
        i = 0
        while i < len(codes):
            c = codes[i]
            if c == 0:
                fg, bold = None, False
            elif c == 1:
                bold = True
            elif c == 22:
                bold = False
            elif 30 <= c <= 37:
                fg = c - 30
            elif 90 <= c <= 97:
                fg = c - 90 + 8
            elif c == 39:
                fg = None
            elif c == 38 and i + 2 < len(codes) and codes[i + 1] == 5:
                fg, i = codes[i + 2], i + 2
            elif c == 38 and i + 4 < len(codes) and codes[i + 1] == 2:
                fg = "%02x%02x%02x" % tuple(codes[i + 2:i + 5])
                i += 4
            i += 1
    if pos < len(text):
        out.append((text[pos:], fg, bold))
    return [s for s in out if s[0]]
