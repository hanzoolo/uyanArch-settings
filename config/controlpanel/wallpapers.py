"""Wallpaper helpers for the Looks window. No GTK in here.

  * thumbnails: 16:9 JPEGs cached under ~/.cache/controlpanel/thumbs (the originals
    are up to 12800x7200, far too big to decode for a grid)
  * auto_palette(): a full theme palette pulled from one wallpaper (Pillow only)
"""

import colorsys
import hashlib
import json
import os

from PIL import Image, ImageOps

import themes as T

Image.MAX_IMAGE_PIXELS = None          # local, trusted files; one is a 92-megapixel PNG

CACHE = os.environ.get("CP_CACHE_DIR", os.path.expanduser("~/.cache/controlpanel"))
THUMB_DIR = os.path.join(CACHE, "thumbs")
EXTS = (".jpg", ".jpeg", ".png", ".webp")
THUMB_SIZE = (320, 180)


def image_files(directory=T.WALL_DIR):
    if not os.path.isdir(directory):
        return []
    return sorted(os.path.join(directory, f) for f in os.listdir(directory)
                  if f.lower().endswith(EXTS))


def _open_small(path, box):
    im = Image.open(path)
    im.draft("RGB", box)               # JPEG: decode at reduced size (much faster)
    return im.convert("RGB")


def thumb_for(path):
    """Path of the cached thumbnail for `path`, creating it if needed."""
    path = os.path.expanduser(path)
    key = hashlib.sha1(f"{path}:{os.path.getmtime(path)}".encode()).hexdigest()[:16]
    out = os.path.join(THUMB_DIR, key + ".jpg")
    if not os.path.exists(out):
        os.makedirs(THUMB_DIR, exist_ok=True)
        im = ImageOps.fit(_open_small(path, (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2)),
                          THUMB_SIZE, Image.LANCZOS)
        tmp = out + ".tmp"
        im.save(tmp, "JPEG", quality=82)
        os.replace(tmp, out)
    return out


# ------------------------------------------------------------------- colour maths
def _lin(c):
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    r, g, b = (_lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def dominant(path, n=8):
    """[(rgb 0..1, share)] of the n dominant colours, largest first."""
    im = _open_small(os.path.expanduser(path), (400, 400))
    im.thumbnail((200, 200))
    q = im.quantize(colors=n, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    total = sum(c for c, _ in q.getcolors())
    out = [(tuple(pal[i * 3 + k] / 255 for k in range(3)), c / total)
           for c, i in sorted(q.getcolors(), reverse=True)]
    return out


# Family hues used when the picture has no colour for a family (degrees)
FAMILY_HUE = {"red": 355, "amber": 38, "green": 140, "cyan": 190, "blue": 220, "purple": 275}


def _hex(rgb):
    return "#" + T.rgb_hex(rgb)


def auto_palette(path, light=False):
    """Build a theme palette from one wallpaper. Returns the theme dict (also see save_auto)."""
    cols = dominant(path)
    chrom = []
    for rgb, share in cols:
        h, l, s = colorsys.rgb_to_hls(*rgb)
        if s >= 0.25 and 0.15 <= l <= 0.9:
            chrom.append((share * s, h, s, rgb))
    chrom.sort(reverse=True)
    if chrom:
        acc_h, acc_s = chrom[0][1], chrom[0][2]
    else:                                             # a greyscale picture: neutral steel blue
        acc_h, acc_s = 215 / 360, 0.5
    fam_l = 0.36 if light else 0.64
    fam_s = max(0.55, min(0.9, acc_s))
    pal = {}
    best = {}
    for w, h, s, _rgb in chrom:                       # strongest picture colour per family
        best.setdefault(T.bucket(h), (h, s))
    for fam, deg in FAMILY_HUE.items():
        h, s = best.get(fam, (deg / 360, fam_s))
        pal[fam] = colorsys.hls_to_rgb(h, fam_l, max(0.55, min(0.9, s)))
    if light:
        bg = colorsys.hls_to_rgb(acc_h, 0.955, 0.25)
        fg = colorsys.hls_to_rgb(acc_h, 0.13, 0.2)
    else:
        bg = colorsys.hls_to_rgb(acc_h, 0.06, min(0.45, acc_s))
        fg = colorsys.hls_to_rgb(acc_h, 0.92, 0.25)
    hh, ll, ss = colorsys.rgb_to_hls(*fg)               # nudge fg until it reads (WCAG AAA 7:1)
    while contrast(fg, bg) < 7 and 0.02 < ll < 0.98:
        ll += -0.02 if light else 0.02
        fg = colorsys.hls_to_rgb(hh, ll, ss)
    accent = colorsys.hls_to_rgb(acc_h, fam_l, fam_s)
    d = {"name": "From wallpaper", "dark": not light,
         "description": f"Colours pulled from {os.path.basename(path)}.",
         "bg": _hex(bg), "fg": _hex(fg), "border_active": _hex(accent), "edge_tint": 0.6,
         "scheme": "light" if light else "dark", "source": os.path.expanduser(path)}
    for fam in FAMILY_HUE:
        d[fam] = _hex(pal[fam])
    return d


def save_auto(path, light=False):
    d = auto_palette(path, light)
    p = os.path.join(T.THEME_DIR, "auto.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=1)
    os.replace(tmp, p)
    return d
