"""Declarative settings. Adding a setting = adding one Setting(...) below.

kind:  spin | switch | choice | file | button
keywords: synonyms for the search box (give them when the common name is not in label/hint)
scale: file value = displayed value * scale  (seconds->minutes: 60, ms->s: 1000)
apply: key into backends.ACTIONS (how the change takes effect)
on_change(value, vals) -> {setting_id: displayed_value} to keep related settings
consistent (e.g. screen-off must stay later than lock).
"""

import os
import sys
from dataclasses import dataclass, field
from typing import Callable, Optional

import backends as B

# the dashboard's own defaults and file location: one definition, shared (stdlib-only module)
sys.path.append(os.path.join(B.CONF, "taskbar"))     # appended: never shadows a controlpanel module
import dashboard_config as DC  # noqa: E402
import nightlight_model as NL  # noqa: E402

HYPR = os.path.join(B.CONF, "hypr")
IDLE = os.path.join(HYPR, "hypridle.conf")
LOCK = os.path.join(HYPR, "hyprlock.conf")
VARS = os.path.join(HYPR, "variables.conf")
HYPRCONF = os.path.join(HYPR, "hyprland.conf")
CURSOR_MOTION_STATE = os.path.expanduser("~/.local/state/cursor-motion/state.json")
# Alt+Tab switcher (hypr/switcher/hypr-switcher re-reads it each time it opens)
ALT_TAB_SETTINGS = os.path.expanduser("~/.config/hypr/switcher/settings.json")
AUTOHIDE_STATE = os.path.expanduser("~/.local/state/waybar-autohide/state.json")
# Quotes: where they show (read live by waybar/scripts/quote.sh); the list itself is
# pages_quotes.py's. QUOTES_STATE env = test sandbox.
QUOTES_STATE = os.environ.get("QUOTES_STATE") or os.path.expanduser("~/.local/state/quotes/state.json")
QUOTE_NOTIFY = os.path.join(B.CONF, "waybar", "scripts", "quote-notify.sh")
QUOTES_KW = "quote quotes motivation motivational phrase saying line"
MAKO = os.path.join(B.CONF, "mako", "config")
MON = os.path.join(HYPR, "scripts", "monitors")
BARPOS = os.path.join(B.CONF, "waybar", "scripts", "bar-position.sh")
# Waybar look engine (2026-12-09): look, size and what shows. bar-look.py keeps the state in
# ~/.local/state/waybar-look/state.json, regenerates look.jsonc + look.css and restarts the bar
# (debounced: dragging a spin restarts it once). See dotfiles/waybar.md › Look engine.
BARLOOK = os.path.join(B.CONF, "waybar", "scripts", "bar-look.py")
PILLFILL = os.path.join(B.CONF, "hypr", "panels", "pill-fill")
# which windows the pill fill paints under; pill-fill re-reads it on change (2026-12-10)
PILLFILL_STATE = (os.environ.get("PILL_FILL_STATE")
                  or os.path.expanduser("~/.local/state/pill-fill/state.json"))
WB_PRESETS = {"small": (38, 13, 20, 12), "medium": (46, 14, 24, 20), "large": (54, 15, 28, 26)}
WB_NUM = ("wb_height", "wb_font", "wb_icon", "wb_spacing")
WB_KW = "waybar bar panel status pill island"


def _wb(key):
    return B.Command([BARLOOK, "get", key], [BARLOOK, "set", key, "{}"])


def _wb_preset_changed(v, vals):
    """Picking a preset shows its four numbers in the rows below (they are written too)."""
    return dict(zip(WB_NUM, WB_PRESETS[v])) if v in WB_PRESETS else {}


def _wb_number_changed(own):
    """Editing a number shows which preset the four now match, or Custom."""
    def on_change(v, vals):
        nums = tuple(round(v) if sid == own else round(vals.get(sid, 0)) for sid in WB_NUM)
        name = next((n for n, p in WB_PRESETS.items() if p == nums), "custom")
        return {"wb_size": name} if vals.get("wb_size") != name else {}
    return on_change


def _wb_show(item, label, hint, kw=""):
    return Setting(f"wb_show_{item}", label, "switch", _wb(f"show.{item}"), apply="applied",
                   hint=hint, keywords=f"{WB_KW} show hide {kw}")
CPU_PSTATE = "/sys/devices/system/cpu/intel_pstate"
BAR_CLOCK = os.path.join(B.CONF, "waybar", "scripts", "phrase.sh")   # draws the bar clock
TIME_KW = "time date clock timezone zone"
# SUPER+Q rules, read by hypr/scripts/claude/close-window; per-app lists: pages_close.py
CLOSE_RULES = os.environ.get("CLOSE_RULES_FILE") or os.path.join(HYPR, "close-rules.json")
CLOSE_CHOICES = [("ask", "Ask first"), ("close", "Close instantly")]
CLOSE_KW = "super q quit kill close exit confirm ask permission prompt question instantly whitelist"


def var(name):
    return B.HyprVar(VARS, name)


@dataclass
class Setting:
    id: str
    label: str
    kind: str
    backend: Optional[B.Backend] = None
    hint: str = ""
    apply: Optional[str] = None
    lo: float = 0
    hi: float = 100
    step: float = 1
    digits: int = 0
    scale: float = 1
    choices: list = field(default_factory=list)   # [(file_value, shown_label)]
    cmd: list = field(default_factory=list)        # for kind == "button"
    on_change: Optional[Callable] = None
    requires: Optional[str] = None   # id of a row that must be "on" (switch on / spin above its
                                     # minimum) for this one to mean anything; greyed out otherwise
    keywords: str = ""               # extra words the Settings search matches; never shown
    advanced: bool = False           # fine-tuning: shown under its section's "More options"
                                     # (or list the id in ADVANCED below)

def find(setting_id):
    """Look up a Setting by id anywhere in PAGES — lets another page (e.g. Profile)
    surface a control that's declared here once, instead of redefining it."""
    for _title, sections in PAGES:
        for _sec, settings in sections:
            for st in settings:
                if st.id == setting_id:
                    return st
    raise KeyError(setting_id)


PROFILES = [("extend-right", "Extend right"), ("extend-left", "Extend left"),
            ("extend-top", "Extend above"), ("extend-bottom", "Extend below"),
            ("external", "External only"), ("laptop", "Laptop only"),
            ("mirror", "Mirror")]
ANCHORS = [(a, a) for a in ("top-right", "top-center", "top-left",
                            "bottom-right", "bottom-center", "bottom-left")]
# Only themes confirmed (2026-09-28) to actually ship cursors/ bitmaps on this
# machine -- most installed icon themes (breeze, breeze-dark, Papirus,
# "default") are icon-only and silently no-op as a cursor theme.
CURSOR_THEMES = [(t, t) for t in (
    "Adwaita", "Moga-Neon-Cyan", "Moga-Neon-Magenta", "Moga-Neon-Blue",
    "Moga-Neon-Green", "Moga-Neon-Purple", "Moga-Neon-PurpleBrighter",
    "Moga-Neon-Yellow", "Moga-Neon-Orange", "Moga-Neon-Red", "Moga-Neon-Rose",
    "Moga-Neon-Sky", "Moga-Neon-Water", "Moga-Neon-Sandy", "Moga-Neon-Butter",
    "Moga-Neon-Olieve",
)]
POWER = [("performance", "Performance"), ("balanced", "Balanced"),
         ("power-saver", "Power saver")]
FOOT = os.path.join(B.CONF, "foot", "foot.ini")
LOOKS = os.path.join(B.CONF, "controlpanel", "looks")
# Monospace families installed on this machine (fc-list :spacing=mono family, 2026-11-18).
# A terminal needs equal-width letters; proportional fonts are left out on purpose.
FOOT_FONTS = [
    ("JetBrainsMono Nerd Font", "JetBrains Mono Nerd Font (icons + ligatures)"),
    ("JetBrainsMono Nerd Font Mono", "JetBrains Mono Nerd Font Mono (small icons)"),
    ("JetBrainsMonoNL Nerd Font", "JetBrains Mono Nerd Font, no ligatures"),
    ("JetBrains Mono", "JetBrains Mono (no icons)"),
    ("DejaVu Sans Mono", "DejaVu Sans Mono"),
    ("Adwaita Mono", "Adwaita Mono"),
    ("Liberation Mono", "Liberation Mono"),
]
FOOT_CURSORS = [("beam", "Thin bar"), ("block", "Block"), ("underline", "Underline"),
                ("hollow", "Outlined block")]
FOOT_BOLD = [("no", "No — bold only"), ("yes", "Yes — bold and brighter"),
             ("palette-based", "Only the 8 palette colours")]


def foot(section, key, **kw):
    return B.FootKey(FOOT, section, key, **kw)


def _lock_changed(v, vals):
    return {"dpms": v + 1} if vals.get("dpms", 0) <= v else {}


def _dpms_changed(v, vals):
    lock = vals.get("lock", 0)
    return {"dpms": lock + 1} if v <= lock else {}


def _pair_clamp(own, other, is_warn):
    """Warning level below critical level, always. If the edit would invert the pair, the edited
    row snaps back to the nearest valid value (one under / one over its partner); the partner is
    never moved. dashboard_config.load() rejects an inverted pair from a hand-edited file too."""
    def on_change(v, vals):
        partner = vals.get(other)
        if partner is None:
            return {}
        bad = v >= partner if is_warn else v <= partner
        if not bad:
            return {}
        return {own: partner - 1 if is_warn else partner + 1}
    return on_change


def _dash_show(key):
    """One "show this part of Overview" switch, from dashboard_config.SECTIONS (the one list the
    dashboard, this page and the tests share). Placed in the Dashboard page next to the part's
    other settings, not in a block of its own."""
    _key, _group, label, what = next(s for s in DC.SECTIONS if s[0] == key)
    return Setting(key, f"Show dashboard section: {label}", "switch",
                   B.JsonKey(DC.PATH, key, DC.DEFAULTS[key]),
                   apply="applied",
                   hint=f"{what}. Hiding only hides it: the space closes up and nothing is "
                        "deleted or stopped that something still showing needs")


# ---------------------------------------------------------------------- Night light helpers
NL_KW = ("night light nightlight blue light filter warm warmth orange yellow hyprsunset redshift "
         "gammastep colour color temperature eye strain sleep evening")


