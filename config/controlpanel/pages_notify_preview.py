"""Settings > Notifications: a live drawing of mako's popups.

mako only draws on the real desktop (a Wayland layer surface), so this is a drawing, not a
screenshot: the rows' displayed values (width, height, font size, icon size, border, padding,
corner, how many stay visible, timeout, Do Not Disturb) plus what the rows don't cover, read from
the [default] part of ~/.config/mako/config: colours with their alpha, corner rounding, the gap
between popups (margin), the gap to the screen edge (outer-margin) and the font family. The
screen behind is your wallpaper, the icon a real one from the icon theme.

Top: the whole screen with the stack in its corner. Below: one popup at its real pixel size
(scaled only if it is wider than the column, and then it says so). ▶ Play shows a popup arriving
and leaving after the timeout, in real time.
"""
from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

import layers as L  # noqa: E402
import preview_data as D  # noqa: E402

SAMPLES = (("Download finished", "ubuntu-24.04.iso was saved to Downloads", "folder-download"),
           ("Battery charged", "You can unplug the charger", "battery-full-charged"),
           ("New message", "Lunch at 12:30?", "mail-unread"),
           ("Screenshot saved", "Pictures/Screenshots", "image-x-generic"),
           ("Update available", "12 packages can be updated", "system-software-update"))


def _icon_path(name: str, size: int) -> str | None:
    try:
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        paint = theme.lookup_icon(name, None, size, 1, Gtk.TextDirection.NONE, 0)
        f = paint.get_file() if paint else None
        return f.get_path() if f else None
    except Exception:                                # noqa: BLE001
        return None


