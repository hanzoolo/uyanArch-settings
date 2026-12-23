"""Readers/writers for native config files.

The native file is the source of truth: a Backend keeps no state, every get()
re-reads the file, every set() rewrites exactly one value in place and leaves
comments, spacing and every other line untouched. Before a file is first
changed in a session it is copied to backups/<session>/ so a page can Revert.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time

HOME = os.path.expanduser("~")
CONF = os.path.join(HOME, ".config")
BACKUP_ROOT = os.path.join(CONF, "controlpanel", "backups")
SESSION = time.strftime("%Y-%m-%d_%H%M%S")
_backed_up = {}          # path -> backup path, for this session


class ConfigError(Exception):
    pass


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def backup(path):
    """Copy `path` aside once per session, before its first modification."""
    if path in _backed_up:
        return
    dest_dir = os.path.join(BACKUP_ROOT, SESSION)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.relpath(path, CONF).replace(os.sep, "__"))
    shutil.copy2(path, dest)
    _backed_up[path] = dest


def _write(path, text):
    """Atomic replace that keeps the file mode; never leaves a half-written config."""
    backup(path)
    tmp = f"{path}.cp-tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    shutil.copymode(path, tmp)
    os.replace(tmp, path)


def restore(paths):
    """Put back this session's backup of each path. Returns the paths restored."""
    done = []
    for p in paths:
        src = _backed_up.get(p)
        if src and os.path.exists(src):
            shutil.copy2(src, p)
            done.append(p)
    return done


def _sub_once(pattern, repl, text, flags=0):
    new, n = re.subn(pattern, repl, text, count=1, flags=flags)
    if n != 1:
        raise ConfigError(f"pattern not found: {pattern[:60]}")
    return new


def to_bool(s):
    return str(s).strip().lower() in ("true", "1", "yes", "on")


class Backend:
    files = ()          # paths this backend may modify (used by Revert)

    def get(self):
        raise NotImplementedError

    def set(self, value):
        raise NotImplementedError


class HyprVar(Backend):
    """`$name = value  # comment` in a hyprlang file (hypr/variables.conf)."""

    def __init__(self, path, name):
        self.path, self.name, self.files = path, name, (path,)
        self._rx = rf"(?m)^(\${re.escape(name)}\s*=\s*)(\S+)"

    def get(self):
        m = re.search(self._rx, _read(self.path))
        if not m:
            raise ConfigError(f"${self.name} not found")
        return m.group(2)

    def set(self, value):
        t = _sub_once(self._rx, lambda m: m.group(1) + str(value), _read(self.path))
        _write(self.path, t)


_json_lock = threading.Lock()     # rows write on their own threads: one read-modify-write at a time


class JsonKey(Backend):
    """A top-level key in a small JSON state file that a background daemon
    polls -- for settings that control a script's own behaviour (e.g. the
    cursor-motion daemon) rather than a native Hyprland/app config format.
    Creates the file with `{}` on first use so the normal backup()/_write()
    machinery (which expects the file to already exist) works unchanged."""

    def __init__(self, path, key, default):
        self.path, self.key, self.default, self.files = path, key, default, (path,)

    def _ensure(self):
        if not os.path.exists(self.path):
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as fh:
                fh.write("{}")

    def _load(self):
        self._ensure()
        try:
            return json.loads(_read(self.path))
        except ValueError:
            return {}

    def get(self):
        return self._load().get(self.key, self.default)

    def set(self, value):
        with _json_lock:
            self._ensure()
            d = self._load()
            d[self.key] = value
            _write(self.path, json.dumps(d, indent=1))

    def set_many(self, values):
        """Several top-level keys of this file in ONE atomic write (a reset must not be seen
        half done by the program that polls the file)."""
        with _json_lock:
            self._ensure()
            d = self._load()
            d.update(values)
            _write(self.path, json.dumps(d, indent=1))


class BlockKey(Backend):
    """`key = value  # comment` inside the first `block { ... }` of a hyprlang file."""

    def __init__(self, path, block, key):
        self.path, self.block, self.key, self.files = path, block, key, (path,)

    def _span(self, text):
        m = re.search(rf"(?m)^{re.escape(self.block)}\s*\{{(.*?)^\}}", text, re.S)
        if not m:
            raise ConfigError(f"block {self.block} not found")
        return m

    def _key_rx(self):
        return rf"(?m)^(\s*{re.escape(self.key)}\s*=\s*)([^#\n]*?)(\s*(?:#.*)?)$"

    def get(self):
        text = _read(self.path)
        body = self._span(text).group(1)
        m = re.search(self._key_rx(), body)
        if not m:
            raise ConfigError(f"{self.block}.{self.key} not found")
        return m.group(2).strip()

    def set(self, value):
        text = _read(self.path)
        m = self._span(text)
        body = _sub_once(self._key_rx(), lambda k: k.group(1) + str(value) + k.group(3),
                         m.group(1))
        _write(self.path, text[:m.start(1)] + body + text[m.end(1):])