class _NightPreset(B.Backend):
    """Which preset the saved warm temperature matches. Derived, nothing of its own is saved:
    picking a preset writes warm_k through the temperature row (on_change)."""

    def get(self):
        return NL.preset_for(NL.load()["warm_k"])

    def set(self, value):
        pass


def _nl_preset_changed(v, vals):
    return {"nl_warm_k": NL.PRESET_K[v]} if v in NL.PRESET_K else {}


def _nl_k_changed(v, vals):
    return {"nl_preset": NL.preset_for(v)}


PAGES = [
    ("Display", [
        ("Screens › Layout", [
            Setting("profile", "Screen layout profile (extend / mirror / single screen)", "choice",
                    B.Command(["bash", "-c", os.path.join(MON, "monitor-status") +
                               " | sed -n '1s/^Profile : \\([a-z-]*\\).*/\\1/p'"],
                              [os.path.join(MON, "monitor-profile"), "{}"]),
                    apply="applied", choices=PROFILES,
                    hint="'External only' and 'Laptop only' switch a screen off; "
                         "the choice survives reboots",
                    keywords="monitor display external hdmi dual screen arrangement"),
        ]),
        ("Screens › Refresh rate", []),
    ]),
    # Night light (2026-12-12): hyprsunset, through waybar/scripts/nightlight.sh. The saved
    # choices are ~/.local/state/nightlight/state.json (nightlight_model.py); on/off lives in the
    # daemon. Quick Settings' Night light › opens the quick popover (hypr/panels/night.py).
    ("Night light", [
        ("Now › On or off", [
            Setting("nl_on", "Night light on now", "switch",
                    B.Command([NL.SCRIPT, "is-on"], [NL.SCRIPT, "power", "{}"]), apply="applied",
                    hint="warms the colours on every screen; the same switch as the Quick "
                         "Settings tile and a click on the bar's brightness icon",
                    keywords=NL_KW),
        ]),
        ("Warmth › Strength", [
            Setting("nl_preset", "Night light strength preset", "choice", _NightPreset(),
                    apply="nightlight", on_change=_nl_preset_changed,
                    choices=[(pid, f"{lab}  ·  {k} K") for pid, lab, k, _d in NL.PRESETS]
                    + [("custom", "Custom")],
                    hint="picking one sets the temperature below; Medium or Gentle if Strong "
                         "feels too orange", keywords=NL_KW + " preset level"),
            Setting("nl_warm_k", "Night light colour temperature (K)", "spin",
                    B.JsonKey(NL.STATE, "warm_k", NL.DEFAULTS["warm_k"]), apply="nightlight",
                    lo=NL.K_MIN, hi=NL.K_MAX, step=100, on_change=_nl_k_changed,
                    hint="lower = warmer. 6500 K is the screen's normal white; at 3500 K blue is "
                         "cut almost in half. While night light is on the screen follows",
                    keywords=NL_KW + " kelvin degrees"),
        ]),
        ("Warmth › Dimming", [
            Setting("nl_dim", "Night light: also dim the screen (%)", "spin",
                    B.JsonKey(NL.STATE, "dim", NL.DEFAULTS["dim"]), apply="nightlight",
                    lo=NL.DIM_MIN, hi=NL.DIM_MAX, step=5,
                    hint="100 = no dimming. Lowers all colours together, also on the HDMI "
                         "screen (it has no backlight); only while night light is on",
                    keywords=NL_KW + " dim darker gamma brightness hdmi external"),
        ]),
        ("Schedule › Every day", [
            Setting("nl_sched", "Turn night light on and off by itself", "switch",
                    B.JsonKey(NL.STATE, "schedule", False), apply="nightlight",
                    hint="every day at the times below. Switching it on or off by hand holds "
                         "until the next scheduled time; starts at login",
                    keywords=NL_KW + " schedule automatic timer evening night sunset"),
            Setting("nl_on_at", "Night light schedule: turn on at", "choice",
                    B.JsonKey(NL.STATE, "on_at", NL.DEFAULTS["on_at"]), apply="nightlight",
                    choices=NL.time_choices(), requires="nl_sched",
                    keywords=NL_KW + " schedule evening start"),
            Setting("nl_off_at", "Night light schedule: turn off at", "choice",
                    B.JsonKey(NL.STATE, "off_at", NL.DEFAULTS["off_at"]), apply="nightlight",
                    choices=NL.time_choices(), requires="nl_sched",
                    keywords=NL_KW + " schedule morning end"),
        ]),
    ]),
    ("Waybar", [
        ("Look › Style", [
            Setting("wb_look", "Bar style", "choice", _wb("look"), apply="applied",
                    choices=[("pill", "Pill: one floating pill"),
                             ("islands", "Islands: each group floats alone"),
                             ("classic", "Classic bar: a full-width strip")],
                    hint="Pill keeps the clock in the middle of the screen and of the pill; the "
                         "bar restarts (under a second) after a change",
                    keywords=WB_KW + " look style design theme floating strip classic islands"),
        ]),
        # 2026-12-10: the pill fill (hypr/panels/pill-fill) + the window gap, in one place
        ("Look › Windows beside the pill", [
            Setting("wb_pillfill", "Fill beside the pill", "switch",
                    B.Command([PILLFILL, "enabled"], [PILLFILL, "enable", "{}"]),
                    apply="applied",
                    hint="paints each window's frame beside the pill, so the windows look "
                         "like they reach the screen edge (bar at the bottom or the top); "
                         "looks only (can't be clicked), eases "
                         "back in after window animations; about 45 MB and 1 % of one CPU core",
                    keywords=WB_KW + " fill windows beside empty space illusion extend frame"),
            Setting("wb_pillfill_for", "Fill under", "choice",
                    B.JsonKey(PILLFILL_STATE, "windows", "all"), apply="applied",
                    requires="wb_pillfill",
                    choices=[("all", "All windows"),
                             ("apps", "Apps only (not terminals)"),
                             ("terminals", "Terminals only")],
                    hint="which bottom-row windows get the fill when it is on; the others keep "
                         "their own bottom edge. Terminals = foot (and kitty, Alacritty, "
                         "Ghostty, WezTerm… if installed). Takes effect in about 2 seconds",
                    keywords=WB_KW + " fill windows apps terminal foot only which scope"),
            Setting("wb_wingap", "Gap to windows", "spin", _wb("window_gap"), apply="applied",
                    lo=0, hi=20,
                    hint="px between the bar and the windows, on top of Looks › Gap at screen "
                         "edge (so 0 = the same gap as at the screen edges)",
                    keywords=WB_KW + " gap windows space margin distance px"),
        ]),
        ("Size › Preset", [
            Setting("wb_size", "Size", "choice", _wb("size"), apply="applied",
                    choices=[("small", "Small"), ("medium", "Medium"), ("large", "Large"),
                             ("custom", "Custom")],
                    on_change=_wb_preset_changed,
                    hint="each preset sets the four numbers below together; changing one of "
                         "them makes it Custom",
                    keywords=WB_KW + " size small medium large big compact preset scale"),
        ]),
        ("Size › Pixels", [
            Setting("wb_height", "Bar height", "spin", _wb("height"), apply="applied",
                    lo=30, hi=72, on_change=_wb_number_changed("wb_height"),
                    hint="px; the pill floats inside it, a few px off the screen edge",
                    keywords=WB_KW + " height tall thick px pixels"),
            Setting("wb_font", "Text size", "spin", _wb("font_px"), apply="applied",
                    lo=10, hi=20, on_change=_wb_number_changed("wb_font"),
                    hint="px; numbers, clock and icons", keywords=WB_KW + " font text px"),
            Setting("wb_icon", "Ring size", "spin", _wb("icon_px"), apply="applied",
                    lo=14, hi=36, on_change=_wb_number_changed("wb_icon"),
                    hint="px; the AI, RAM, fan, temperature and Pomodoro rings (kept small "
                         "enough to fit the bar)",
                    keywords=WB_KW + " ring icon circle px pixel size"),
            Setting("wb_spacing", "Spacing", "spin", _wb("spacing"), apply="applied",
                    lo=4, hi=48, on_change=_wb_number_changed("wb_spacing"),
                    hint="px between sections; items inside a section get half of it",
                    keywords=WB_KW + " spacing gap padding room air px"),
            Setting("wb_pillw", "Pill width", "spin", _wb("pill_width"), apply="applied",
                    lo=0, hi=1900, step=10,
                    hint="Pill style only: the width at rest. 0 = fit the wider half; a player "
                         "or more workspaces still grow their side outward, the clock stays put",
                    keywords=WB_KW + " pill width wide narrow px"),
        ]),
        ("Text", [
            Setting("wb_tfamily", "Text font", "choice", _wb("font_family"), apply="applied",
                    choices=[("mono", "JetBrains Mono: even, technical"),
                             ("sans", "Adwaita Sans: rounder, like a menu bar")],
                    hint="numbers and words on the bar; icons always come from the Nerd Font. "
                         "Adwaita Sans uses fixed-width digits so numbers don't jiggle",
                    keywords=WB_KW + " font family typeface text mono sans inter"),
            Setting("wb_tweight", "Weight", "choice", _wb("font_weight"), apply="applied",
                    choices=[("regular", "Regular"), ("medium", "Medium"),
                             ("semibold", "SemiBold"), ("bold", "Bold")],
                    hint="how heavy the text is; Medium reads well on the dark pill",
                    keywords=WB_KW + " font weight bold heavy thin text"),
            Setting("wb_soft_units", "Soft units", "switch", _wb("soft_units"), apply="applied",
                    hint="% and °C fainter than the number (same size), so the values lead",
                    keywords=WB_KW + " unit percent degrees dim small text"),
            Setting("wb_clock_emph", "Clock emphasis", "switch", _wb("clock_emphasis"),
                    apply="applied",
                    hint="the time heavier and the date fainter: Wed 9 · 5:04 PM",
                    keywords=WB_KW + " clock time date bold dim text"),
        ]),
        # 2026-12-10: the bar read as dim; these were fixed values before. Theme-safe: they
        # scale the theme's own colours (bar-look.py fade / ground / edge, ring.sh track lift).
        ("Contrast", [
            Setting("wb_faded", "Faded text", "spin", _wb("faded_text"), apply="applied",
                    lo=30, hi=100, step=5,
                    hint="%; units, the date, other workspaces and paused / off items. "
                         "100 = as bright as the numbers; 55 = the old, dim look",
                    keywords=WB_KW + " contrast dim faded grey gray bright readable unit date "
                                     "workspace muted paused"),
            Setting("wb_solid", "Pill solidity", "spin", _wb("pill_solidity"), apply="applied",
                    lo=0, hi=100, step=5,
                    hint="%; how little wallpaper shows through the pill. "
                         "0 = the theme's see-through, 100 = solid",
                    keywords=WB_KW + " contrast opacity opaque transparent see through "
                                     "background ground blur"),
            Setting("wb_light", "Pill lightness", "spin", _wb("pill_lightness"), apply="applied",
                    lo=0, hi=100, step=5,
                    hint="%; lifts the pill's colour so it stands out from a dark wallpaper",
                    keywords=WB_KW + " contrast lighter brighter background ground grey"),
            Setting("wb_edge", "Pill edge", "choice", _wb("pill_edge"), apply="applied",
                    choices=[("off", "Off"), ("faint", "Faint (the theme's)"),
                             ("visible", "Visible"), ("strong", "Strong")],
                    hint="the thin outline around the pill",
                    keywords=WB_KW + " contrast border outline edge hairline"),
            Setting("wb_track", "Ring tracks", "spin", _wb("ring_track"), apply="applied",
                    lo=0, hi=50, step=5,
                    hint="%; the unfilled part of each ring, lightened toward its icon colour. "
                         "0 = the plain dark track",
                    keywords=WB_KW + " contrast ring circle track empty unfilled"),
        ]),
        ("Show on the bar › Status (left of the clock)", [
            _wb_show("workspaces", "Workspaces", "the numbered workspace buttons", "desktops"),
            _wb_show("ai", "Claude usage", "ring in Claude's colour: the session limit used",
                     "claude ai usage limit"),
            _wb_show("ram", "RAM", "blue ring; amber at 80 %, red at 90 %", "memory"),
            _wb_show("fan", "Fan", "blue ring: the fan speed NBFC asks for", "nbfc cooling"),
            _wb_show("temp", "CPU temperature", "blue ring; amber at 75 °C, red at 85 °C",
                     "temperature heat cpu"),
            _wb_show("pomodoro", "Pomodoro", "ring that empties as the session runs; only "
                     "while one is running", "timer focus"),
        ]),
        ("Show on the bar › Controls (right of the clock)", [
            _wb_show("media", "Media", "the player and its visualiser; only while something "
                     "plays", "music player cava"),
            _wb_show("brightness", "Brightness", "sun icon + % (a moon while night light is on); scroll to change, click for night light", "backlight"),
            _wb_show("wifi", "Wi-Fi", "signal-strength icon; click for the Wi-Fi panel",
                     "network wireless"),
            _wb_show("bluetooth", "Bluetooth", "icon + the headset's battery %; crossed out "
                     "when off", "headset battery"),
            _wb_show("volume", "Volume", "speaker icon by level + %; crossed out when muted",
                     "audio sound mute"),
            _wb_show("alerts", "Mic & screen-share alerts", "appear only while an app records "
                     "the mic or shares the screen", "privacy microphone recording"),
            _wb_show("quicksettings", "Quick Settings", "the Arch logo at the right end: tiles, "
                     "sliders, notifications, updates and a search; amber when updates wait",
                     "arch logo control centre notifications updates search"),
        ]),
        ("Position › Top or bottom", [
            Setting("barpos", "Waybar position", "choice",
                    B.Command([BARPOS, "get"], [BARPOS, "{}"]), apply="applied",
                    choices=[("top", "Top"), ("bottom", "Bottom")],
                    hint="the bar restarts (about half a second) — also: double-click "
                         "the clock",
                    keywords="waybar top bottom panel"),
        ]),
        ("Position › Auto-hide", [
            Setting("autohide", "Auto-hide the Waybar status bar", "switch",
                    B.JsonKey(AUTOHIDE_STATE, "enabled", False), apply="applied",
                    hint="the bar hides until the cursor rests at its screen edge, and "
                         "windows use the freed space; the bar restarts (about a second) "
                         "when this changes; waybar/scripts/autohide.sh",
                    keywords="waybar hide panel"),
            Setting("autohide_reveal", "Auto-hidden bar: reveal delay", "spin",
                    B.JsonKey(AUTOHIDE_STATE, "reveal_ms", 150), apply="applied",
                    lo=0, hi=2000, step=50,
                    hint="milliseconds the cursor must rest at the edge before the bar "
                         "shows — raise it if the bar pops up by accident"),
            Setting("autohide_hide", "Auto-hidden bar: hide delay", "spin",
                    B.JsonKey(AUTOHIDE_STATE, "hide_ms", 600), apply="applied",
                    lo=0, hi=5000, step=100,
                    hint="milliseconds after the cursor leaves the bar before it hides"),
            Setting("autohide_edge", "Auto-hidden bar: edge trigger size", "spin",
                    B.JsonKey(AUTOHIDE_STATE, "edge_px", 4), apply="applied",
                    lo=1, hi=40,
                    hint="pixels from the screen edge that count as the reveal zone"),
        ]),
    ]),
    ("Input", [
        ("Pointer › Mouse", [
            Setting("msens", "Mouse & touchpad pointer speed", "spin", var("mouseSensitivity"),
                    apply="hyprland", lo=-1, hi=1, step=0.1, digits=1,
                    hint="0 = default; negative is slower. Applies to every mouse and "
                         "the touchpad",
                    keywords="mouse sensitivity cursor speed"),
            Setting("maccel", "Mouse pointer acceleration", "choice", var("mouseAccelProfile"),
                    apply="hyprland",
                    choices=[("adaptive", "Adaptive"), ("flat", "Flat")],
                    hint="adaptive: a fast flick moves further than a slow drag; "
                         "flat: the same hand movement always moves the same distance "
                         "(steadier aim, good for games)",
                    keywords="mouse sensitivity"),
            Setting("mnat", "Natural scrolling (mouse wheel)", "switch",
                    var("mouseNaturalScroll"), apply="hyprland",
                    hint="reverses the wheel direction; the touchpad has its own switch below",
                    keywords="invert reverse wheel direction"),
            Setting("mscroll", "Mouse wheel scroll speed", "spin", var("mouseScrollFactor"),
                    apply="hyprland", lo=0.1, hi=3, step=0.1, digits=1,
                    hint="1.0 = normal; lower is slower"),
        ]),
        ("Pointer › Touchpad", [
            Setting("tpscroll", "Touchpad: scroll speed", "spin", var("touchpadScrollFactor"),
                    apply="hyprland", lo=0.1, hi=3, step=0.1, digits=1,
                    hint="1.0 = normal; lower is slower",
                    keywords="trackpad"),
            Setting("tptype", "Touchpad: ignore while typing", "switch",
                    var("touchpadDisableTyping"), apply="hyprland",
                    keywords="trackpad palm rejection disable while typing"),
            Setting("tptap", "Touchpad: tap to click", "switch", var("tapToClick"), apply="hyprland",
                    keywords="trackpad click"),
            Setting("tpnat", "Touchpad: natural scrolling", "switch", var("naturalScroll"),
                    apply="hyprland", hint="content follows your fingers",
                    keywords="trackpad invert reverse scroll direction"),
            Setting("tpslide", "Touchpad: 3-finger slide opens the window switcher", "switch",
                    B.JsonKey(ALT_TAB_SETTINGS, "touch_slide", True), apply="applied",
                    hint="slide 3 fingers left/right: the highlight follows them, lift to pick "
                         "(read by hypr-switcher; needs switcher/touch-access.sh once)",
                    keywords="trackpad gesture alt tab window switcher swipe"),
            Setting("tpslidestep", "Touchpad: 3-finger slide distance per window", "spin",
                    B.JsonKey(ALT_TAB_SETTINGS, "touch_step_mm", 20), apply="applied",
                    lo=4, hi=40, step=1, requires="tpslide",
                    hint="millimetres of finger travel to move one window; smaller = faster",
                    keywords="trackpad gesture alt tab sensitivity"),
        ]),
        ("Keyboard › Key repeat", [
            Setting("krate", "Keyboard key repeat rate", "spin", var("repeatRate"),
                    apply="hyprland", lo=5, hi=60, hint="characters per second",
                    keywords="typing"),
            Setting("kdelay", "Keyboard delay before key repeat", "spin", var("repeatDelay"),
                    apply="hyprland", lo=150, hi=1000, step=50, hint="milliseconds",
                    keywords="typing"),
        ]),
        ("Keyboard › Alt+Tab switcher", [
            Setting("alttabsize", "Alt+Tab preview size", "spin",
                    B.JsonKey(ALT_TAB_SETTINGS, "preview_px", 220),
                    apply="applied", lo=120, hi=400, step=20,
                    hint="width of each window's mini preview, in pixels; "
                         "the next Alt+Tab uses it",
                    keywords="window switcher thumbnail alt tab"),
            Setting("alttaball", "Alt+Tab: show windows from all workspaces", "switch",
                    B.JsonKey(ALT_TAB_SETTINGS, "all_workspaces", True),
                    apply="applied",
                    hint="off: only the windows on the workspace you're looking at",
                    keywords="window switcher alt tab"),
        ]),
        ("Cursor › Look", [
            Setting("curtheme", "Mouse cursor theme", "choice", var("cursorTheme"),
                    apply="cursor", choices=CURSOR_THEMES,
                    hint="only themes that actually ship cursor bitmaps are listed — "
                         "most icon themes on this machine don't",
                    keywords="pointer neon moga"),
            Setting("cursize", "Mouse cursor size", "spin", var("cursorSize"),
                    apply="cursor", lo=16, hi=64,
                    hint="standard sizes are 24 / 32 / 48 / 64",
                    keywords="pointer big large"),
        ]),
        ("Cursor › Motion effects", [
            Setting("curpulse", "Cursor breathing (size pulse)", "switch",
                    B.JsonKey(CURSOR_MOTION_STATE, "pulse_enabled", False),
                    apply="applied",
                    hint="cursor slowly grows to 8 px above the size above and back; "
                         "hypr/scripts/cursor-motion-daemon.sh"),
            Setting("curpulsespd", "Cursor breathing period", "spin",
                    B.JsonKey(CURSOR_MOTION_STATE, "pulse_period_seconds", 4),
                    apply="applied", lo=4, hi=10, requires="curpulse",
                    hint="seconds per full breath (grow and shrink back)"),
            Setting("currotate", "Cursor colour rotation", "switch",
                    B.JsonKey(CURSOR_MOTION_STATE, "rotate_enabled", False),
                    apply="applied",
                    hint="cursor cycles through all installed Moga-Neon colours; "
                         "while on, it overrides the Cursor theme above"),
            Setting("currotatespd", "Cursor colour rotation interval", "spin",
                    B.JsonKey(CURSOR_MOTION_STATE, "rotate_interval_seconds", 20),
                    apply="applied", lo=5, hi=120, requires="currotate",
                    hint="seconds per colour"),
        ]),
        ("Cursor › Screen zoom (magnifier)", [
            Setting("curzoom", "Screen zoom factor (1 = off)", "spin",
                    B.BlockKey(HYPRCONF, "cursor", "zoom_factor"),
                    apply="hyprland", lo=1.0, hi=4.0, step=0.1, digits=1,
                    hint="magnifies the whole screen around the cursor (accessibility "
                         "zoom); set back to 1 to turn it off",
                    keywords="magnify accessibility"),
            Setting("curzoomrigid", "Screen zoom: rigid (no smoothing)", "switch",
                    B.BlockKey(HYPRCONF, "cursor", "zoom_rigid"),
                    apply="hyprland", requires="curzoom",
                    hint="off = the zoom eases in/out; on = snaps instantly"),
        ]),
    ]),
    ("Terminal", [
        ("Terminal window (foot) › Text", [
            Setting("tfont", "Terminal font", "choice", B.FootFont(FOOT, "family"),
                    apply="terminal", choices=FOOT_FONTS,
                    hint="Nerd Font versions draw the icons used by the shell prompt and Waybar",
                    keywords="foot typeface monospace console shell"),
            Setting("tsize", "Terminal text size", "spin", B.FootFont(FOOT, "size"),
                    apply="terminal", lo=6, hi=20, step=0.5, digits=1,
                    hint="points; Ctrl + / Ctrl − still zoom one window for a moment",
                    keywords="foot font zoom bigger smaller console shell"),
            Setting("tletter", "Terminal letter spacing", "spin", foot(None, "letter-spacing"),
                    apply="terminal", lo=-2, hi=5, step=0.5, digits=1,
                    hint="points; 0 = the font's own spacing, below 0 packs letters tighter",
                    keywords="foot kerning tracking console"),
            Setting("tline", "Terminal line height", "spin", foot(None, "line-height", unset=0),
                    apply="terminal", lo=0, hi=30, step=0.5, digits=1,
                    hint="points; 0 = the font's own line height",
                    keywords="foot leading line spacing console"),
            Setting("tbold", "Terminal bold text also turns brighter", "choice",
                    foot(None, "bold-text-in-bright"), apply="terminal", choices=FOOT_BOLD,
                    keywords="foot bright colours console"),
        ]),
        ("Terminal window (foot) › Window look", [
            Setting("talpha", "Terminal background opacity", "spin",
                    foot("colors-dark", "alpha", percent=True),
                    apply="terminal", lo=10, hi=100, step=5,
                    hint="percent; 100 = solid, lower lets the wallpaper show through "
                         "(colours themselves follow the active look)",
                    keywords="foot transparency transparent see-through alpha blur console"),
            Setting("tpadx", "Terminal padding left / right", "spin", B.FootPad(FOOT, "x"),
                    apply="terminal", lo=0, hi=60,
                    hint="pixels of empty margin between the window edge and the text",
                    keywords="foot margin border space console"),
            Setting("tpady", "Terminal padding top / bottom", "spin", B.FootPad(FOOT, "y"),
                    apply="terminal", lo=0, hi=60, hint="pixels",
                    keywords="foot margin border space console"),
            Setting("tcolours", "Terminal colours (open Looks)", "button", cmd=[LOOKS],
                    keywords="foot colour color palette theme console"),
            Setting("tpreview", "Open a new terminal to preview", "button", cmd=["foot"],
                    keywords="foot test try console shell"),
        ]),
        ("Terminal window (foot) › Cursor", [
            Setting("tcursor", "Terminal cursor shape", "choice", foot("cursor", "style"),
                    apply="terminal", choices=FOOT_CURSORS,
                    hint="programs such as vim may switch it while they run",
                    keywords="foot caret beam block underline console"),
            Setting("tblink", "Terminal cursor blinks", "switch",
                    foot("cursor", "blink", bools=True), apply="terminal",
                    keywords="foot caret flash console"),
            Setting("tbeam", "Terminal bar-cursor thickness", "spin",
                    foot("cursor", "beam-thickness"), apply="terminal",
                    lo=0.5, hi=5, step=0.5, digits=1,
                    hint="points; only used by the thin-bar shape",
                    keywords="foot caret width console"),
        ]),
        ("Terminal window (foot) › Behaviour", [
            Setting("tscroll", "Terminal scrollback lines", "spin",
                    foot("scrollback", "lines"), apply="terminal",
                    lo=1000, hi=100000, step=1000,
                    hint="how far back you can scroll (Page Up); more uses a little more memory",
                    keywords="foot history buffer console shell"),
            Setting("thidemouse", "Hide the mouse pointer while typing in the terminal", "switch",
                    foot("mouse", "hide-when-typing", bools=True), apply="terminal",
                    keywords="foot cursor pointer console"),
        ]),
    ]),
    ("Notifications", [
        ("Behaviour › Do Not Disturb & timing", [
            Setting("dnd", "Do Not Disturb (silence notifications)", "switch", B.MakoDnd(), apply="applied",
                    hint="notifications are still recorded in history",
                    keywords="dnd mute quiet silent focus"),
            Setting("mto", "Notification display time", "spin",
                    B.IniKey(MAKO, "default-timeout"), apply="mako",
                    lo=1, hi=60, scale=1000, hint="seconds (urgent ones stay until dismissed)",
                    keywords="timeout duration seconds mako"),
            Setting("mmax", "Most notifications on screen at once", "spin",
                    B.IniKey(MAKO, "max-visible"), apply="mako", lo=1, hi=10),
        ]),
        ("Position › Screen corner", [
            Setting("manchor", "Notification screen corner", "choice",
                    B.IniKey(MAKO, "anchor"), apply="mako", choices=ANCHORS,
                    keywords="position placement mako"),
        ]),
        ("Popup look (all apps) › Size", [
            Setting("mwidth", "Notification popup width", "spin", B.IniKey(MAKO, "width"), apply="mako",
                    lo=200, hi=700, step=10, hint="pixels"),
            Setting("mheight", "Notification popup maximum height", "spin", B.IniKey(MAKO, "height"), apply="mako",
                    lo=60, hi=400, step=10, hint="pixels; shorter messages shrink to fit"),
        ]),
        ("Popup look (all apps) › Text & icon", [
            Setting("mfont", "Notification text size", "spin", B.MakoFontSize(MAKO), apply="mako", lo=8, hi=20),
            Setting("micon", "Notification icon size", "spin", B.IniKey(MAKO, "max-icon-size"), apply="mako",
                    lo=16, hi=128, step=8, hint="pixels"),
        ]),
        ("Popup look (all apps) › Border & padding", [
            Setting("mborder", "Notification border thickness", "spin", B.IniKey(MAKO, "border-size"),
                    apply="mako", lo=1, hi=6,
                    hint="apps with their own colour below always use 3"),
            Setting("mpad", "Notification inner padding", "spin", B.IniKey(MAKO, "padding"), apply="mako",
                    lo=4, hi=30),
        ]),
        ("Sounds & apps › Notification sounds and per-app rules", []),
    ]),
    ("Quotes", [
        ("Where they show › Bar, lock screen, notifications", [
            Setting("quotes_source", "What the lock screen and notifications show", "choice",
                    B.JsonKey(QUOTES_STATE, "source", "lessons"), apply="applied",
                    choices=[("lessons", "Your lessons (these quotes until you have 5)"),
                             ("both", "Lessons and quotes, half and half"),
                             ("quotes", "Only the quotes below")],
                    hint="lessons are the Markdown files in the vault's lessons/ folder; "
                         "capture one with SUPER+SHIFT+N",
                    keywords=QUOTES_KW + " lessons lesson source vault inbox"),
            Setting("quotes_bar", "Quotes in the Waybar centre", "choice",
                    B.JsonKey(QUOTES_STATE, "bar", "auto"), apply="applied",
                    choices=[("auto", "Only when the bar isn't auto-hidden"),
                             ("always", "Always (rotating with the time)"),
                             ("never", "Never: the centre is a clock")],
                    hint="an auto-hidden bar is revealed to check the time, so by default it "
                         "shows the time; pointing at the centre always shows it",
                    keywords=QUOTES_KW + " waybar bar centre center clock time rotation"),
            Setting("quotes_lock", "A quote on the lock screen", "switch",
                    B.JsonKey(QUOTES_STATE, "lock", True), apply="applied",
                    hint="a new one under the card each time you lock",
                    keywords=QUOTES_KW + " lock hyprlock"),
            Setting("quotes_notify", "A quote as a notification", "switch",
                    B.JsonKey(QUOTES_STATE, "notify", True), apply="applied",
                    hint="a quiet popup now and then, from the app “Quotes”: give it its own "
                         "sound or mute it under Notifications › per-app rules",
                    keywords=QUOTES_KW + " notification popup toast reminder mako"),
            Setting("quotes_every", "Quote notification every (minutes)", "spin",
                    B.JsonKey(QUOTES_STATE, "notify_min", 60), apply="applied",
                    lo=5, hi=480, step=5, requires="quotes_notify",
                    hint="none while the screen is locked or Do Not Disturb is on",
                    keywords=QUOTES_KW + " interval minutes how often"),
            Setting("quotes_now", "Show a quote notification now", "button",
                    cmd=[QUOTE_NOTIFY, "now"],
                    keywords=QUOTES_KW + " test try"),
        ]),
        ("Your quotes › The list", []),
    ]),
    ("Closing windows", [
        ("SUPER+Q › Default behaviour", [
            Setting("close_default", "SUPER+Q on any other app", "choice",
                    B.JsonKey(CLOSE_RULES, "default", "ask"), apply="applied", choices=CLOSE_CHOICES,
                    hint="apps in the list below can have their own rule", keywords=CLOSE_KW),
            Setting("close_idle", "SUPER+Q on a terminal at its prompt", "choice",
                    B.JsonKey(CLOSE_RULES, "terminal_idle", "close"), apply="applied",
                    choices=CLOSE_CHOICES, hint="the shell is waiting for a command: nothing to lose",
                    keywords=CLOSE_KW + " foot idle fish shell"),
            Setting("close_busy", "SUPER+Q on a terminal running a program", "choice",
                    B.JsonKey(CLOSE_RULES, "terminal_busy", "ask"), apply="applied",
                    choices=CLOSE_CHOICES, hint="programs in the list below can have their own rule",
                    keywords=CLOSE_KW + " foot busy command"),
            Setting("close_claude", "SUPER+Q on a Claude Code window", "choice",
                    B.JsonKey(CLOSE_RULES, "claude", "ask"), apply="applied", choices=CLOSE_CHOICES,
                    hint="closing ends the session; reopen it with claude --resume or /resume",
                    keywords=CLOSE_KW + " claude session"),
        ]),
        ("SUPER+Q › Per-app and per-program rules", []),
    ]),
    ("Lock screen", [
        ("Look (hyprlock) › Wallpaper & blur", [
            Setting("wall", "Lock-screen wallpaper", "file",
                    B.BlockKey(LOCK, "background", "path"), apply="next-lock",
                    hint="image behind the lock card",
                    keywords="background hyprlock image"),
            Setting("blurp", "Lock-screen wallpaper blur passes", "spin",
                    B.BlockKey(LOCK, "background", "blur_passes"), apply="next-lock",
                    lo=0, hi=6, hint="0 = sharp wallpaper",
                    keywords="hyprlock"),
            Setting("blurs", "Lock-screen wallpaper blur size", "spin",
                    B.BlockKey(LOCK, "background", "blur_size"), apply="next-lock",
                    lo=1, hi=20,
                    keywords="hyprlock"),
        ]),
        ("Look (hyprlock) › Failure message, cursor, avatar", [
            Setting("fail", "Lock-screen wrong-password message duration", "spin",
                    B.BlockKey(LOCK, "general", "fail_timeout"), apply="next-lock",
                    lo=0.5, hi=10, step=0.5, digits=1, scale=1000,
                    hint="seconds after a wrong password"),
            Setting("cursor", "Hide the mouse cursor on the lock screen", "switch",
                    B.BlockKey(LOCK, "general", "hide_cursor"), apply="next-lock"),
            Setting("avatar", "Lock-screen profile picture", "file",
                    B.BlockKey(LOCK, "image", "path"), apply="next-lock",
                    hint="circular photo shown above the password field",
                    keywords="avatar photo hyprlock"),
        ]),
    ]),
    ("Sleep & lock", [
        ("Timers › Lock and screen-off", [
            Setting("autolock", "Lock the screen automatically", "switch",
                    B.ListenerEnable(IDLE, "lock-session"), apply="hypridle",
                    hint="off = never locks on its own; the screen-off timer below "
                         "still runs on its own schedule",
                    keywords="idle hypridle"),
            Setting("lock", "Lock the screen after (idle minutes)", "spin",
                    B.ListenerTimeout(IDLE, "lock-session"), apply="hypridle",
                    lo=1, hi=120, scale=60,
                    hint="minutes of no keyboard or mouse input — only while automatic "
                         "locking above is on",
                    on_change=_lock_changed,
                    keywords="idle timeout hypridle"),
            Setting("dpms", "Turn the screens off after (idle minutes)", "spin",
                    B.ListenerTimeout(IDLE, "dpms off"), apply="hypridle",
                    lo=2, hi=180, scale=60,
                    hint="minutes; always later than the lock time",
                    on_change=_dpms_changed,
                    keywords="screen off monitor sleep blank display idle timeout hypridle"),
            Setting("sleeplock", "Lock the screen before suspend / sleep", "switch",
                    B.LineToggle(IDLE, "before_sleep_cmd"), apply="hypridle",
                    hint="closing the lid without a monitor suspends the laptop; "
                         "turn this off and it wakes unlocked",
                    keywords="lid suspend hibernate"),
            Setting("locknow", "Lock the screen now", "button",
                    cmd=["loginctl", "lock-session"],
                    keywords="lock"),
        ]),
    ]),
    ("Performance", [
        ("Power › Profile", [
            Setting("power", "Power profile (performance / balanced / power saver)", "choice",
                    B.Command(["powerprofilesctl", "get"], ["powerprofilesctl", "set", "{}"]),
                    apply="applied", choices=POWER,
                    hint="performance keeps CPU clocks high; power saver extends idle time",
                    keywords="battery performance powerprofilesctl"),
        ]),
        ("Power › CPU limits  ·  asks for your password, resets at reboot", [
            Setting("turbo", "CPU turbo boost", "switch",
                    B.SysfsRoot(os.path.join(CPU_PSTATE, "no_turbo"), invert=True),
                    apply="applied",
                    hint="off = the CPU stays at its base clock: cooler and quieter, slower bursts",
                    keywords="boost clock frequency heat"),
            Setting("maxperf", "Maximum CPU speed limit", "spin",
                    B.SysfsRoot(os.path.join(CPU_PSTATE, "max_perf_pct")),
                    apply="applied", lo=30, hi=100, step=5,
                    hint="percent of full speed the CPU may use; lower = less heat and fan noise",
                    keywords="clock frequency heat fan noise throttle"),
        ]),
    ]),
    # Date & time (2026-12-13): timedatectl (changes go through polkit: the polkit-gnome agent asks
    # for the password) + the clock format of the Waybar clock and the lock screen. The time zone
    # picker is hand-built (pages_system.TimezonePicker: 400+ zones need a search box).
    ("Date & time", [
        ("Time › Automatic", [
            Setting("ntp", "Set the time automatically (network time, NTP)", "switch",
                    B.Command(["timedatectl", "show", "-p", "NTP", "--value"],
                              ["timedatectl", "set-ntp", "{}"], timeout=120),
                    apply="applied",
                    hint="systemd-timesyncd keeps the clock right; changing it asks for your "
                         "password",
                    keywords=TIME_KW + " ntp sync synchronise automatic timesyncd"),
        ]),
        ("Time › Time zone", []),
        ("Clock format › Waybar and lock screen", [
            Setting("clock24", "24-hour clock on the bar and the lock screen", "switch",
                    B.ClockFormat(BAR_CLOCK, LOCK), apply="waybar",
                    hint="off = 12-hour (8:50 PM). Changes the bar clock and the lock-screen "
                         "time; the bar restarts. The dashboard and panels stay 12-hour",
                    keywords=TIME_KW + " 24h 12h am pm format military"),
        ]),
    ]),
    # Ordered like the dashboard itself: the whole window, then each page in rail order, and on
    # Overview its left column top to bottom, then the right column. Titles are full paths
    # ("Overview › System health › CLAUDE view"): pages_dashboard.Layers turns them into
    # headings and region colours, and search results read on their own.
    ("Dashboard", [
        ("Whole dashboard › Start & motion", [
            Setting("dash_autostart", "Open the dashboard at login", "switch",
                    B.JsonKey(DC.PATH, "autostart", DC.DEFAULTS["autostart"]),
                    apply="applied",
                    hint="opens the dashboard and shows it each time you log in (Hyprland runs "
                         "`dashboard --autostart` at startup, and that does nothing while this is "
                         "off). Takes effect at the next login; it never closes an open dashboard. "
                         "The page it shows is the one chosen below"),
            Setting("dash_page", "Dashboard start page", "choice",
                    B.JsonKey(DC.PATH, "default_page", DC.DEFAULTS["default_page"]),
                    apply="applied",
                    choices=[("overview", "Overview"), ("tasks", "Tasks & Pomodoro"),
                             ("routine", "Routine"), ("graph", "Note graph")],
                    hint="used the next time the dashboard starts; it stays open all session, "
                         "so this only matters after it was closed. An explicit "
                         "dashboard --page always wins"),
            Setting("dash_anim", "Dashboard animations", "switch",
                    B.JsonKey(DC.PATH, "animations", DC.DEFAULTS["animations"]),
                    apply="applied",
                    hint="page and view crossfades, chart motion and hover fades; "
                         "applies to the open dashboard within a second"),
        ]),
        ("Whole dashboard › Text & spacing  ·  restart the dashboard to apply", [
            Setting("dash_text", "Dashboard text size", "choice",
                    B.JsonKey(DC.PATH, "text_size", DC.DEFAULTS["text_size"]),
                    apply="applied",
                    choices=[("small", "Small"), ("normal", "Normal (default)"),
                             ("large", "Large")],
                    hint="scales all dashboard text together: headings, tasks, readings, "
                         "calendar and chart labels. Large keeps Overview inside a 1080p "
                         "screen with the bar showing. Takes effect the next time the "
                         "dashboard starts: close it (your close-window bind), then SUPER+D"),
            Setting("dash_density", "Dashboard density (spacing)", "choice",
                    B.JsonKey(DC.PATH, "density", DC.DEFAULTS["density"]),
                    apply="applied",
                    choices=[("normal", "Normal (default)"), ("compact", "Compact")],
                    hint="Compact trims the gaps and padding between sections and rows, never "
                         "the text or the buttons, and gives the freed height to the charts. "
                         "Takes effect the next time the dashboard starts, like Text size"),
            Setting("dash_top_size", "Dashboard top row size (dials & calendar)", "choice",
                    B.JsonKey(DC.PATH, "top_size", DC.DEFAULTS["top_size"]),
                    apply="applied",
                    choices=[("normal", "Normal (default)"), ("small", "Small (8 % smaller)"),
                             ("smaller", "Smaller (15 % smaller)")],
                    keywords="layout size dial ring calendar height balance",
                    hint="shrinks the two ring dials and the consistency calendar together, so the "
                         "top row is shorter and the TODOs, routine and notes below get the height. "
                         "Text stays the same size. No larger option: Overview already fills a "
                         "1080p screen. Takes effect the next time the dashboard starts, like Text size"),
        ]),
        ("Whole dashboard › Layout  ·  applies live", [
            Setting("dash_split_sides", "Dashboard: Personal performance vs System health width", "choice",
                    B.JsonKey(DC.PATH, "split_sides", DC.DEFAULTS["split_sides"]),
                    apply="applied",
                    choices=[("60", "60 : 40  (wider System health)"),
                             ("67", "2/3 : 1/3  (default)"),
                             ("70", "70 : 30  (wider Personal performance)")],
                    keywords="layout width split columns left right balance size",
                    hint="how the page's width is shared between the left side (rings, tasks, focus "
                         "charts) and the right side (System health, Claude, apps). Every column on "
                         "a side grows or shrinks with it"),
        ]),
        ("Overview › Personal performance › Goal rings", [
            _dash_show("show_focus_rings"),
        ]),
        ("Overview › Personal performance › Consistency calendar", [
            _dash_show("show_consistency"),
            Setting("dash_cal_weeks", "Dashboard: consistency calendar range", "choice",
                    B.JsonKey(DC.PATH, "calendar_weeks", str(DC.DEFAULTS["calendar_weeks"])),
                    apply="applied",
                    choices=[("8", "8 weeks"), ("12", "12 weeks (default)"), ("16", "16 weeks")],
                    hint="how many weeks the Focus and Routine calendars cover. 16 weeks "
                         "makes the squares smaller. The Claude calendar stays 12 weeks: its "
                         "record keeps 12"),
        ]),
        ("Overview › Lesson slideshow", [
            _dash_show("show_lesson"),
        ]),
        ("Overview › Personal performance › Task progress", [
            _dash_show("show_task_progress"),
        ]),
        ("Overview › Personal performance › TODOs & Assignments", [
            _dash_show("show_tasks"),
        ]),
        ("Overview › Personal performance › Daily routine", [
            _dash_show("show_routine"),
            Setting("dash_routine_autotick", "Daily routine: tick off after (min of focus)", "spin",
                    B.JsonKey(DC.PATH, "routine_autotick", DC.DEFAULTS["routine_autotick"]),
                    apply="applied", lo=DC.ROUTINE_AUTOTICK_RANGE[0], hi=DC.ROUTINE_AUTOTICK_RANGE[1],
                    step=5,
                    keywords="routine tick check auto automatic done pomodoro focus minutes timer",
                    hint="minutes of Pomodoro focus today on a routine item WITHOUT a timer before it "
                         "ticks itself off (logged time plus the running session). 0 = never. Items "
                         "with a timer still tick only when their whole time is used up. Unticking "
                         "it by hand keeps it unticked for the rest of the day; applies live"),
        ]),
        ("Overview › Personal performance › Notes", [
            _dash_show("show_notes"),
        ]),
        ("Overview › Personal performance › Column widths  ·  TODOs & Assignments | Daily routine | Notes", [
            Setting("dash_split_tasks", "Dashboard: task row column widths", "choice",
                    B.JsonKey(DC.PATH, "split_tasks", DC.DEFAULTS["split_tasks"]),
                    apply="applied",
                    choices=[("equal", "Equal thirds (default)"), ("todos", "Wider TODOs & Assignments"),
                             ("routine", "Wider Daily routine"), ("notes", "Wider Notes")],
                    keywords="layout width columns notes routine todo balance size",
                    hint="the chosen column gets 1.4 × the width of each of the other two (about "
                         "455 px against 325 at Normal); applies live. A hidden column's width goes "
                         "to the ones still showing"),
        ]),
        ("Overview › Personal performance › Focus charts  ·  the daily focus goal is set in the Pomodoro ⚙ panel", [
            _dash_show("show_focus_charts"),
            Setting("dash_split_focus", "Dashboard: focus charts widths", "choice",
                    B.JsonKey(DC.PATH, "split_focus", DC.DEFAULTS["split_focus"]),
                    apply="applied",
                    choices=[("equal", "Equal halves (default)"), ("daily", "Daily focus wider (60 : 40)"),
                             ("daily2", "Daily focus much wider (2 : 1)")],
                    keywords="layout width chart daily weekly balance size bars",
                    hint="how Daily focus and Focus per week share their row. Daily focus has up to "
                         "30 bars against 8 weeks, so it reads better wider; applies live"),
            Setting("dash_focus_extra", "Dashboard: focus charts extra height", "spin",
                    B.JsonKey(DC.PATH, "focus_extra", DC.DEFAULTS["focus_extra"]),
                    apply="applied", lo=DC.FOCUS_EXTRA_RANGE[0], hi=DC.FOCUS_EXTRA_RANGE[1], step=10,
                    keywords="layout height chart focus line level rule balance size",
                    hint="px the focus charts grow above their smallest size, which moves the line "
                         "above them up. The Fans | Power line on the right moves with it, so the two "
                         "stay level. Only as much as the window has spare is used (Large text often "
                         "has none); the height comes from the TODOs, routine and notes row. "
                         "Default 30; applies within a second"),
            Setting("dash_focus_days", "Dashboard: daily focus chart range", "choice",
                    B.JsonKey(DC.PATH, "focus_days", str(DC.DEFAULTS["focus_days"])),
                    apply="applied",
                    choices=[("7", "7 days"), ("14", "14 days (default)"), ("30", "30 days")],
                    hint="how many days the daily focus bars show. The line stays the 7-day "
                         "average. The daily focus GOAL is not set here: change it in the "
                         "Pomodoro ⚙ panel on the Tasks & Pomodoro page, so the bar, STATS "
                         "and this dashboard all use one value"),
            Setting("dash_focus_weeks", "Dashboard: focus-per-week chart range", "choice",
                    B.JsonKey(DC.PATH, "focus_weeks", str(DC.DEFAULTS["focus_weeks"])),
                    apply="applied",
                    choices=[("4", "4 weeks"), ("8", "8 weeks (default)"), ("12", "12 weeks")],
                    hint="how many Monday-to-Sunday weeks the weekly bars show. The weekly goal "
                         "stays 7 × the daily goal"),
        ]),
        ("Overview › System health › Hardware dial & warning levels", [
            _dash_show("show_hw_rings"),
            Setting("dash_temp_warn", "Dashboard: temperature warning level", "spin",
                    B.JsonKey(DC.PATH, "temp_warn", DC.DEFAULTS["temp_warn"]),
                    apply="applied", lo=DC.TEMP_RANGE[0], hi=DC.TEMP_RANGE[1] - 1, step=1,
                    on_change=_pair_clamp("dash_temp_warn", "dash_temp_crit", True),
                    hint="°C where CPU and GPU temperature turn amber. Default 75. Must stay "
                         "below the critical value"),
            Setting("dash_temp_crit", "Dashboard: temperature critical level", "spin",
                    B.JsonKey(DC.PATH, "temp_critical", DC.DEFAULTS["temp_critical"]),
                    apply="applied", lo=DC.TEMP_RANGE[0] + 1, hi=DC.TEMP_RANGE[1], step=1,
                    on_change=_pair_clamp("dash_temp_crit", "dash_temp_warn", False),
                    hint="°C where they turn red. Default 90. Only the dashboard's rings and "
                         "header line use these; Waybar has its own limits"),
            Setting("dash_use_warn", "Dashboard: usage warning level", "spin",
                    B.JsonKey(DC.PATH, "use_warn", DC.DEFAULTS["use_warn"]),
                    apply="applied", lo=DC.USE_RANGE[0], hi=DC.USE_RANGE[1] - 1, step=1,
                    on_change=_pair_clamp("dash_use_warn", "dash_use_crit", True),
                    hint="% where CPU, memory, GPU and disk turn amber. Default 70. Must stay "
                         "below the critical value"),
            Setting("dash_use_crit", "Dashboard: usage critical level", "spin",
                    B.JsonKey(DC.PATH, "use_critical", DC.DEFAULTS["use_critical"]),
                    apply="applied", lo=DC.USE_RANGE[0] + 1, hi=DC.USE_RANGE[1], step=1,
                    on_change=_pair_clamp("dash_use_crit", "dash_use_warn", False),
                    hint="% where they turn red. Default 90. The Claude WEEK ring keeps its own "
                         "levels, which match the Waybar pill"),
        ]),
        ("Overview › System health › SYSTEM view: CPU & network graphs", [
            _dash_show("show_cpu"),
            _dash_show("show_network"),
            Setting("dash_interval", "Dashboard hardware monitoring interval", "choice",
                    B.JsonKey(DC.PATH, "monitor_interval", str(DC.DEFAULTS["monitor_interval"])),
                    apply="applied",
                    choices=[("2", "2 seconds (default)"), ("5", "5 seconds"),
                             ("10", "10 seconds")],
                    hint="how often the CPU, memory, network and temperature graphs take a "
                         "sample; they show the span chosen under Analytics. Fan and power "
                         "readings keep their own schedule. Applies within a second and "
                         "restarts the graphs"),
            Setting("dash_history", "Dashboard: hardware graph history length", "choice",
                    B.JsonKey(DC.PATH, "history_minutes", str(DC.DEFAULTS["history_minutes"])),
                    apply="applied",
                    choices=[("1", "1 minute"), ("5", "5 minutes (default)"),
                             ("15", "15 minutes")],
                    hint="how far back the CPU / temperature and network graphs reach. "
                         "Changing it restarts the graphs, which fill again from the right"),
        ]),
        ("Overview › System health › SYSTEM view: fans & power", [
            _dash_show("show_fans"),
            _dash_show("show_power"),
        ]),
        ("Overview › System health › CLAUDE view", [
            _dash_show("show_claude_rings"),
            Setting("dash_claude_budget", "Dashboard: daily Claude token budget", "spin",
                    B.JsonKey(DC.PATH, "claude_daily_budget", DC.DEFAULTS["claude_daily_budget"]),
                    apply="applied", lo=DC.CLAUDE_BUDGET_RANGE[0], hi=DC.CLAUDE_BUDGET_RANGE[1],
                    step=0.5, digits=1,
                    keywords="claude limit daily tokens budget usage ai",
                    hint="millions of tokens a day; 0 = Auto (your average recorded day). Claude has "
                         "no daily limit: this is your own target, what the DAY ring and the 7-day "
                         "chart's dashed line measure against. It counts Claude Code on this PC, "
                         "without cache reads. The SESSION (5-hour) and WEEK rings are the plan's "
                         "real limits, metered by Claude, and are not set here; their colours match "
                         "the Waybar pill"),
            _dash_show("show_claude_week"),
            _dash_show("show_claude_calendar"),
        ]),
        ("Overview › System health › APPS view", [
            _dash_show("show_apps"),
        ]),
        ("Tasks & Pomodoro › Nothing to set here: the daily focus goal and the timer lengths are in the Pomodoro ⚙ panel on that page", []),
        ("Note graph › Link health periods", [
            Setting("dash_graph_recent", "Dashboard: Note graph ‘recent’ period", "choice",
                    B.JsonKey(DC.PATH, "graph_recent_days", str(DC.DEFAULTS["graph_recent_days"])),
                    apply="applied",
                    choices=[("1", "1 day"), ("3", "3 days (default)"), ("7", "7 days")],
                    keywords="obsidian vault notes graph links recent edited",
                    hint="a note edited within this many days gets a green ring in the graph and "
                         "counts as recent. Only the file's last-modified time is used"),
            Setting("dash_graph_stale", "Dashboard: Note graph ‘stale’ period", "choice",
                    B.JsonKey(DC.PATH, "graph_stale_days", str(DC.DEFAULTS["graph_stale_days"])),
                    apply="applied",
                    choices=[("30", "30 days"), ("60", "60 days (default)"), ("90", "90 days")],
                    keywords="obsidian vault notes graph links stale old outdated",
                    hint="a note not edited for this many days is drawn faded and counts as stale. "
                         "A ‘verified’ date inside a note is shown but doesn't change this: "
                         "one verified fact doesn't date the whole note"),
        ]),
        ("Note graph › Ask Claude (System, Workflows)", [
            Setting("dash_ask_model", "Dashboard: who answers in System and Workflows › Claude", "choice",
                    B.JsonKey(DC.PATH, "ask_model", DC.DEFAULTS["ask_model"]),
                    apply="applied",
                    choices=[("sonnet", "Sonnet (default)"), ("opus", "Opus"), ("haiku", "Haiku")],
                    keywords="claude ai model ask explain system map workflows sidebar chat question",
                    hint="the Claude model behind the sidebar's CLAUDE side. Opus reasons deepest and "
                         "uses the most of your plan; Haiku is the fastest and lightest. Used from "
                         "your next question"),
        ]),
        ("Lessons › Shown on Overview and the lock screen", [
            Setting(f"dash_lessons_show_{b}", f"Lessons: show {b.capitalize()} on Overview and the lock screen",
                    "switch", B.JsonKey(DC.PATH, f"lessons_show_{b}", DC.DEFAULTS[f"lessons_show_{b}"]),
                    apply="applied",
                    keywords="lessons branch overview lock screen notification quote",
                    hint=f"off: {b.capitalize()} lessons never appear in Overview's lesson line, on "
                         "the lock screen or in the quote notifications")
            for b in ("money", "health", "mindset", "work", "relationships")
        ]),
        ("Lessons › Stale period", [
            Setting("dash_lessons_stale", "Dashboard: Lessons ‘stale’ period", "choice",
                    B.JsonKey(DC.PATH, "lessons_stale_days", str(DC.DEFAULTS["lessons_stale_days"])),
                    apply="applied",
                    choices=[("14", "14 days"), ("30", "30 days (default)"), ("60", "60 days")],
                    keywords="lessons branch stale seen fade",
                    hint="a lesson not marked seen (✓ on Overview) for this many days counts as "
                         "stale. A lesson never marked counts from when its file was last written"),
        ]),
    ]),
]


