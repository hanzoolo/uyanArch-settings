"""Settings > Input: the cursor and the screen zoom, live.

Cursor: the chosen theme's own Xcursor images (read from /usr/share/icons/<theme>/cursors or the
user's icon dirs), the nominal size nearest the chosen size scaled to it, drawn at real pixel
size over a 1:1 piece of your wallpaper: arrow, hand, text beam, grab and the animated busy
cursor. Breathing animates base -> base + 8 px with the same triangle wave and period as
hypr/scripts/cursor-motion-daemon.sh; colour rotation steps through the installed Moga-Neon
colours like the daemon does (shown faster than the real interval when that is long, and it says
so).

Screen zoom: a still of your screen grabbed with grim when the page opens (in a worker thread,
kept in memory only, dropped when you leave the page),
with the part a zoom factor would fill the screen with outlined, and that part magnified below.

Mouse, touchpad and keyboard rows have nothing to draw; the caption says how to feel them.
"""
from __future__ import annotations

import time

import cairo

import layers as L  # noqa: E402
import preview_data as D  # noqa: E402

SHAPES = (("left_ptr", "arrow"), ("pointer", "link"), ("text", "text"), ("grab", "grab"),
          ("wait", "busy"))
FEEL = "Nothing to see: try it with the mouse or touchpad (it applies as soon as you change it)"


