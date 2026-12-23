"""Theme design layer: the shape and accent of the active look, for the hand-built GTK tools.

The theme engine (themes.py) swaps colour literals in place, which gets the hues right but
nothing else: every tool kept Default's rounded corners and neutral chrome, the accent never
appeared, and fx glow stopped at the window borders. This module derives the rest from the theme
JSON that already exists (``style.rounding``, ``border_active``, ``fx.glow``, ``bg``/``fg``) and
applies it when a tool LOADS its stylesheet, the same idea as the dashboard's ``derive_css()``:

    css = design.derive(open(CSS_PATH).read(), "dashboard")
    provider.load_from_string(css)

* the shipped style.css files stay the single source and are never edited, so they need no
  ``themes.py rebase``;
* every colour here is computed from the palette, never written into a themed file;
* on **Default** everything is a no-op: ``derive()`` returns its input unchanged and the colour
  helpers return their fallbacks, so Default renders exactly as it did before this layer.

Read once per process (the tools are restarted or re-derive their CSS when the look changes).
"""
from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.append(HERE)                 # appended: never shadow a tool's own modules

SHARP = 2                     # theme rounding at or below this: corners go square everywhere

_cache: dict | None = None


def active() -> dict | None:
    """The active look's design tokens, or None on Default (or when anything cannot be read --
    a broken theme file must never stop a tool from opening)."""
    global _cache
    if _cache is None:
        _cache = _load() or {}
    return _cache or None


def reset() -> None:
    """Forget the cached look (a long-lived window re-deriving after a theme switch)."""
    global _cache
    _cache = None


