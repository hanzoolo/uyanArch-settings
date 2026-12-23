"""Per-app notification settings for mako: sound, colour, how long it stays.

Everything lives in ONE managed region of ~/.config/mako/config:

    # >>> controlpanel-notify
    # cp: {"default_sound": "/usr/share/sounds/.../message.oga", "volume": 0.8}
    [app-name="Pomodoro"]
    # cp: {"sound": "default", "colour": "role:red", "mode": "stay", "seconds": 6}
    on-notify=exec ~/.config/mako/notify-hook "$id" default
    border-color=#ef4444ff
    ...
    # <<< controlpanel-notify

The `# cp:` JSON lines are the intent (palette role vs exact hex, which sound);
every other line is rendered from them. So the native file stays the only copy:
the panel and themes.py read it back from there. themes.py masks the region out
of its colour scan and calls rerender() after a Look switch so `role:` colours
follow the new palette (exact `#hex` choices stay as they are).

The region sits BEFORE the [urgency=...] sections and [mode=do-not-disturb], so
urgent notifications keep their red border / no timeout, and DND stays silent.

notify-hook (run by mako for every notification) records which apps notify in
SEEN_FILE; that is how the panel lists "every app that has sent a notification".
"""

import fcntl
import json
import os
import re
import shlex
import subprocess
import time

HOME = os.path.expanduser("~")
MAKO = os.path.join(HOME, ".config", "mako", "config")
HOOK = "~/.config/mako/notify-hook"
STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state"), "mako")
SEEN_FILE = os.path.join(STATE_DIR, "seen-apps.json")
CUSTOM_SOUNDS = os.path.join(HOME, ".local", "share", "sounds", "notify")

BEGIN = "# >>> controlpanel-notify"
END = "# <<< controlpanel-notify"
REGION_RX = re.compile(r"(?ms)^# >>> controlpanel-notify[^\n]*\n.*?^# <<< controlpanel-notify[^\n]*\n")

ROLES = ["red", "amber", "green", "cyan", "blue", "purple", "accent"]
# The Default look has no palette file; these are the colours the bar already uses.
DEFAULT_PALETTE = {"red": "#ef4444", "amber": "#f5a623", "green": "#22c55e",
                   "cyan": "#22d3ee", "blue": "#7db0ff", "purple": "#a78bfa",
                   "accent": "#7db0ff"}

DEFAULT_SOUND = "/usr/share/sounds/freedesktop/stereo/message.oga"
SOUND_DIRS = ["/usr/share/sounds/freedesktop/stereo", "/usr/share/sounds/ocean/stereo"]
SOUND_EXT = (".oga", ".ogg", ".wav", ".flac")

# volume None = follow the main volume; otherwise this app's own volume (0..VOL_MAX).
APP_DEFAULTS = {"sound": "default", "colour": "none", "mode": "global", "seconds": 6, "volume": None}
HEAD_DEFAULTS = {"default_sound": DEFAULT_SOUND, "volume": 1.5}
# pw-play amplifies linearly above 1.0 (measured on a null sink, 2026-11-08). Curated sounds are
# gain-matched to peak at about -6 dB, so 2.0 still does not clip.
VOL_MAX = 2.0

# The short list the sound picker shows: (friendly name, file, gain). The gain brings each one to
# about -6 dB peak so they are equally loud at the same volume (the stock files range -2..-20 dB).
_FD, _OC = "/usr/share/sounds/freedesktop/stereo/", "/usr/share/sounds/ocean/stereo/"
CURATED = [
    ("Chime",    _FD + "complete.oga",             0.72),
    ("Success",  _OC + "completion-success.oga",   0.92),
    ("Question", _OC + "dialog-question.oga",      0.84),
    ("Notice",   _OC + "message-new-email.oga",    0.71),
    ("Bubble",   _OC + "message-highlight.oga",    0.89),
    ("Pop",      _FD + "message.oga",              0.99),
    ("Blip",     _FD + "device-added.oga",         1.76),
    ("Bell",     _FD + "bell.oga",                 1.68),
    ("Click",    _OC + "button-pressed.oga",       0.70),
    ("Ring",     _FD + "phone-incoming-call.oga",  0.69),
]
_GAIN = {path: g for _n, path, g in CURATED}
_CNAME = {path: n for n, path, _g in CURATED}


