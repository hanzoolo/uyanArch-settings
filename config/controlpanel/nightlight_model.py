"""Night light: the one model behind Settings › Night light, its preview, and the Quick Settings
popover (hypr/panels/night.py). Pure Python, no GTK.

Where things live:
  ~/.local/state/nightlight/state.json   the saved choices (warm_k, dim, schedule, on_at, off_at)
  ~/.config/waybar/scripts/nightlight.sh  the only thing that talks to hyprsunset; reads that file
                                          with jq, and runs the schedule watcher

hyprsunset (0.4.0) multiplies every pixel by a colour matrix: red, green and blue are each scaled
by kelvin_rgb(K) below (its own formula), then all three by the gamma (dim) factor. 6500 K and
above is "off". Screenshots (grim) are taken BEFORE that matrix, so they show true colours.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import subprocess

HOME = os.path.expanduser("~")
STATE = os.environ.get("NIGHTLIGHT_STATE") or os.path.join(HOME, ".local/state/nightlight/state.json")
SCRIPT = os.environ.get("NIGHTLIGHT_SCRIPT") or os.path.join(HOME, ".config/waybar/scripts/nightlight.sh")

DEFAULTS = {"warm_k": 3500, "dim": 100, "schedule": False, "on_at": "21:00", "off_at": "07:00"}
K_MIN, K_MAX = 1500, 6000          # the warm temperature you can pick (hyprsunset accepts 1000+)
NEUTRAL = 6500                     # at or above it night light is off (nightlight.sh NEUTRAL)
DIM_MIN, DIM_MAX = 40, 100         # hyprsunset gamma, %

# (id, label, kelvin, what it feels like)
PRESETS = [
    ("gentle", "Gentle", 5000, "barely warm; colours stay true"),
    ("medium", "Medium", 4500, "clearly warm, still easy to read"),
    ("strong", "Strong", 3500, "orange; blue cut by almost half"),
    ("very", "Very strong", 2700, "like a light bulb; for late at night"),
]
PRESET_K = {pid: k for pid, _l, k, _d in PRESETS}

# Familiar light sources, for the scale in the preview.
REFERENCES = [(1900, "Candle"), (2700, "Bulb"), (3400, "Halogen"), (5000, "Noon sun"),
              (6500, "Screen (off)")]


# ---------------------------------------------------------------------- colour
def kelvin_rgb(k: float) -> tuple[float, float, float]:
    """hyprsunset's matrixForKelvin (Tanner Helland's approximation), as 0..1 channel factors.
    Same integer division as the C++ (`temp /= 100` on an unsigned integer)."""
    t = int(k) // 100
    if t <= 66:
        r = 255.0
        g = min(max(99.4708025861 * math.log(t) - 161.1195681661, 0.0), 255.0)
        b = 0.0 if t <= 19 else min(max(math.log(t - 10) * 138.5177312231 - 305.0447927307,
                                         0.0), 255.0)
    else:
        r = min(max(329.698727446 * ((t - 60) ** -0.1332047592), 0.0), 255.0)
        g = min(max(288.1221695283 * ((t - 60) ** -0.0755148492), 0.0), 255.0)
        b = 255.0
    return r / 255.0, g / 255.0, b / 255.0


def screen_factors(k: float, dim: float = 100, on: bool = True) -> tuple[float, float, float]:
    """What hyprsunset multiplies each channel by: the kelvin matrix times gamma."""
    if not on or k >= NEUTRAL:
        return (1.0, 1.0, 1.0)
    f = dim / 100.0
    return tuple(c * f for c in kelvin_rgb(k))


def strength_text(k: float) -> str:
    """'Blue −45 % · Green −24 %' (what the filter takes away); red is always kept."""
    if k >= NEUTRAL:
        return "No change"
    _r, g, b = kelvin_rgb(k)
    return f"Blue −{round((1 - b) * 100)} % · Green −{round((1 - g) * 100)} %"


def preset_for(k) -> str:
    k = int(round(float(k)))
    for pid, _l, pk, _d in PRESETS:
        if pk == k:
            return pid
    return "custom"


def preset_label(k) -> str:
    pid = preset_for(k)
    return next((lab for p, lab, _k, _d in PRESETS if p == pid), "Custom")


# ---------------------------------------------------------------------- state
def _bool(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes", "on")


def _hhmm(v, default: str) -> str:
    try:
        h, m = str(v).split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return f"{h:02d}:{m:02d}"
    except ValueError:
        pass
    return default


def clean(raw: dict) -> dict:
    """Saved values, filled in and range-limited (a hand-edited file can't break anything)."""
    d = dict(DEFAULTS)
    d.update({k: v for k, v in (raw or {}).items() if k in DEFAULTS})
    try:
        d["warm_k"] = int(min(max(round(float(d["warm_k"])), K_MIN), K_MAX))
    except (TypeError, ValueError):
        d["warm_k"] = DEFAULTS["warm_k"]
    try:
        d["dim"] = int(min(max(round(float(d["dim"])), DIM_MIN), DIM_MAX))
    except (TypeError, ValueError):
        d["dim"] = DEFAULTS["dim"]
    d["schedule"] = _bool(d["schedule"])
    d["on_at"] = _hhmm(d["on_at"], DEFAULTS["on_at"])
    d["off_at"] = _hhmm(d["off_at"], DEFAULTS["off_at"])
    return d


def load(path: str | None = None) -> dict:
    try:
        with open(path or STATE, encoding="utf-8") as fh:
            return clean(json.load(fh))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def live(timeout: float = 4) -> dict:
    """`nightlight.sh get`: the saved state plus what the screen shows now
    (available, on, kelvin, gamma, watcher). Falls back to the file alone."""
    try:
        r = subprocess.run([SCRIPT, "get"], capture_output=True, text=True, timeout=timeout)
        d = json.loads(r.stdout.strip().splitlines()[-1])
        out = clean(d)
        for k in ("available", "on", "watcher"):
            out[k] = _bool(d.get(k, False))
        for k in ("kelvin", "gamma"):
            try:
                out[k] = int(d[k]) if d.get(k) not in (None, "") else None
            except (TypeError, ValueError):
                out[k] = None
        return out
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        d = load()
        d.update(available=False, on=False, kelvin=None, gamma=None, watcher=False)
        return d


# ---------------------------------------------------------------------- time
def minutes(hhmm: str) -> int:
    h, m = _hhmm(hhmm, "00:00").split(":")
    return int(h) * 60 + int(m)


def fmt_time(hhmm: str) -> str:
    """'21:00' -> '9:00 PM' (the user reads 12-hour time)."""
    h, m = divmod(minutes(hhmm), 60)
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def time_choices(step: int = 30) -> list[tuple[str, str]]:
    out = []
    for mins in range(0, 24 * 60, step):
        v = f"{mins // 60:02d}:{mins % 60:02d}"
        out.append((v, fmt_time(v)))
    return out


def scheduled_on(state: dict, now_min: int) -> bool:
    """Is `now_min` (minutes after midnight) inside the on → off window? Wraps past midnight;
    equal times = an empty window. nightlight.sh `sched_now` is the same rule in bash."""
    on, off = minutes(state["on_at"]), minutes(state["off_at"])
    if on == off:
        return False
    if on < off:
        return on <= now_min < off
    return now_min >= on or now_min < off


def next_change(state: dict, now: _dt.datetime | None = None):
    """(datetime, turns_on) of the next scheduled change, or None without a schedule."""
    if not state.get("schedule") or state["on_at"] == state["off_at"]:
        return None
    now = now or _dt.datetime.now()
    best = None
    for hhmm, turns_on in ((state["on_at"], True), (state["off_at"], False)):
        h, m = divmod(minutes(hhmm), 60)
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if t <= now:
            t += _dt.timedelta(days=1)
        if best is None or t < best[0]:
            best = (t, turns_on)
    return best


def schedule_text(state: dict, now: _dt.datetime | None = None) -> str:
    """'On 9:00 PM → off 7:00 AM · next: off at 7:00 AM' / 'No schedule'."""
    if not state.get("schedule"):
        return "No schedule: on and off by hand"
    if state["on_at"] == state["off_at"]:
        return "Schedule set, but on and off are the same time: it never turns on"
    nc = next_change(state, now)
    when = fmt_time(f"{nc[0].hour:02d}:{nc[0].minute:02d}")
    return (f"On {fmt_time(state['on_at'])} → off {fmt_time(state['off_at'])}"
            f" · next: {'on' if nc[1] else 'off'} at {when}")