# ---------------------------------------------------------------------- layered pages
# Group colours for pages whose section titles are paths (layers.py). Most specific match wins:
# the full title, then its first two parts, then the first part. Dashboard has its own
# (pages_dashboard.region_of). Keys: green blue orange violet teal pink neutral (amber and red are
# kept for warnings).
PAGE_HUES = {
    "Display": {"Screens": "blue"},
    "Waybar": {"Look": "violet", "Size": "blue", "Show on the bar › Status (left of the clock)": "teal",
               "Show on the bar › Controls (right of the clock)": "green", "Position": "orange"},
    "Input": {"Pointer › Mouse": "blue", "Pointer › Touchpad": "teal", "Keyboard": "orange",
              "Cursor › Look": "violet", "Cursor › Motion effects": "pink",
              "Cursor › Screen zoom (magnifier)": "green"},
    "Terminal": {"Terminal window (foot) › Text": "blue",
                 "Terminal window (foot) › Window look": "violet",
                 "Terminal window (foot) › Cursor": "orange",
                 "Terminal window (foot) › Behaviour": "neutral"},
    "Notifications": {"Behaviour": "blue", "Position": "green",
                      "Popup look (all apps) › Size": "violet",
                      "Popup look (all apps) › Text & icon": "orange",
                      "Popup look (all apps) › Border & padding": "teal", "Sounds & apps": "pink"},
    "Quotes": {"Where they show": "blue", "Your quotes": "violet"},
    "Closing windows": {"SUPER+Q › Default behaviour": "blue",
                        "SUPER+Q › Per-app and per-program rules": "teal"},
    "Lock screen": {"Look (hyprlock) › Wallpaper & blur": "violet",
                    "Look (hyprlock) › Failure message, cursor, avatar": "orange"},
    "Sleep & lock": {"Timers": "blue"},
    "Performance": {"Power › Profile": "green", "Power": "orange"},
    "Date & time": {"Time": "blue", "Clock format": "violet"},
    "Night light": {"Now": "green", "Warmth": "orange", "Schedule": "blue"},
}
# The hand-built part of a page sits under this (empty) section instead of at the page bottom.
EXTRA_AT = {"Display": "Screens › Refresh rate",
            "Notifications": "Sounds & apps › Notification sounds and per-app rules",
            "Closing windows": "SUPER+Q › Per-app and per-program rules",
            "Quotes": "Your quotes › The list",
            "Date & time": "Time › Time zone"}


