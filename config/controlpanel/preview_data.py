"""The real pieces the Settings previews draw with -- read-only, no GTK.

Every function returns plain data (or None) and never raises: a preview falls back to a drawn
stand-in and says so. Nothing here changes the desktop: `hyprctl` is only asked questions (`-j`
queries), `awww query` only reads, `grim` only reads the screen (into memory; the one file written
is the Waybar snapshot cache in ~/.cache/controlpanel/), and theme/config files are only opened.
`wallpaper_small` writes a screen-sized copy of a wallpaper into the same cache.

Tests replace these functions with fixtures (tests/gui_previews.py).
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import struct
import subprocess

CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                     "controlpanel")
BAR_CACHE = os.path.join(CACHE, "waybar-bar.png")
MAKO = os.path.expanduser("~/.config/mako/config")
ICON_DIRS = (os.path.expanduser("~/.local/share/icons"), os.path.expanduser("~/.icons"),
             "/usr/share/icons")
FALLBACK_MONITOR = {"name": "eDP-1", "description": "Laptop screen", "x": 0, "y": 0,
                    "width": 1920, "height": 1080, "scale": 1.0, "refreshRate": 60.0,
                    "focused": True, "placeholder": True}


def _run(cmd, timeout=3, binary=False):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, text=not binary)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _hypr_json(what):
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None
    out = _run(["hyprctl", what, "-j"])
    try:
        return json.loads(out) if out else None
    except ValueError:
        return None


# ---------------------------------------------------------------------- screens
def monitors() -> list[dict]:
    """Active monitors as Hyprland reports them; one 1920x1080 placeholder when unknown."""
    mons = _hypr_json("monitors")
    if not mons:
        return [dict(FALLBACK_MONITOR)]
    keep = ("name", "description", "x", "y", "width", "height", "scale", "refreshRate",
            "focused", "transform")
    out = [{k: m.get(k) for k in keep} for m in mons if not m.get("disabled")]
    return out or [dict(FALLBACK_MONITOR)]


def wallpapers() -> dict[str, str]:
    """output name -> image path, from `awww query` (one line per output)."""
    out = _run(["awww", "query"]) or ""
    res = {}
    for line in out.splitlines():
        m = re.search(r"^\W*([\w.-]+):.*image: (\S.*)$", line)
        if m and os.path.isfile(m.group(2).strip()):
            res[m.group(1)] = m.group(2).strip()
    return res


WALL_KEEP = 4                  # small wallpaper copies kept in the cache (newest first)


def wallpaper_small(path: str | None, max_w: int = 1920, max_h: int = 1080) -> str | None:
    """A copy of wallpaper `path` no bigger than max_w x max_h, cached in ~/.cache/controlpanel/
    (named by the path and its mtime), else `path` itself; None for no path. Wallpapers are often
    far bigger than the screen (4625x2600, 11 MB): decoding one took ~400 ms on every Settings
    launch, the small copy a few tens. Slow the first time: call it off the GTK thread."""
    if not path or not os.path.isfile(path):
        return None
    try:
        st = os.stat(path)
        tag = hashlib.sha1(path.encode()).hexdigest()[:12]
        out = os.path.join(CACHE, f"wall-{tag}-{int(st.st_mtime)}-{max_w}x{max_h}.png")
        if os.path.isfile(out):
            return out
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        w, h = GdkPixbuf.Pixbuf.get_file_info(path)[1:]
        if w <= max_w and h <= max_h:
            return path                                  # already small: use it as it is
        pb = GdkPixbuf.Pixbuf.new_from_file_at_size(path, max_w, max_h)
        os.makedirs(CACHE, exist_ok=True)
        tmp = f"{out}.{os.getpid()}.{id(pb)}.tmp"
        pb.savev(tmp, "png", [], [])
        os.replace(tmp, out)
        old = sorted(glob.glob(os.path.join(CACHE, "wall-*.png")), key=os.path.getmtime,
                     reverse=True)
        for f in old[WALL_KEEP:]:
            try:
                os.remove(f)
            except OSError:
                pass
        return out
    except Exception:                                    # noqa: BLE001  (GLib.Error, OSError)
        return path


def cursor_pos():
    out = _run(["hyprctl", "cursorpos"]) if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else None
    try:
        x, y = (int(float(v)) for v in out.strip().split(","))
        return x, y
    except (AttributeError, ValueError):
        return None


def grim(geometry: str | None = None, output: str | None = None, scale: float | None = None):
    """PNG bytes of part of the screen (read-only), or None."""
    if not os.environ.get("WAYLAND_DISPLAY"):
        return None
    cmd = ["grim"]
    if scale:
        cmd += ["-s", f"{scale:g}"]
    if geometry:
        cmd += ["-g", geometry]
    elif output:
        cmd += ["-o", output]
    cmd += ["-t", "png", "-"]
    return _run(cmd, timeout=5, binary=True)


# ---------------------------------------------------------------------- Waybar
def waybar_layer():
    """(monitor name, x, y, w, h, shown) of Waybar's layer surface, or None. Waybar on level 2
    (top) is shown; level 1 (bottom) is how bar-autohide parks it while hidden."""
    layers = _hypr_json("layers")
    if not layers:
        return None
    for mon, v in layers.items():
        for lvl, items in v.get("levels", {}).items():
            for it in items:
                if it.get("namespace") == "waybar":
                    return (mon, it["x"], it["y"], it["w"], it["h"], str(lvl) == "2")
    return None


def waybar_snapshot() -> tuple[str | None, str]:
    """A real picture of the bar: grabbed now when it is shown, else the last one grabbed.
    Returns (png path or None, how it was got)."""
    lay = waybar_layer()
    if lay and lay[5]:
        _mon, x, y, w, h, _shown = lay
        png = grim(geometry=f"{x},{y} {w}x{h}")
        if png:
            try:
                os.makedirs(CACHE, exist_ok=True)
                tmp = BAR_CACHE + ".tmp"
                with open(tmp, "wb") as fh:
                    fh.write(png)
                os.replace(tmp, BAR_CACHE)
                return BAR_CACHE, "a snapshot of your bar, just now"
            except OSError:
                pass
    if os.path.isfile(BAR_CACHE):
        return BAR_CACHE, "a snapshot of your bar from when it was last shown"
    return None, "your bar is hidden right now (auto-hide): a drawn stand-in until it shows"


# ---------------------------------------------------------------------- mako
def mako_defaults(path: str = MAKO) -> dict:
    """The [default] part of mako's config (everything before the first [criteria])."""
    out = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if s.startswith("["):
                    break
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def mako_colour(text: str | None, fallback=(0.06, 0.06, 0.06, 0.8)):
    """#RGB / #RRGGBB / #RRGGBBAA -> (r, g, b, a) floats."""
    if not text:
        return fallback
    h = text.strip().lstrip("#")
    try:
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return (r, g, b, a)
    except ValueError:
        return fallback


