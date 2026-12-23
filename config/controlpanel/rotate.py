#!/usr/bin/env python3
"""Wallpaper rotation — change the wallpaper by key or on a timer. No GTK in here.

    rotate.py next | prev   change the desktop wallpaper now (SUPER+ALT+W / +SHIFT)
    rotate.py daemon        the timer loop; started once from hyprland.conf

The wallpapers come from the current look's pool (themes.pool: its folders plus any
ticked files, else ~/Pictures/Wallpapers). Settings live in themes/user.json under
"rotate" and are re-read every tick, so the Settings window never has to restart
anything:

    desktop_min  change the desktop wallpaper every N minutes (0 = never)
    lock_min     change the lock-screen wallpaper every N minutes (0 = it follows the
                 desktop wallpaper, as it always did)
    shuffle      pick a random wallpaper instead of the next one
"""

import fcntl
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import themes as T  # noqa: E402

ROOT = os.path.expanduser("~/.config")
LOCK = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "wallpaper-rotate.lock")
TICK = 15                     # seconds between looks at the settings
DEFAULTS = {"desktop_min": 0, "lock_min": 0, "shuffle": False}


def settings():
    r = T._user().get("rotate", {})
    out = dict(DEFAULTS)
    for k in ("desktop_min", "lock_min"):
        try:
            out[k] = max(0, int(r.get(k, 0)))
        except (TypeError, ValueError):
            pass
    out["shuffle"] = bool(r.get("shuffle", False))
    return out


def save_settings(**changes):
    u = T._user()
    u.setdefault("rotate", {}).update(changes)
    T._dump(T.USER_FILE, u)


def current_lock():
    """The background path hyprlock.conf currently names, or None."""
    import re
    try:
        text = open(os.path.join(ROOT, "hypr", "hyprlock.conf"), encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(r"(?ms)^background\s*\{.*?^[ \t]*path[ \t]*=[ \t]*([^\n]*?)[ \t]*$", text)
    return m.group(1) if m else None


def change_desktop(step=1):
    """Show the next (or, step=-1, previous) wallpaper of the current look. Returns its path."""
    cur = T.current()
    s = settings()
    path = T.next_in_set(cur, T.wallpaper_for(cur), step, s["shuffle"])
    if not path:
        return None
    T.set_active(cur, path)
    if s["lock_min"] == 0:                       # the lock screen follows the desktop
        T.set_lock_wallpaper(ROOT, path)
    subprocess.run(["awww", "img", os.path.expanduser(path), "--transition-type", "grow",
                    "--transition-duration", "1", "--transition-fps", "60"],
                   capture_output=True)
    return path


def change_lock():
    """Give the lock screen its own next wallpaper from the current look's pool."""
    path = T.next_in_set(T.current(), current_lock(), 1, settings()["shuffle"])
    if path:
        T.set_lock_wallpaper(ROOT, path)
    return path


def is_running():
    """True if a daemon holds the lock (probe, then let go)."""
    try:
        fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def ensure_running():
    """Start the daemon if it is not up (used when a timer is switched on)."""
    if not is_running():
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "daemon"],
                         start_new_session=True, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


def daemon(tick=TICK):
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return                                   # already running
    last = {"desktop": time.monotonic(), "lock": time.monotonic()}
    while True:
        now = time.monotonic()
        try:
            s = settings()
            for key, mins, act in (("desktop", s["desktop_min"], change_desktop),
                                   ("lock", s["lock_min"], change_lock)):
                if mins == 0:
                    last[key] = now              # off: a later switch-on counts from then
                elif now - last[key] >= mins * 60:
                    last[key] = now
                    act()
        except Exception as e:                   # a bad tick must never end the loop
            print(f"wallpaper-rotate: {e}", file=sys.stderr)
        time.sleep(tick)


def main(argv):
    cmd = argv[0] if argv else "next"
    if cmd in ("next", "prev"):
        path = change_desktop(1 if cmd == "next" else -1)
        if not path:
            return 1
        print(f"Selected: {os.path.expanduser(path)}")
        return 0
    if cmd == "daemon":
        daemon()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