class ListenerTimeout(Backend):
    """`timeout = N` (seconds) of the hypridle listener whose on-timeout contains `match`."""

    def __init__(self, path, match):
        self.path, self.match, self.files = path, match, (path,)

    def _find(self, text):
        for m in re.finditer(r"(?m)^listener\s*\{(.*?)^\}", text, re.S):
            if self.match in m.group(1):
                return m
        raise ConfigError(f"no hypridle listener matching {self.match!r}")

    _rx = r"(?m)^(\s*timeout\s*=\s*)(\d+)"

    def get(self):
        m = re.search(self._rx, self._find(_read(self.path)).group(1))
        if not m:
            raise ConfigError("listener has no timeout")
        return m.group(2)

    def set(self, value):
        text = _read(self.path)
        m = self._find(text)
        body = _sub_once(self._rx, lambda k: k.group(1) + str(int(value)), m.group(1))
        _write(self.path, text[:m.start(1)] + body + text[m.end(1):])


class ListenerEnable(Backend):
    """Enable/disable a whole hypridle `listener { ... }` block (matched the same way
    as ListenerTimeout) by commenting out its `timeout` and `on-timeout` lines together.
    Verified live: hypridle skips a listener left with only comments inside — no error,
    the other listeners are unaffected."""

    def __init__(self, path, match):
        self.path, self.match, self.files = path, match, (path,)

    def _find(self, text):
        for m in re.finditer(r"(?m)^listener\s*\{(.*?)^\}", text, re.S):
            if self.match in m.group(1):
                return m
        raise ConfigError(f"no hypridle listener matching {self.match!r}")

    _line_rx = r"(?m)^(\s*)(#\s*)?((?:timeout|on-timeout)\s*=.*)$"
    _timeout_rx = r"(?m)^(\s*)(#\s*)?(timeout\s*=.*)$"

    def get(self):
        body = self._find(_read(self.path)).group(1)
        m = re.search(self._timeout_rx, body)
        if not m:
            raise ConfigError("listener has no timeout line")
        return "false" if m.group(2) else "true"

    def set(self, value):
        on = to_bool(value)
        text = _read(self.path)
        m = self._find(text)
        body = re.sub(self._line_rx,
                      lambda k: k.group(1) + ("" if on else "# ") + k.group(3), m.group(1))
        _write(self.path, text[:m.start(1)] + body + text[m.end(1):])


class LineToggle(Backend):
    """Enable/disable one line by commenting it (`before_sleep_cmd = ...`)."""

    def __init__(self, path, key):
        self.path, self.key, self.files = path, key, (path,)
        self._rx = rf"(?m)^(\s*)(#\s*)?({re.escape(key)}\s*=.*)$"

    def get(self):
        m = re.search(self._rx, _read(self.path))
        if not m:
            raise ConfigError(f"{self.key} line not found")
        return "false" if m.group(2) else "true"

    def set(self, value):
        on = to_bool(value)
        t = _sub_once(self._rx, lambda m: m.group(1) + ("" if on else "# ") + m.group(3),
                      _read(self.path))
        _write(self.path, t)


class IniKey(Backend):
    """Top-level `key=value` (before the first [section]) — mako."""

    def __init__(self, path, key):
        self.path, self.key, self.files = path, key, (path,)
        self._rx = rf"(?m)^({re.escape(key)}\s*=\s*)(.*?)$"

    def _top(self, text):
        m = re.search(r"(?m)^\[", text)
        return text[:m.start()] if m else text

    def get(self):
        m = re.search(self._rx, self._top(_read(self.path)))
        if not m:
            raise ConfigError(f"{self.key} not found")
        return m.group(2).strip()

    def set(self, value):
        text = _read(self.path)
        top = self._top(text)
        new = _sub_once(self._rx, lambda k: k.group(1) + str(value), top)
        _write(self.path, new + text[len(top):])