def font_family(font: str | None, fallback="Sans") -> str:
    """'JetBrainsMono Nerd Font 10' -> 'JetBrainsMono Nerd Font'."""
    if not font:
        return fallback
    return re.sub(r"\s+\d+(\.\d+)?\s*$", "", font.strip()) or fallback


# ---------------------------------------------------------------------- cursors
def cursor_file(theme: str, name: str) -> str | None:
    for base in ICON_DIRS:
        p = os.path.join(base, theme, "cursors", name)
        if os.path.exists(p):
            return os.path.realpath(p)
    return None


def read_xcursor(path: str, size: int):
    """The frames of the nominal size nearest `size`, as [(w, h, xhot, yhot, delay_ms, argb
    bytes, nominal size)], or []. Scale by the nominal size, not the image width: some themes'
    images are wider than their nominal size. Xcursor: 'Xcur' header, a table of contents, then image chunks of
    little-endian ARGB32 (premultiplied), the layout cairo's FORMAT_ARGB32 uses."""
    try:
        with open(path, "rb") as fh:
            d = fh.read()
        magic, _hsize, _ver, ntoc = struct.unpack_from("<4sIII", d, 0)
        if magic != b"Xcur":
            return []
        toc = [struct.unpack_from("<III", d, 16 + i * 12) for i in range(ntoc)]
        sizes = sorted({sub for typ, sub, _pos in toc if typ == 0xFFFD0002})
        if not sizes:
            return []
        best = min(sizes, key=lambda s: (abs(s - size), s))
        frames = []
        for typ, sub, pos in toc:
            if typ != 0xFFFD0002 or sub != best:
                continue
            _ch, _ct, _cs, _cv, w, h, xh, yh, delay = struct.unpack_from("<9I", d, pos)
            start = pos + 36
            frames.append((w, h, xh, yh, delay, d[start:start + w * h * 4], best))
        return frames
    except (OSError, struct.error):
        return []


def neon_colours() -> list[str]:
    """The Moga-Neon colours the rotation effect cycles (same discovery as
    hypr/scripts/cursor-motion-daemon.sh: every Moga-Neon-* theme that ships cursors)."""
    found = set()
    for base in ("/usr/share/icons", os.path.expanduser("~/.local/share/icons")):
        for d in glob.glob(os.path.join(base, "Moga-Neon-*", "cursors")):
            found.add(os.path.basename(os.path.dirname(d))[len("Moga-Neon-"):])
    return sorted(found) or ["Cyan"]