class Preview(L.DrawnPreview):
    TARGETS = {"dnd": "dnd", "mto": "timeout", "mmax": "stack", "manchor": "corner",
               "mwidth": "width", "mheight": "height", "mfont": "font", "micon": "icon",
               "mborder": "border", "mpad": "padding"}
    DETAIL_H = 200

    def __init__(self, frame):
        self.cfg = {}
        self.wall = None
        self.mon = dict(D.FALLBACK_MONITOR)
        self.icons = {}
        self.play_t0 = None
        super().__init__(frame)

    # -- the real pieces -------------------------------------------------------
    def read(self):                                   # worker thread (layers.DrawnPreview)
        mons = D.monitors()
        mon = next((m for m in mons if m.get("focused")), mons[0])
        return {"cfg": D.mako_defaults(), "mon": mon,
                "wall": L.load_image(D.wallpaper_small(D.wallpapers().get(mon["name"])),
                                     960, 540)}

    def apply(self, data):
        self.cfg, self.mon, self.wall = data["cfg"], data["mon"], data["wall"]
        notes = []
        if self.wall is None:
            notes.append("wallpaper not readable: a plain background stands in")
        if not self.cfg:
            notes.append("mako config not readable: mako's defaults are used")
        self.status.set_text("Drawn from your mako config and these settings. " +
                             ("; ".join(notes) + "." if notes else
                              "Use ▶ Play to see one arrive and leave after the timeout."))

    def controls(self):
        box = Gtk.Box(spacing=8)
        self.play = Gtk.Button(label="▶  Play")
        self.play.set_tooltip_text("Show a popup arriving and leaving after the timeout")
        self.play.connect("clicked", lambda _b: self._play())
        box.append(self.play)
        return box

    def _play(self):
        running = self.play_t0 is not None
        self.play_t0 = time.monotonic()              # a second press restarts it
        if not running:
            self.every(40, self._anim)

    def _anim(self):
        self.thumb.queue_draw()
        self.detail.queue_draw()
        if self.play_t0 is None:
            return False
        if time.monotonic() - self.play_t0 > self._timeout() + 0.6:
            self.play_t0 = None
            self.redraw()
            return False
        return True

    # -- values ----------------------------------------------------------------
    def _num(self, sid, key, default):
        v = self.v(sid)
        if v is None:
            try:
                return float(self.cfg.get(key, default))
            except (TypeError, ValueError):
                return float(default)
        return float(v)

    def _timeout(self):
        v = self.v("mto")
        return float(v) if v is not None else float(self.cfg.get("default-timeout", 5000)) / 1000

    def geom(self):
        g = {k: self._num(sid, key, d) for k, sid, key, d in (
            ("w", "mwidth", "width", 300), ("h", "mheight", "height", 100),
            ("font", "mfont", "font", 10), ("icon", "micon", "max-icon-size", 64),
            ("border", "mborder", "border-size", 2), ("pad", "mpad", "padding", 5))}
        if self.v("mfont") is None:
            try:
                g["font"] = float(self.cfg.get("font", "x 10").split()[-1])
            except ValueError:
                g["font"] = 10.0
        g["radius"] = float(self.cfg.get("border-radius", 0) or 0)
        g["margin"] = float((self.cfg.get("margin", "10") or "10").split(",")[0])
        g["outer"] = float((self.cfg.get("outer-margin", "0") or "0").split(",")[0])
        g["anchor"] = self.v("manchor") or self.cfg.get("anchor", "top-right")
        g["max"] = max(1, int(self._num("mmax", "max-visible", 5)))   # mako: -1 = no limit
        return g

    def caption_for(self, sid):
        g = self.geom()
        return {
            "dnd": "On: popups are held until you turn it off" if self.v("dnd")
                   else "Off: popups show as they arrive",
            "mto": f"Each popup stays {self._timeout():g} s (▶ Play shows it)",
            "mmax": f"At most {g['max']} on screen at once; more wait",
            "manchor": f"Stacked in the {g['anchor'].replace('-', ' ')} corner",
            "mwidth": f"{g['w']:.0f} px wide",
            "mheight": f"At most {g['h']:.0f} px tall (shorter if the text is)",
            "mfont": f"{self.cfg_family()} at {g['font']:g} pt",
            "micon": f"Icons up to {g['icon']:.0f} px",
            "mborder": f"{g['border']:.0f} px border",
            "mpad": f"{g['pad']:.0f} px inside the border",
        }.get(sid, "")

    def cfg_family(self):
        return D.font_family(self.cfg.get("font"), "Sans")

    # -- one popup -------------------------------------------------------------
    def _icon(self, name, size):
        key = (name, int(size))
        if key not in self.icons:
            self.icons[key] = L.load_image(_icon_path(name, int(size)), int(size), int(size))
        return self.icons[key]

    def popup_height(self, g):
        px = g["font"] * 96 / 72
        text_h = px * 1.35 * 3                     # summary + two lines of body
        content = max(g["icon"], text_h)          # mako: the taller of icon and text
        return min(g["h"], content + 2 * g["pad"] + 2 * g["border"])

    def draw_popup(self, cr, x, y, g, sample, k=1.0, focus=None, alpha=1.0):
        """One popup at x,y (top-left), scale k. Returns its (w, h) in drawn px."""
        w, h = g["w"] * k, self.popup_height(g) * k
        b, p, r = g["border"] * k, g["pad"] * k, g["radius"] * k
        bg = D.mako_colour(self.cfg.get("background-color"), (0.2, 0.2, 0.2, 1))
        fg = D.mako_colour(self.cfg.get("text-color"), (1, 1, 1, 1))
        bc = D.mako_colour(self.cfg.get("border-color"), (0.3, 0.3, 0.3, 1))
        hl = self.hl()
        cr.save()
        cr.push_group()
        L.rounded(cr, x, y, w, h, r)
        cr.set_source_rgba(*bg)
        cr.fill()
        if b > 0:
            cr.set_line_width(b)
            L.rounded(cr, x + b / 2, y + b / 2, w - b, h - b, max(0, r - b / 2))
            cr.set_source_rgba(*(hl if focus == "border" else bc[:3]),
                               1.0 if focus == "border" else bc[3])
            cr.stroke()
        if focus == "padding":
            import cairo
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(x + b, y + b, w - 2 * b, h - 2 * b)
            cr.rectangle(x + b + p, y + b + p, w - 2 * (b + p), h - 2 * (b + p))
            cr.set_source_rgba(*hl, 0.45)
            cr.fill()
            cr.set_fill_rule(cairo.FILL_RULE_WINDING)
        ix, iy = x + b + p, y + b + p
        inner_h = h - 2 * (b + p)
        isz = min(g["icon"] * k, inner_h)
        pb = self._icon(sample[2], max(16, g["icon"]))
        if pb is not None and isz > 2:
            cr.save()
            cr.translate(ix, iy)
            sc = isz / max(pb.get_width(), pb.get_height())
            cr.scale(sc, sc)
            Gdk.cairo_set_source_pixbuf(cr, pb, 0, 0)
            cr.paint()
            cr.restore()
        if focus == "icon":
            L.outline(cr, ix - 2, iy - 2, isz + 4, isz + 4, hl, 2)
        tx = ix + (isz + p if isz > 2 else 0)
        tw = max(10, x + w - b - p - tx)
        fpx = g["font"] * 96 / 72 * k
        cr.rectangle(tx, iy, tw, inner_h)
        cr.save()
        cr.clip()
        _w1, h1 = L.text(cr, sample[0], tx, iy, fpx, fg[:3], self.cfg_family(), bold=True,
                         width=tw)
        _w2, h2 = L.text(cr, sample[1], tx, iy + h1, fpx, fg[:3], self.cfg_family(), width=tw)
        cr.restore()
        if focus == "font":
            L.outline(cr, tx - 2, iy - 2, tw + 4, min(inner_h, h1 + h2) + 4, hl, 2)
        cr.pop_group_to_source()
        cr.paint_with_alpha(alpha)
        cr.restore()
        return w, h

    # -- the screen ------------------------------------------------------------
    def _stack_pos(self, g, sw, sh, pw, ph, n, k):
        """Top-left of popup i (0 = first) for mako's anchor, outer-margin and margin."""
        a = g["anchor"]
        out, gap = g["outer"] * k, g["margin"] * k
        xs = {"left": out + gap, "right": sw - out - gap - pw, "center": (sw - pw) / 2}
        col = a.split("-")[1] if "-" in a else "center"
        x = xs.get(col, xs["right"])
        top = a.startswith("top")
        pos = []
        for i in range(n):
            y = (out + gap + i * (ph + gap)) if top else (sh - out - gap - ph - i * (ph + gap))
            pos.append((x, y))
        return pos

    def draw_thumb(self, cr, w, h):
        mw, mh = self.mon["width"] / (self.mon.get("scale") or 1), \
            self.mon["height"] / (self.mon.get("scale") or 1)
        k = min(w / mw, h / mh)
        sw, sh = mw * k, mh * k
        if not L.paint_cover(cr, self.wall, 0, 0, sw, sh):
            L.fallback_ground(cr, 0, 0, sw, sh)
        g = self.geom()
        focus = self.focus
        n = g["max"]
        pw, ph = g["w"] * k, self.popup_height(g) * k
        fits = max(1, int((sh - 2 * g["outer"] * k) // (ph + g["margin"] * k)))
        shown = min(n, fits)
        playing = self.play_t0 is not None
        alpha = 1.0
        if playing:
            t = time.monotonic() - self.play_t0
            tout = self._timeout()
            alpha = min(1.0, t / 0.25) if t < tout else max(0.0, 1 - (t - tout) / 0.5)
            shown = 1
        held = bool(self.v("dnd"))
        rects = []
        for i, (x, y) in enumerate(self._stack_pos(g, sw, sh, pw, ph, shown, k)):
            self.draw_popup(cr, x, y, g, SAMPLES[i % len(SAMPLES)], k, None,
                            alpha * (0.25 if held else 1.0))
            rects.append((x, y, pw, ph))
        if not playing and n > shown:
            L.label_chip(cr, f"+{n - shown} more fit at full size", 6, sh - 22, (1, 1, 1))
        hl = self.hl()
        if held:
            L.label_chip(cr, "Do Not Disturb: popups are held", 8, 8,
                         hl if focus == "dnd" else (1, 1, 1))
        if focus in ("corner", "stack", "width", "height") and rects:
            xs = [r[0] for r in rects]
            ys = [r[1] for r in rects]
            box = (min(xs) - 3, min(ys) - 3, pw + 6, max(ys) - min(ys) + ph + 6)
            if focus == "corner":
                L.dim_except(cr, sw, sh, [box])
            L.outline(cr, *box, hl, 2)
        if playing:
            t = time.monotonic() - self.play_t0
            L.label_chip(cr, f"{max(0.0, self._timeout() - t):.1f} s", 8, 8, hl)

    def draw_detail(self, cr, w, h):
        g = self.geom()
        pw, ph = g["w"], self.popup_height(g)
        pad = 24
        k = min(1.0, (w - 2 * pad) / pw, (h - 2 * pad) / ph)
        # the wallpaper behind it at the same scale, so the transparency reads
        if not L.paint_cover(cr, self.wall, 0, 0, w, h):
            L.fallback_ground(cr, 0, 0, w, h)
        x, y = (w - pw * k) / 2, (h - ph * k) / 2
        alpha = 1.0
        if self.play_t0 is not None:
            t = time.monotonic() - self.play_t0
            tout = self._timeout()
            alpha = min(1.0, t / 0.25) if t < tout else max(0.0, 1 - (t - tout) / 0.5)
        focus = self.focus
        self.draw_popup(cr, x, y, g, SAMPLES[0], k, focus, alpha)
        hl = self.hl()
        if focus == "width":
            L.arrow_dim(cr, x, y + ph * k + 10, x + pw * k, y + ph * k + 10, hl, f"{pw:.0f} px")
        elif focus == "height":
            mx = g["h"] * k
            L.outline(cr, x, y, pw * k, mx, hl, 1.5, dash=[4, 3], r=g["radius"] * k)
            L.arrow_dim(cr, x + pw * k + 10, y, x + pw * k + 10, y + mx, hl, f"max {g['h']:.0f}")
        elif focus == "timeout" and self.play_t0 is None:
            L.label_chip(cr, f"stays {self._timeout():g} s · press ▶ Play", 8, h - 24, hl)
        if k < 1.0:
            L.label_chip(cr, f"shown at {k * 100:.0f} %", 8, 8, (1, 1, 1))
        else:
            L.label_chip(cr, "real size", 8, 8, (1, 1, 1))