class MakoFontSize(IniKey):
    """Just the size at the end of mako's top-level `font=Family Name 10`."""

    def __init__(self, path):
        super().__init__(path, "font")

    def get(self):
        m = re.search(r"(\d+(?:\.\d+)?)\s*$", super().get())
        if not m:
            raise ConfigError("font= has no size")
        return m.group(1)

    def set(self, value):
        fam = re.sub(r"\s*\d+(?:\.\d+)?\s*$", "", super().get())
        super().set(f"{fam} {int(float(value))}")


def _num(v):
    """8.0 -> '8', 1.5 -> '1.5': foot.ini keeps the short form a person would type."""
    f = float(v)
    return str(int(f)) if f == int(f) else f"{f:g}"


class FootKey(Backend):
    """`key=value` in one [section] of foot.ini (section=None: the main part before the first
    [header]). Leading whitespace is allowed (foot.ini has ` alpha=0.75`).
    bools: the panel's true/false <-> foot's yes/no.  percent: panel 75 <-> file 0.75.
    unset: that value comments the line out (`# line-height=` = the font's own metrics), and a
    commented line reads back as `unset`. A missing line is an error, never guessed.
    Every write is checked with `foot --check-config`; a rejected value is rolled back."""

    def __init__(self, path, section, key, bools=False, percent=False, unset=None):
        self.path, self.section, self.key, self.files = path, section, key, (path,)
        self.bools, self.percent, self.unset = bools, percent, unset
        self._rx = rf"(?m)^([ \t]*)(#[ \t]*)?({re.escape(key)}[ \t]*=[ \t]*)(.*?)[ \t]*$"

    def _span(self, text):
        if self.section is None:
            m = re.search(r"(?m)^\[", text)
            return 0, m.start() if m else len(text)
        m = re.search(rf"(?m)^\[{re.escape(self.section)}\][ \t]*$", text)
        if not m:
            raise ConfigError(f"[{self.section}] not found")
        n = re.search(r"(?m)^\[", text[m.end():])
        return m.end(), m.end() + n.start() if n else len(text)

    def _find(self, text):
        a, b = self._span(text)
        m = re.search(self._rx, text[a:b])
        if not m or (m.group(2) and self.unset is None):
            raise ConfigError(f"{self.key} not found")
        return a, m

    def get(self):
        _a, m = self._find(_read(self.path))
        if m.group(2):
            return str(self.unset)
        v = m.group(4)
        if self.bools:
            return "true" if to_bool(v) else "false"
        if self.percent:
            return _num(float(v) * 100)
        return v

    def _encode(self, value):
        if self.bools:
            return "yes" if to_bool(value) else "no"
        if self.percent:
            return _num(round(float(value) / 100, 2))
        return _num(value) if _is_num(value) else str(value)

    def _is_unset(self, value):
        if self.unset is None:
            return False
        if _is_num(value) and _is_num(self.unset):
            return float(value) == float(self.unset)
        return str(value) == str(self.unset)

    def set(self, value):
        text = _read(self.path)
        a, m = self._find(text)
        if self._is_unset(value):
            line = f"{m.group(1)}# {self.key}="
        else:
            line = f"{m.group(1)}{m.group(3)}{self._encode(value)}"
        _foot_write(self.path, text, text[:a + m.start()] + line + text[a + m.end():])