# ------------------------------------------------------------------ region I/O
def _read():
    with open(MAKO, encoding="utf-8") as fh:
        return fh.read()


def _cp(line):
    try:
        d = json.loads(line.split("# cp:", 1)[1])
        return d if isinstance(d, dict) else {}
    except (IndexError, ValueError):
        return {}


def _unescape(name):
    return re.sub(r"\\(.)", r"\1", name)


def parse(text=None):
    """(head, {app: settings}) from the region; defaults when there is no region."""
    text = _read() if text is None else text
    head, apps = dict(HEAD_DEFAULTS), {}
    m = REGION_RX.search(text)
    if not m:
        return head, apps
    cur = None
    for line in m.group(0).splitlines():
        s = line.strip()
        hm = re.match(r'^\[app-name="((?:[^"\\]|\\.)*)"\]$', s)
        if hm:
            cur = _unescape(hm.group(1))
            apps[cur] = dict(APP_DEFAULTS)
        elif s.startswith("# cp:"):
            d = _cp(s)
            if cur is None:
                head.update({k: d[k] for k in HEAD_DEFAULTS if k in d})
            else:
                apps[cur].update({k: d[k] for k in APP_DEFAULTS if k in d})
    return head, apps


def palette():
    """Role -> #rrggbb for the active Look."""
    try:
        import themes                                  # lazy: themes imports us too
        name = themes.current()
        pal = themes.load_palette(name)
    except Exception:
        pal = None
    if not pal:
        return dict(DEFAULT_PALETTE)
    hx = lambda c: "#" + themes.rgb_hex(c[:3])          # palette values are 0..1 floats
    out = {r: hx(pal[r]) for r in ROLES if r in pal}
    out["accent"] = hx(pal["border_active"])
    return out


def resolve_colour(colour, pal=None):
    """'role:cyan' / '#rrggbb' / 'none' -> '#rrggbb' or None."""
    if not colour or colour == "none":
        return None
    if colour.startswith("role:"):
        return (pal or palette()).get(colour[5:])
    if re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
        return colour.lower()
    return None


def clamp_volume(v, default=None):
    try:
        return max(0.0, min(VOL_MAX, float(v)))
    except (TypeError, ValueError):
        return default


def _sound_arg(sound):
    return "default" if sound in (None, "", "default") else ("none" if sound == "none" else shlex.quote(sound))


def render(head, apps, pal=None):
    pal = pal or palette()
    lines = [BEGIN + "  (written by Settings > Notifications; edit it there)",
             "# cp: " + json.dumps({k: head.get(k, v) for k, v in HEAD_DEFAULTS.items()})]
    for app in sorted(apps, key=str.lower):
        st = {**APP_DEFAULTS, **apps[app]}
        esc = app.replace("\\", "\\\\").replace('"', '\\"')
        lines += ["", f'[app-name="{esc}"]', "# cp: " + json.dumps(st),
                  f'on-notify=exec {HOOK} "$id" {_sound_arg(st["sound"])}'
                  + (f' {clamp_volume(st["volume"]):g}' if st.get("volume") is not None else "")]
        col = resolve_colour(st["colour"], pal)
        if col:
            lines += [f"border-color={col}ff", "border-size=3"]
        if st["mode"] == "stay":
            lines += ["default-timeout=0", "ignore-timeout=1"]
        elif st["mode"] == "timed":
            lines += [f"default-timeout={int(st['seconds']) * 1000}", "ignore-timeout=1"]
    lines.append(END)
    return "\n".join(lines) + "\n"