# ---------------------------------------------------------------------- home + tabs + search
# Settings is two levels deep (2026-12-13): Home shows one tile per SECTION; a section opens on its
# first page with a side panel listing all of its pages. Each page: (stack page id, glyph, label in
# the side panel and breadcrumb). Ids never change (--page, --find, previews and tests use them);
# labels may. Every page appears in exactly one section (Profile opens from the user card); app.py
# lists a page the schema forgot under "Other" rather than hiding it. A new feature is a row on an
# existing page, else a new page in the section it belongs to; a new tile only when none fits.
# tests/test_structure.py enforces this — dotfiles/controlpanel.md "Where a new setting goes".
SECTIONS = [
    ("Display", "\uf108", "Screens, night light, theme, lock screen", [
        ("Display", "\uf108", "Screens"),
        ("Night light", "\uf186", "Night light"),
        ("Appearance", "\uf1fc", "Theme & wallpaper"),
        ("Lock screen", "\uf023", "Lock screen"),
    ]),
    ("Desktop", "\uf0c9", "Waybar, notifications, quotes, dashboard", [
        ("Waybar", "\uf0c9", "Waybar"),
        ("Notifications", "\uf0f3", "Notifications"),
        ("Quotes", "\uf10d", "Quotes"),
        ("Dashboard", "\uf0e4", "Dashboard"),
    ]),
    ("Devices & network", "\uf11c", "Mouse, keyboard, cursor, sound, Wi-Fi", [
        ("Input", "\uf11c", "Mouse, keyboard & cursor"),
        ("Sound", "\uf028", "Sound"),
        ("Network", "\uf1eb", "Network"),
    ]),
    ("Apps", "\uf009", "Terminal, default apps, autostart, storage", [
        ("Terminal", "\uf120", "Terminal"),
        ("Closing windows", "\uf2d3", "Closing windows"),
        ("Default apps", "\uf0c1", "Default apps"),
        ("Autostart", "\uf04b", "Autostart"),
        ("Apps & Storage", "\uf0a0", "Apps & Storage"),
    ]),
    ("Power", "\uf0e7", "Sleep & lock timers, performance, fan", [
        ("Sleep & lock", "\uf186", "Sleep & lock"),
        ("Performance", "\uf0e4", "Performance"),
        ("Fan", "\U000f0210", "Fan"),
    ]),
    ("System", "\uf05a", "About, date & time, updates, snapshots", [
        ("About", "\uf05a", "About this computer"),
        ("Date & time", "\uf017", "Date & time"),
        ("Updates", "\uf021", "Updates"),
        ("Snapshots", "\uf1da", "Snapshots"),
    ]),
]
SEP = " › "                         # section path separator (same as layers.SEP)
HOME_PAGE = "Home"
PROFILE_PAGE = "Profile"            # opened from the user card, not a tile
SECTION_NAMES = [sec for sec, _g, _b, _p in SECTIONS]