def _load() -> dict | None:
    try:
        import themes
        name = themes.current()
        if name == "default":
            return None
        meta = themes.theme_meta(name)
        if meta.get("placeholder"):
            return None
        pal = themes.load_palette(name)
        if pal is None:
            return None
        orig = (themes._load(themes.STATE_FILE, {}).get("original") or {}).get("style") or {}
        style = {**orig, **(meta.get("style") or {})}
        base = float(orig.get("rounding") or 11) or 11.0
        fx = meta.get("fx") or {}
        glow = fx.get("glow") or {}
        accent = pal["border_active"]
        return {
            "name": name,
            "pal": pal,
            "dark": bool(meta.get("dark", True)),
            "rounding": float(style.get("rounding", base)),
            "k": float(style.get("rounding", base)) / base,
            "accent": accent,
            "on_accent": _on(accent, pal),
            "glow": pal.get(glow.get("color", "amber"), accent) if glow.get("enabled") else None,
            "glow_px": max(6, min(14, int(glow.get("range", 24)) // 3)),
            "css": themes.css_rgba,
            "mix": themes.mix,
        }
    except Exception as e:              # never stop a tool from opening -- but say why it looks plain
        print(f"design.py: look not applied ({type(e).__name__}: {e})", file=sys.stderr)
        return None


def _lum(rgb) -> float:
    def lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _on(colour, pal):
    """Text on a filled accent: whichever of the theme's bg and fg reads better on it (a fixed
    luminance cut-off picked fg on Tron Red's accent, 3.1:1, where bg gives 5.5:1)."""
    return max((pal["bg"], pal["fg"]), key=lambda c: _contrast(colour, c))


# ---------------------------------------------------------------- stylesheet ----

def load(provider, path: str, surface: str) -> None:
    """Read ``path``, derive it for the active look and load it into ``provider``. Re-reads the
    look every time, so calling it again after a theme switch picks up the new one."""
    reset()
    with open(path, encoding="utf-8") as fh:
        provider.load_from_string(derive(fh.read(), surface))


_RADIUS = re.compile(r"(border-radius:\s*)([^;}]+)")
_PX = re.compile(r"(\d+(?:\.\d+)?)px")


def _scale_radii(css: str, d: dict) -> str:
    k, sharp = d["k"], d["rounding"] <= SHARP

    def one(m):
        v = float(m.group(1))
        n = 0 if sharp else round(v * k)
        return f"{n}px"
    return _RADIUS.sub(lambda m: m.group(1) + _PX.sub(one, m.group(2)), css)


def derive(css: str, surface: str) -> str:
    """``css`` reshaped for the active look, plus its accent overlay for ``surface``
    (``dashboard`` -- also the Tasks page, it shares style.css --, ``settings``, ``panel``,
    ``popover``). Unchanged on Default."""
    d = active()
    if not d:
        return css
    return _scale_radii(css, d) + "\n/* --- design layer (controlpanel/design.py) --- */\n" + \
        _overlay(surface, d)


def _tokens(d: dict) -> dict:
    c, A, pal = d["css"], d["accent"], d["pal"]
    sharp = d["rounding"] <= SHARP
    glow = (f"0 0 {d['glow_px']}px {c(d['glow'], 0.45)}" if d["glow"] else "none")
    soft_glow = (f"0 0 {max(4, d['glow_px'] // 2)}px {c(d['glow'], 0.30)}" if d["glow"] else "none")
    return {
        "A": c(A, 1), "A_on": c(d["on_accent"], 1),
        "A08": c(A, 0.08), "A12": c(A, 0.12), "A18": c(A, 0.18), "A28": c(A, 0.28),
        "A40": c(A, 0.40), "A55": c(A, 0.55),
        "A_hi": c(d["mix"](A, pal["fg"], 0.25), 1),
        "A_tint": c(d["mix"](pal["fg"], A, 0.40), 1),      # sub-headings: fg leaning to the accent
        "FG": c(pal["fg"], 1),
        # dividers: sharp looks (Cyberpunk, Matrix, Tron) are drawn with lines, so theirs are stronger
        "EDGE": c(A, 0.30 if sharp else 0.18), "EDGE_SOFT": c(A, 0.20 if sharp else 0.12),
        "GLOW": glow, "SOFT": soft_glow,
    }


_DASHBOARD = """
.dash-section-title { color: {A}; }
.dash-link:hover .dash-section-title { color: {A_hi}; }
.dash-sub { color: {A_tint}; }
.dash-link:hover .dash-sub { color: {A}; }
.dash-rail { border-right-color: {EDGE}; }
.dash-head { border-bottom-color: {EDGE}; }
.dash-right { border-left-color: {EDGE_SOFT}; }
separator.dash-rule { background: {EDGE_SOFT}; }
.dash-subhead { border-bottom-color: {EDGE}; }
button.dash-nav.active { color: {A}; background: {A12}; border-color: {A40}; box-shadow: {GLOW}; }
button.dash-nav:hover { color: {A_hi}; }
.dash-segs { border-color: {A28}; }
.dash-tag { border-color: {A28}; }
popover.dash-tip > contents { border-color: {A40}; }
entry:focus-within { border-color: {A55}; outline-color: {A40}; box-shadow: {SOFT}; }
.toolbar { border-bottom-color: {EDGE}; }
"""

_SETTINGS = """
.cp stacksidebar, .cp .looklist { border-right-color: {A18}; }
.cp stacksidebar row:selected, .cp .looklist row:selected {
  background: {A12}; box-shadow: inset 2px 0 {A}; }
.cp .section-title { color: {A}; }
.cp .setting { border-color: {A12}; }
.cp .footer { border-top-color: {A18}; }
.cp button:hover { border-color: {A40}; }
.cp switch:checked { background: {A}; }
.cp switch:checked slider { background: {A_on}; }
.cp button.primary { background: {A}; color: {A_on}; box-shadow: {SOFT}; }
.cp button.primary:hover { background: {A_hi}; }
.cp button.theme-card.current, .cp .tile.member, .cp button.mode-on {
  border-color: {A}; background: {A12}; box-shadow: {SOFT}; }
.cp .tag { color: {A}; }
.cp entry:focus-within, .cp spinbutton:focus-within { border-color: {A55}; outline-color: {A40}; box-shadow: {SOFT}; }
"""

_PANEL = """
.card { border-color: {A55}; }
.card .title { color: {A}; }
.row.active { background: {A12}; box-shadow: inset 2px 0 {A}; }
button.pill:hover { border-color: {A40}; }
button.pill.accent { border-color: {A}; color: {A}; }
separator { background: {A18}; }
entry:focus-within { border-color: {A55}; outline-color: {A40}; box-shadow: {SOFT}; }
.keys-cat { color: {A}; }
"""

_SURFACES = {"dashboard": _DASHBOARD, "settings": _SETTINGS, "panel": _PANEL, "popover": _PANEL}


def _overlay(surface: str, d: dict) -> str:
    t = _tokens(d)
    text = _SURFACES.get(surface, "")
    return re.sub(r"\{(\w+)\}", lambda m: t.get(m.group(1), m.group(0)), text)


# ------------------------------------------------------- Python-drawn colours ----

def chart(fallback):
    """A chart neutral (track, grid, bar-off, empty cell) as cairo floats: the theme's fg at the
    fallback's own alpha, instead of the accent-tinted edge colour (which turned brown on a dark
    violet ground). The fallback, unchanged, on Default."""
    d = active()
    if not d or len(fallback) != 4:
        return fallback
    return (*d["pal"]["fg"], fallback[3])


def fg(fallback=(1.0, 1.0, 1.0)):
    """The theme's foreground as cairo floats (for overlays drawn 'in white' on a dark theme)."""
    d = active()
    return tuple(d["pal"]["fg"]) if d else fallback


def bg(fallback=(0.0, 0.0, 0.0)):
    """The theme's background as cairo floats (backings drawn 'in black' on a dark theme)."""
    d = active()
    return tuple(d["pal"]["bg"]) if d else fallback


def accent_hex(fallback: str) -> str:
    d = active()
    return "#" + _hex(d["accent"]) if d else fallback


def on_accent_hex(fallback: str) -> str:
    d = active()
    return "#" + _hex(d["on_accent"]) if d else fallback


def _hex(rgb) -> str:
    return "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in rgb)


# ------------------------------------------------------------ third-party GTK ----

def gtk_app_css() -> str:
    """The block for ~/.config/gtk-{3,4}.0/gtk.css (libadwaita / adw-gtk3 named colours): the
    accent is the look's own (the literal mapping gave Cyberpunk cyan, not its yellow), and
    cards / headerbars / popovers sit a step above the window so they do not read as flat.
    Empty on Default."""
    d = active()
    if not d:
        return ""
    pal, m = d["pal"], d["mix"]
    step = 1 if d["dark"] else -1

    def c(rgb):
        return "#" + _hex(rgb)
    raised = (lambda t: m(pal["bg"], pal["fg"], t)) if step > 0 else (lambda t: m(pal["bg"], (0, 0, 0), t))
    return (
        f"@define-color accent_color {c(d['accent'])};\n"
        f"@define-color accent_bg_color {c(d['accent'])};\n"
        f"@define-color accent_fg_color {c(d['on_accent'])};\n"
        f"@define-color headerbar_bg_color {c(raised(0.035))};\n"
        f"@define-color card_bg_color {c(raised(0.05))};\n"
        f"@define-color popover_bg_color {c(raised(0.06))};\n"
        f"@define-color dialog_bg_color {c(raised(0.04))};\n"
    )