def write(head, apps, text=None):
    """Replace (or insert) the region; returns the new file text. Atomic, via backends."""
    import backends as B
    text = _read() if text is None else text
    region = render(head, apps)
    if REGION_RX.search(text):
        new = REGION_RX.sub(lambda _m: region, text, count=1)
    else:                                  # first time: before the first [section]
        m = re.search(r"(?m)^\[", text)
        at = m.start() if m else len(text)
        new = text[:at] + region + "\n" + text[at:]
    if new != text:
        B._write(MAKO, new)
    return new


def rerender():
    """Re-resolve role colours for the current Look (themes.py calls this)."""
    if not os.path.exists(MAKO):
        return
    text = _read()
    if REGION_RX.search(text):
        head, apps = parse(text)
        write(head, apps, text)


def reload_mako():
    try:
        r = subprocess.run(["makoctl", "reload"], capture_output=True, text=True, timeout=5)
        return r.returncode == 0, (r.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


# ------------------------------------------------------------------ sounds
def curated_sounds():
    """[(path, name)] of the short list, only files that exist."""
    return [(path, n) for n, path, _g in CURATED if os.path.exists(path)]


def sound_gain(path):
    """Loudness-matching factor for a curated sound; 1.0 for anything else."""
    return _GAIN.get(path, 1.0)


def effective_volume(path, volume):
    """What pw-play gets: the chosen volume times the sound's gain (never above VOL_MAX)."""
    return round(min(VOL_MAX, clamp_volume(volume, 1.0) * sound_gain(path)), 3)


def nice_name(path):
    if path in _CNAME:
        return _CNAME[path]
    base = os.path.splitext(os.path.basename(path))[0]
    src = "ocean" if "/ocean/" in path else ("custom" if path.startswith(CUSTOM_SOUNDS) else "")
    name = base.replace("-", " ").replace("_", " ").capitalize()
    return f"{name} ({src})" if src else name


def builtin_sounds():
    out = []
    for d in SOUND_DIRS + [CUSTOM_SOUNDS]:
        try:
            out += sorted(os.path.join(d, f) for f in os.listdir(d) if f.endswith(SOUND_EXT))
        except OSError:
            pass
    return out


def import_sound(src):
    """Copy a chosen file into CUSTOM_SOUNDS so the config never points at Downloads/."""
    import shutil
    os.makedirs(CUSTOM_SOUNDS, exist_ok=True)
    dest = os.path.join(CUSTOM_SOUNDS, os.path.basename(src))
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.copy2(src, dest)
    return dest


def play(path, volume=None):
    if not path or path == "none" or not os.path.exists(path):
        return False
    if volume is None:
        volume = parse()[0].get("volume", HEAD_DEFAULTS["volume"])
    try:
        subprocess.Popen(["pw-play", "--volume", str(effective_volume(path, volume)), path],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ seen apps
def load_seen():
    try:
        with open(SEEN_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record_seen(app, summary=""):
    """Add/update one app in SEEN_FILE (locked read-modify-write)."""
    if not app:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(SEEN_FILE + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = load_seen()
        now = int(time.time())
        e = d.setdefault(app, {"first": now, "count": 0})
        e["last"] = now
        e["count"] = e.get("count", 0) + 1
        if summary:
            e["summary"] = summary[:120]
        tmp = SEEN_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1, ensure_ascii=False)
        os.replace(tmp, SEEN_FILE)


def seed_from_history():
    """One-off: add apps from mako's current list + history buffer (does not bump counts
    for apps already known)."""
    known = load_seen()
    for cmd in (["makoctl", "history", "-j"], ["makoctl", "list", "-j"]):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
            items = json.loads(r.stdout or "[]")
        except (OSError, subprocess.TimeoutExpired, ValueError):
            continue
        for n in items if isinstance(items, list) else []:
            app = n.get("app_name")
            if app and app not in known:
                record_seen(app, n.get("summary") or "")
                known[app] = {}