def section_of(page):
    return next((sec for sec, _g, _b, pages in SECTIONS for p, _pg, _l in pages if p == page), None)


def label_of(page):
    return next((lab for _s, _g, _b, pages in SECTIONS for p, _pg, lab in pages if p == page), page)


def section_pages(section):
    return next(([p for p, _g, _l in pages] for sec, _g, _b, pages in SECTIONS if sec == section), [])


def first_page(section):
    return (section_pages(section) or [None])[0]


def home_pages():
    """Every page reachable from Home (through its section), in order."""
    return [p for _s, _g, _b, pages in SECTIONS for p, _pg, _l in pages]


# Long pages are split into tabs: page -> [(tab, [section prefix, …])]. A section belongs to the
# first tab with a prefix equal to it or to its leading ' › ' parts. An empty prefix list is a
# hand-built tab (app.py supplies its widget). Every section must land in exactly one tab.
PAGE_TABS = {
    "Waybar": [("Look", ["Look", "Contrast"]), ("Size & text", ["Size", "Text"]),
               ("Items on the bar", ["Show on the bar"]), ("Position", ["Position"])],
    "Dashboard": [("Whole dashboard", ["Whole dashboard"]),
                  ("Personal performance", ["Overview › Personal performance"]),
                  ("System health", ["Overview › System health"]),
                  ("Other pages", ["Tasks & Pomodoro", "Note graph"])],
}
TAB_MAX_ROWS = 25                   # a page with more visible rows than this needs PAGE_TABS