class Preview(L.DrawnPreview):
    TARGETS = {**{sid: None for sid in ("msens", "maccel", "mnat", "mscroll", "tpscroll",
                                         "tptype", "tptap", "tpnat", "krate", "kdelay",
                                         "tpslide", "tpslidestep", "alttabsize", "alttaball")},
               "curtheme": "cursor", "cursize": "size", "curpulse": "pulse",
               "curpulsespd": "pulse", "currotate": "rotate", "currotatespd": "rotate",
               "curzoom": "zoom", "curzoomrigid": "zoom"}
    NOT_VISUAL = {**{sid: FEEL for sid in ("msens", "maccel", "mnat", "mscroll", "tpscroll",
                                            "tptype", "tptap", "tpnat")},
                  "krate": "Nothing to see: hold a key in Settings' search box to feel it",
                  "kdelay": "Nothing to see: hold a key in Settings' search box to feel it",
                  "tpslide": "Nothing to see: slide 3 fingers sideways on the touchpad",
                  "tpslidestep": "Nothing to see: slide 3 fingers sideways on the touchpad",
                  "alttabsize": "Nothing to see here: press Alt+Tab to see the new size",
                  "alttaball": "Nothing to see here: press Alt+Tab"}
    DETAIL_H = 200

    def __init__(self, frame):
        self.wall = None
        self.screen = None           # grim still of the focused monitor, half size
        self.mon = dict(D.FALLBACK_MONITOR)
        self.cpos = None
        self.frames = {}             # (theme, size, shape) -> [(surface, xhot, yhot, delay)]
        self.colours = D.neon_colours()
        self.t0 = time.monotonic()
        self._anim = 0
        super().__init__(frame)

    def read(self):                                   # worker thread (layers.DrawnPreview)
        mons = D.monitors()
        mon = next((m for m in mons if m.get("focused")), mons[0])
        return {"mon": mon, "cpos": D.cursor_pos(),
                "wall": L.load_image(D.wallpaper_small(D.wallpapers().get(mon["name"])),
                                     1920, 1080),
                "screen": L.load_png_bytes(D.grim(output=mon["name"], scale=0.5))}

    def apply(self, data):
        self.mon, self.wall, self.cpos = data["mon"], data["wall"], data["cpos"]
        self.screen = data["screen"]
        notes = []
        if self.screen is None:
            notes.append("the screen could not be captured: the wallpaper stands in for zoom")
        self.status.set_text("Cursors from the theme's own files, at real size. Screen zoom uses "
                             "a still of your screen taken when this page opened (kept in "
                             "memory only)." + (" " + "; ".join(notes) + "." if notes else ""))
        self._sync_anim()

    def start(self):
        super().start()
        self._sync_anim()                    # the cursors move before the screen still arrives

    def stop(self):
        super().stop()
        self._anim = 0
        self.screen = None           # the still is not kept once you leave the page

    def on_values(self, old, new):
        if self.running:
            self._sync_anim()

    def _sync_anim(self):
        if not self._anim and self.running:
            self._anim = self.every(100, self._tick)

    def _tick(self):
        if self.focus == "zoom":                     # a still: nothing moves
            return True
        self.thumb.queue_draw()
        if self.focus in ("cursor", "size", "pulse", "rotate"):
            self.detail.queue_draw()
        return True

    # -- cursor images ---------------------------------------------------------
    def _theme(self):
        theme = self.v("curtheme") or "Adwaita"
        if self.v("currotate"):
            iv = max(1.0, float(self.v("currotatespd", 20)))
            shown_iv = min(iv, 2.0)                      # faster than real when it is long
            i = int((time.monotonic() - self.t0) / shown_iv) % len(self.colours)
            theme = f"Moga-Neon-{self.colours[i]}"
        return theme

    def _size(self):
        base = float(self.v("cursize", 24))
        if self.v("curpulse"):
            period = max(0.5, float(self.v("curpulsespd", 4)))
            phase = ((time.monotonic() - self.t0) / period) % 1.0
            tri = phase * 2 if phase < 0.5 else (1 - phase) * 2
            return int(base + tri * 8)
        return int(base)

    def _frames(self, theme, size, shape):
        key = (theme, size, shape)
        if key not in self.frames:
            path = D.cursor_file(theme, shape) or D.cursor_file(theme, "default")
            out = []
            for w, h, xh, yh, delay, data, nominal in (D.read_xcursor(path, size)
                                                       if path else []):
                surf = cairo.ImageSurface.create_for_data(bytearray(data), cairo.FORMAT_ARGB32,
                                                          w, h, w * 4)
                out.append((surf, xh, yh, max(delay, 20), nominal))
            self.frames[key] = out
            if len(self.frames) > 200:                   # pulse sizes x themes: keep it small
                self.frames.pop(next(iter(self.frames)))
        return self.frames[key]

    def _cursor(self, cr, shape, x, y, size, theme, k=1.0):
        """Draw one cursor with its hotspot at x,y, `size` px tall (x k)."""
        frames = self._frames(theme, size, shape)
        if not frames:
            return False
        if len(frames) > 1:
            total = sum(f[3] for f in frames)
            t = int((time.monotonic() - self.t0) * 1000) % total
            for f in frames:
                if t < f[3]:
                    break
                t -= f[3]
        else:
            f = frames[0]
        surf, xh, yh, _d, nominal = f
        sc = size / max(1, nominal) * k
        cr.save()
        cr.translate(x - xh * sc, y - yh * sc)
        cr.scale(sc, sc)
        cr.set_source_surface(surf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint()
        cr.restore()
        return True

    # -- captions --------------------------------------------------------------
    def caption_for(self, sid):
        t = self.focus
        if t in ("cursor", "size"):
            return f"{self._theme()} at {self.v('cursize', 24):.0f} px, drawn at real size"
        if t == "pulse":
            return (f"Breathes {self.v('cursize', 24):.0f} → {self.v('cursize', 24) + 8:.0f} px "
                    f"every {self.v('curpulsespd', 4):g} s" if self.v("curpulse")
                    else "Off: the cursor keeps one size")
        if t == "rotate":
            if not self.v("currotate"):
                return "Off: the cursor keeps the chosen theme"
            iv = float(self.v("currotatespd", 20))
            fast = " (shown every 2 s here)" if iv > 2 else ""
            return f"Changes colour every {iv:g} s through {len(self.colours)} colours{fast}"
        if t == "zoom":
            z = float(self.v("curzoom", 1.0))
            if z <= 1.0:
                return "1.0×: zoom is off"
            how = ("the view moves only when the pointer pushes its edge" if self.v("curzoomrigid")
                   else "the view stays centred on the pointer")
            return f"{z:g}× — the outlined part fills the screen; {how}"
        return ""

    # -- drawing ---------------------------------------------------------------
    def _zoom_rect(self, mw, mh):
        z = max(1.0, float(self.v("curzoom", 1.0)))
        zw, zh = mw / z, mh / z
        cx, cy = self.cpos or (mw / 2, mh / 2)
        cx = min(max(cx - self.mon.get("x", 0), zw / 2), mw - zw / 2)
        cy = min(max(cy - self.mon.get("y", 0), zh / 2), mh - zh / 2)
        return cx - zw / 2, cy - zh / 2, zw, zh

    def draw_thumb(self, cr, w, h):
        if self.focus == "zoom":
            self._thumb_zoom(cr, w, h)
            return
        # a 1:1 piece of the wallpaper (its middle) so the cursors show at their real size
        if self.wall is not None:
            pw, ph = self.wall.get_width(), self.wall.get_height()
            L.paint_cover(cr, self.wall, 0, 0, w, h, src=((pw - w) / 2, (ph - h) / 2, w, h))
        else:
            L.fallback_ground(cr, 0, 0, w, h)
        size, theme = self._size(), self._theme()
        step = w / len(SHAPES)
        for i, (shape, name) in enumerate(SHAPES):
            cx = step * i + step / 2 - 6
            cy = h / 2 - 10
            ok = self._cursor(cr, shape, cx, cy, size, theme)
            L.label_chip(cr, name if ok else f"{name}: none", cx - 14, h - 28, (1, 1, 1), 9)
        hl = self.hl()
        if self.focus in ("cursor", "size", "pulse", "rotate"):
            L.label_chip(cr, f"{theme} · {size} px", 8, 8, hl)
        else:
            L.label_chip(cr, f"{theme} · {size} px", 8, 8, (1, 1, 1))

    def _thumb_zoom(self, cr, w, h):
        mw = self.mon["width"] / (self.mon.get("scale") or 1)
        mh = self.mon["height"] / (self.mon.get("scale") or 1)
        k = min(w / mw, h / mh)
        src = self.screen or self.wall
        if not L.paint_cover(cr, src, 0, 0, mw * k, mh * k):
            L.fallback_ground(cr, 0, 0, mw * k, mh * k)
        x, y, zw, zh = self._zoom_rect(mw, mh)
        if zw < mw:
            L.dim_except(cr, mw * k, mh * k, [(x * k, y * k, zw * k, zh * k)])
        L.outline(cr, x * k, y * k, zw * k, zh * k, self.hl(), 2)
        if self.cpos:
            self._cursor(cr, "left_ptr", (self.cpos[0] - self.mon.get("x", 0)) * k,
                         (self.cpos[1] - self.mon.get("y", 0)) * k, 16,
                         self.v("curtheme") or "Adwaita")

    def draw_detail(self, cr, w, h):
        hl = self.hl()
        if self.focus == "zoom":
            mw = self.mon["width"] / (self.mon.get("scale") or 1)
            mh = self.mon["height"] / (self.mon.get("scale") or 1)
            x, y, zw, zh = self._zoom_rect(mw, mh)
            src = self.screen or self.wall
            if src is not None:
                sk = src.get_width() / mw
                kk = min(w / zw, h / zh)
                L.paint_cover(cr, src, (w - zw * kk) / 2, 0, zw * kk, zh * kk,
                              src=(x * sk, y * sk, zw * sk, zh * sk))
            else:
                L.fallback_ground(cr, 0, 0, w, h)
            L.label_chip(cr, f"what fills the screen at {float(self.v('curzoom', 1)):g}×", 8, 8, hl)
            return
        # the arrow magnified 3x beside the real-size one, with a size ruler
        cr.set_source_rgba(0.5, 0.5, 0.5, 0.08)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        size, theme = self._size(), self._theme()
        self._cursor(cr, "left_ptr", 40, 40, size, theme)
        L.label_chip(cr, "real size", 14, 40 + size + 12, (1, 1, 1), 9)
        self._cursor(cr, "left_ptr", 150, 20, size, theme, k=3.0)
        L.arrow_dim(cr, 130, 20, 130, 20 + size * 3, hl, f"{size} px")
        L.label_chip(cr, "3× bigger", 150, h - 26, (1, 1, 1), 9)