def _is_num(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def _foot_write(path, old, new):
    """Write foot.ini, then let foot itself judge it; on rejection put the old text back."""
    if new == old:
        return
    _write(path, new)
    r = subprocess.run(["foot", "--config", path, "--check-config"],
                       capture_output=True, text=True, timeout=10)
    if r.returncode:
        _write(path, old)
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise ConfigError("foot rejected it: " + (msg[-1] if msg else "invalid value"))


class FootFont(Backend):
    """One part of foot's `font=Family:size=8[:other=attrs]`: part='family' or 'size'."""

    def __init__(self, path, part):
        self.path, self.part, self.files = path, part, (path,)
        self._key = FootKey(path, None, "font")

    def get(self):
        fields = self._key.get().split(",")[0].split(":")
        if self.part == "family":
            return fields[0].strip()
        for f in fields[1:]:
            k, _, v = f.partition("=")
            if k.strip() == "size":
                return v.strip()
        raise ConfigError("font= has no :size=")

    def set(self, value):
        primary, sep, fallbacks = self._key.get().partition(",")
        fields = primary.split(":")
        if self.part == "family":
            fields[0] = str(value)
        else:
            for i, f in enumerate(fields[1:], 1):
                if f.partition("=")[0].strip() == "size":
                    fields[i] = f"size={_num(value)}"
                    break
            else:
                raise ConfigError("font= has no :size=")
        self._key.set(":".join(fields) + sep + fallbacks)


class FootPad(Backend):
    """x or y of foot's `pad=WxH [center…]` (the 4-value form is not offered: rejected)."""

    def __init__(self, path, axis):
        self.path, self.axis, self.files = path, axis, (path,)
        self._key = FootKey(path, None, "pad")

    def _parts(self):
        m = re.fullmatch(r"(\d+)x(\d+)(\s+\S+)?", self._key.get())
        if not m:
            raise ConfigError("pad= is not in the WxH form")
        return m

    def get(self):
        return self._parts().group(1 if self.axis == "x" else 2)

    def set(self, value):
        m = self._parts()
        x, y = m.group(1), m.group(2)
        if self.axis == "x":
            x = str(int(float(value)))
        else:
            y = str(int(float(value)))
        self._key.set(f"{x}x{y}{m.group(3) or ''}")


class Command(Backend):
    """Value lives in a program: get via one command, set via another (`{}` = value)."""

    def __init__(self, get_cmd, set_cmd, timeout=10):
        self.get_cmd, self.set_cmd, self.timeout = get_cmd, set_cmd, timeout   # long for a

    def get(self):
        # a hung or missing program disables the row (ConfigError), never the whole window
        try:
            r = subprocess.run(self.get_cmd, capture_output=True, text=True, timeout=5)
        except subprocess.TimeoutExpired:
            raise ConfigError(f"{os.path.basename(self.get_cmd[0])} did not answer in 5 s")
        except (OSError, subprocess.SubprocessError) as e:
            raise ConfigError(str(e))
        if r.returncode:
            raise ConfigError(r.stderr.strip() or "command failed")
        return r.stdout.strip()

    def set(self, value):
        cmd = [str(value) if a == "{}" else a for a in self.set_cmd]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise ConfigError(f"{os.path.basename(cmd[0])} did not finish in {self.timeout} s")
        except (OSError, subprocess.SubprocessError) as e:
            raise ConfigError(str(e))
        if r.returncode:
            raise ConfigError(r.stderr.strip() or "command failed")


class ClockFormat(Backend):
    """12- or 24-hour clock on the bar and the lock screen (Settings › Date & time).
    Bar: the time printf in waybar/scripts/phrase.sh, which draws the clock (custom/phrase; the
    "clock" module in config.jsonc is unused), `%(%-I:%M %p)T` <-> `%(%H:%M)T`; hyprlock: its time
    label (`text = $TIME12` <-> `$TIME`). Value "true" = 24-hour. The bar script is the truth
    when reading; a write changes both, in place (atomic replace, so the running loop keeps its
    old copy until Waybar restarts)."""
    _WB = re.compile(r"(?m)^([^#\n]*\bprintf -v ttime '%\()(%-I:%M %p|%H:%M)(\)T')")
    _LK = re.compile(r"(?m)^(\s*text\s*=\s*)\$TIME(12)?(\s*)$")

    def __init__(self, waybar, lock):
        self.waybar, self.lock, self.files = waybar, lock, (waybar, lock)

    def get(self):
        m = self._WB.search(_read(self.waybar))
        if not m:
            raise ConfigError("bar clock (printf -v ttime in phrase.sh) not found")
        return "true" if m.group(2) == "%H:%M" else "false"

    def set(self, value):
        h24 = to_bool(value)
        wb, lk = _read(self.waybar), _read(self.lock)
        new_wb, n = self._WB.subn(lambda m: m.group(1) + ("%H:%M" if h24 else "%-I:%M %p")
                                  + m.group(3), wb)
        new_lk, k = self._LK.subn(lambda m: m.group(1) + ("$TIME" if h24 else "$TIME12")
                                  + m.group(3), lk)
        if not n or not k:
            raise ConfigError("clock line not found in " + ("phrase.sh" if not n else
                                                           "hyprlock.conf"))
        if new_wb != wb:
            _write(self.waybar, new_wb)
        if new_lk != lk:
            _write(self.lock, new_lk)


class MakoDnd(Backend):
    """Do Not Disturb = mako's `do-not-disturb` mode (same switch the Waybar module flips)."""

    def get(self):
        r = subprocess.run(["makoctl", "mode"], capture_output=True, text=True, timeout=5)
        if r.returncode:
            raise ConfigError("mako is not running")
        return "true" if "do-not-disturb" in r.stdout.split() else "false"

    def set(self, value):
        flag = "-a" if to_bool(value) else "-r"
        r = subprocess.run(["makoctl", "mode", flag, "do-not-disturb"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode:
            raise ConfigError(r.stderr.strip() or "makoctl failed")
        subprocess.run(["pkill", "-RTMIN+11", "-x", "waybar"])   # refresh the bar's DND icon


class SysfsRoot(Backend):
    """A root-owned sysfs knob (CPU turbo, performance cap): read directly, write
    through pkexec so polkit asks for the password. Not persistent — resets at reboot.
    invert=True for no_turbo-style files where 0 means "on"."""

    def __init__(self, path, invert=False):
        self.path, self.invert = path, invert

    def get(self):
        try:
            raw = _read(self.path).strip()
        except OSError as e:
            raise ConfigError(f"cannot read {self.path}: {e.strerror}")
        if self.invert:
            return "true" if raw == "0" else "false"
        return raw

    def set(self, value):
        if self.invert:
            n = 0 if to_bool(value) else 1
        else:
            n = int(value)                       # int() = nothing else reaches the shell
        r = subprocess.run(["pkexec", "sh", "-c", f"echo {n} > {self.path}"],
                           capture_output=True, text=True, timeout=120)
        if r.returncode in (126, 127):
            raise ConfigError("authentication cancelled")
        if r.returncode:
            raise ConfigError(r.stderr.strip() or "write failed")


# --- apply actions: how a changed file takes effect --------------------------

def _spawn(cmd):
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def restart_hypridle():
    # By process NAME (-x), never -f: -f would match this very process.
    subprocess.run(["pkill", "-x", "hypridle"])
    time.sleep(0.3)
    _spawn(["hypridle"])
    return "hypridle restarted"


def hypr_reload():
    subprocess.run(["hyprctl", "reload"], capture_output=True)
    return "Hyprland reloaded"


def mako_reload():
    subprocess.run(["makoctl", "reload"], capture_output=True)
    return "mako reloaded"


def next_lock():
    return "used the next time the screen locks"


def applied():
    return "applied"


def restart_waybar():
    """Like waybar/scripts/bar-position.sh: kill and start again, never SIGUSR2 (it segfaults
    Waybar while media plays: troubleshooting/waybar-reload-crash). Detached, so it survives us."""
    subprocess.Popen(["setsid", "--fork", "sh", "-c",
                      "killall waybar 2>/dev/null; sleep 0.4; hyprctl dispatch exec waybar"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "Waybar restarted"


def next_terminal():
    # foot reads foot.ini only when a window starts; there is no reload signal for it
    return "used by terminal windows opened from now on"


def apply_cursor():
    """Fires after $cursorTheme / $cursorSize change (variables.conf, via
    HyprVar). `hyprctl setcursor` is needed on top of the persisted `env =
    XCURSOR_THEME/XCURSOR_SIZE` lines in hyprland.conf because those only
    take effect for processes started after Hyprland -- with
    no_hardware_cursors = true, Hyprland's own already-running cursor
    renderer needs this live call to pick up the change immediately."""
    theme = HyprVar(os.path.join(CONF, "hypr", "variables.conf"), "cursorTheme").get()
    size = HyprVar(os.path.join(CONF, "hypr", "variables.conf"), "cursorSize").get()
    subprocess.run(["hyprctl", "setcursor", theme, size], capture_output=True)
    return "cursor applied"


def nightlight_apply():
    """Settings › Night light wrote state.json: nightlight.sh shows it if night light is on and
    starts / stops / nudges the schedule watcher."""
    import nightlight_model as NL
    r = subprocess.run([NL.SCRIPT, "apply"], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise ConfigError(r.stderr.strip() or "nightlight.sh apply failed")
    d = NL.live()
    if not d.get("available"):
        return "saved · hyprsunset is not installed, so nothing changes on screen"
    return "applied to the screen" if d.get("on") else "saved · used when night light is on"


ACTIONS = {"applied": applied, "hypridle": restart_hypridle, "hyprland": hypr_reload,
           "mako": mako_reload, "next-lock": next_lock, "cursor": apply_cursor,
           "terminal": next_terminal, "nightlight": nightlight_apply,
           "waybar": restart_waybar, None: lambda: "saved"}