def tab_of(page, sec):
    """The tab a section sits in, or None (page has no tabs / section matches none)."""
    for tab, prefixes in PAGE_TABS.get(page, ()):
        if sec == tab:                  # a SEARCH_EXTRA line naming the tab itself
            return tab
        for pre in prefixes:
            if sec == pre or sec.startswith(pre + SEP):
                return tab
    return None


# Fine-tuning rows: shown under their section's "More options (N)" instead of by default. Search
# still finds them (the result opens the drawer). Same effect as Setting(..., advanced=True).
ADVANCED = {
    # Waybar
    "wb_wingap", "wb_pillw", "wb_soft_units", "wb_clock_emph", "wb_solid", "wb_light", "wb_edge",
    "wb_track", "autohide_reveal", "autohide_hide", "autohide_edge",
    # Input
    "maccel", "mscroll", "tpscroll", "curpulsespd", "currotatespd", "curzoomrigid",
    # Terminal (foot)
    "tletter", "tline", "tbold", "tbeam", "tscroll",
    # Notifications
    "mheight", "micon", "mborder", "mpad",
    # Lock screen
    "blurp", "blurs", "fail", "cursor",
    # Dashboard
    "dash_split_sides", "dash_split_tasks", "dash_split_focus", "dash_focus_extra",
    "dash_focus_days", "dash_focus_weeks", "dash_temp_warn", "dash_temp_crit", "dash_use_warn",
    "dash_use_crit", "dash_history", "dash_graph_recent", "dash_graph_stale",
}
for _t, _secs in PAGES:
    for _s, _sts in _secs:
        for _st in _sts:
            if _st.id in ADVANCED:
                _st.advanced = True

# Things on hand-built pages that are not Setting rows: (page, section, label, keywords).
# A result from here opens the page at its top.
SEARCH_EXTRA = [
    ("Quotes", "Your quotes › The list", "Your quotes: add, edit, remove, or replace them from a file",
     QUOTES_KW + " list edit add remove delete replace import file text"),
    ("Terminal", "Startup logo & info box", "Terminal startup logo and info box (fastfetch)",
     "fastfetch neofetch logo ascii art predator arch greeting startup box banner system info"),
    ("Terminal", "Info box lines", "Info box lines: kernel, uptime, memory, packages, your own lines",
     "fastfetch kernel uptime shell mem memory pkgs packages user hostname distro custom line"),
    ("Terminal", "Prompt", "Terminal prompt word, icon, symbol and colours",
     "fish prompt predator ps1 starship git branch colour color symbol"),
    ("Terminal", "Command short-words", "Command short-words (fish abbreviations)",
     "abbr abbreviation alias shortcut short word command fish gs cfg"),
    ("Terminal", "Terminal keys", "Terminal keys: SUPER+Enter and SUPER+SHIFT+Enter",
     "keybind shortcut hotkey super enter return plain open terminal foot"),
    ("Display", "Screens › Refresh rate", "Screen refresh rate per monitor (Hz)",
     "refresh rate hz 144 120 100 75 60 50 fps smooth framerate monitor screen display laptop external hdmi"),
    ("Appearance", "Looks", "Theme, colours and window style (opens Looks)",
     "look theme color colour palette dark light rounding gaps border blur opacity icons animations"),
    ("Appearance", "Looks", "Desktop wallpaper and wallpaper rotation (in Looks)",
     "background image slideshow rotate automatic change"),
    ("Notifications", "Sounds & apps › Notification sounds and per-app rules", "Notification sound and volume",
     "audio chime alert beep loud quiet louder per-app app volume"),
    ("Closing windows", "SUPER+Q › Per-app and per-program rules", "SUPER+Q per app: ask first or close instantly",
     CLOSE_KW + " app application window class per-app"),
    ("Closing windows", "SUPER+Q › Per-app and per-program rules", "SUPER+Q per terminal program: ask first or close instantly",
     CLOSE_KW + " terminal foot program btop htop nvim ssh per-program"),
    ("Notifications", "Sounds & apps › Notification sounds and per-app rules", "Per-app notification rules (colour, sound, mute)",
     "application app mute block colour sound"),
    ("Performance", "Live meters", "CPU, memory, disk and GPU usage meters",
     "temperature temp ram swap vram nvidia monitor load"),
    ("About", "About this computer", "About this computer: CPU, GPU, memory, disks, versions",
     "system info information hardware specs specifications model cpu gpu nvidia ram disk ssd "
     "kernel hyprland version boot uefi copy"),
    ("Date & time", "Time › Time zone", "Time zone", TIME_KW + " region city manila utc offset"),
    ("Date & time", "Time", "Hardware clock (UTC / local time, dual boot)",
     TIME_KW + " rtc bios windows dual boot localtime utc"),
    ("Default apps", "Default apps", "Default web browser",
     "default app application browser web http link open with floorp firefox chrome"),
    ("Default apps", "Default apps", "Default file manager, image viewer, PDF viewer, text editor",
     "default app open with folder files thunar image photo pdf document text editor"),
    ("Default apps", "Default apps", "Default video player, music player, email",
     "default app open with video movie music audio mail email mailto"),
    ("Autostart", "Autostart", "Autostart: what starts at login",
     "startup login boot launch exec-once autostart services systemd background apps tray"),
    ("Fan", "Fan", "Fan mode: Auto / 20% / 100%",
     "cooling nbfc rpm speed noise"),
    ("Sound", "Devices", "Default speaker / headphone output device",
     "sound output sink speakers headphones bluetooth"),
    ("Sound", "Devices", "Default microphone input device",
     "sound input source mic microphone"),
    ("Sound", "Devices", "Volume and mute",
     "sound loud quiet mute"),
    ("Sound", "EasyEffects", "EasyEffects equaliser status",
     "equalizer equaliser eq effects"),
    ("Network", "Network", "Wi-Fi on/off and connection details",
     "wifi wlan wireless internet ip address dns gateway route ethernet"),
    ("Network", "Network", "Bluetooth and Wi-Fi panels, connection editor",
     "bluetooth pair devices nm-connection-editor"),
    ("Apps & Storage", "Overview", "Applications overview: how many, by source, what they occupy",
     "apps applications programs software storage size flatpak appimage aur foreign"),
    ("Apps & Storage", "Installed", "Installed applications: details and uninstall",
     "apps programs packages remove uninstall delete flatpak appimage pacman"),
    ("Apps & Storage", "Running", "Running applications: memory, CPU, close or force quit",
     "apps processes kill quit close force task manager memory ram cpu"),
    ("Apps & Storage", "Storage & cleanup", "Disk usage and largest folders in your home",
     "disk space free full du df mount storage"),
    ("Apps & Storage", "Storage & cleanup", "Clear caches: browser, Android Studio, Gradle, yay, shaders",
     "clean clear cache free space floorp firefox chrome browser gradle android studio yay paru "
     "aur build shader thumbnails electron uv node wine junk"),
    ("Apps & Storage", "Storage & cleanup", "Old pacman packages, system logs and crash dumps",
     "clean pacman paccache package cache journal journalctl logs coredump crash dumps"),
    ("Apps & Storage", "Storage & cleanup", "Empty the Trash", "trash bin deleted files"),
    ("Apps & Storage", "Storage & cleanup", "Orphaned packages nothing needs",
     "orphans unused dependencies pacman -Qdt"),
    ("Updates", "Updates", "System updates (pacman + AUR)",
     "upgrade update packages pacman paru aur kernel"),
    ("Snapshots", "Snapshots", "Timeshift snapshots: create and delete",
     "backup restore timeshift snapshot"),
    ("Profile", "Profile", "Profile, account details and password vault",
     "user account vault password ssh key"),
]


@dataclass
class Hit:
    page: str
    section: str
    label: str
    hint: str
    setting_id: Optional[str]     # None = open the page at its top
    view: Optional[str] = None    # Apps & Storage: the tab to open


APPS_PAGE = "Apps & Storage"
APPS_TABS = {"Overview": "overview", "Installed": "installed", "Running": "running",
             "Storage & cleanup": "storage"}
# --page aliases: old name -> (page, view). view = an Apps & Storage view id, or a PAGE_TABS tab.
OLD_PAGES = {"Storage": (APPS_PAGE, "storage"), "Applications": (APPS_PAGE, "overview"),
             "Lock & screen-off": ("Sleep & lock", None), "Power & sleep": ("Sleep & lock", None),
             "Power & cooling": ("Performance", None), "Audio": ("Sound", None)}
# (a section name given to --page opens that section's first page: Window.open_page)


def _index():
    out = []
    for title, sections in PAGES:
        for sec, settings in sections:
            for st in settings:
                out.append((Hit(title, sec, st.label, st.hint, st.id), st.keywords))
    for page, sec, label, kw in SEARCH_EXTRA:
        view = APPS_TABS.get(sec) if page == APPS_PAGE else tab_of(page, sec)
        out.append((Hit(page, sec, label, "", None, view), kw))
    for page in home_pages() + [PROFILE_PAGE]:   # every page is findable by its own name
        out.append((Hit(page, "", page, "", None), ""))
    return out


def search(query, limit=60):
    """Every query word must occur somewhere (label, section, page, hint, keywords).
    Ranked: label matches first, then section/page, then hint/keywords, with a bonus
    when the whole query appears as one phrase; ties keep schema order."""
    words = query.lower().split()
    if not words:
        return []
    scored = []
    for n, (h, kw) in enumerate(_index()):
        label, place = h.label.lower(), f"{h.section} {h.page}".lower()
        rest = f"{h.hint} {kw}".lower()
        score = 0
        for w in words:
            if w in label:
                score += 3
            elif w in place:
                score += 2
            elif w in rest:
                score += 1
            else:
                break
        else:
            phrase = " ".join(words)
            if label == phrase:                  # the exact name of a page or setting
                score += 21 if (h.setting_id is None and not h.section) else 20   # page first
            elif phrase in label:
                score += 6
            elif len(words) > 1 and phrase in f"{place} {rest}":
                score += 4
            scored.append((-score, n, h))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [h for _s, _n, h in scored[:limit]]
