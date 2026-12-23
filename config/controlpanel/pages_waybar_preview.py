"""Settings > Waybar: a drawn preview of the bar (look, size, what shows).

Waybar cannot be run off-screen (it needs a layer-shell compositor), so the bar is DRAWN from the
page's values with the same numbers the look engine uses: it imports waybar/scripts/bar-look.py
for the presets, the members of each half, the geometry (margins, ring size, gaps) and the pill's
fixed outer spacers. The real bar follows ~0.7 s after a change (bar-look.py restarts it once).

Top: the whole bottom of your screen (your wallpaper behind it) at true proportions.
Below: the bar at a readable size, in two strips: left of the clock and right of it. The Pomodoro
is drawn as if one were running and the mic alert as if an app were recording, so they can be seen;
on the real bar they appear only then.
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import subprocess

import layers as L  # noqa: E402
import preview_data as D  # noqa: E402

BARLOOK = os.path.expanduser("~/.config/waybar/scripts/bar-look.py")


def _load_engine():
    spec = importlib.util.spec_from_file_location("bar_look", BARLOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


E = _load_engine()

GROUND = (0.07, 0.07, 0.07)
TEXT = (0.90, 0.90, 0.90)
DIM = (0.55, 0.55, 0.55)
TRACK = (0.29, 0.29, 0.29)
SYS = (0x8c / 255, 0xc8 / 255, 0xff / 255)
CLAUDE = (0xd9 / 255, 0x77 / 255, 0x57 / 255)
POMO = (0xf7 / 255, 0x76 / 255, 0x8e / 255)
CAVA = (0x7d / 255, 0xcf / 255, 0xff / 255)
NF = "JetBrainsMono Nerd Font"

G = {"ai": "\U000f06a9", "ram": "\U000f035b", "fan": "\U000f0210", "temp": "",
     "pomo": "\U000f051f", "music": "", "bright": "\U000f00df", "wifi": "\U000f0928",
     "bt": "\U000f00b1", "vol": "\U000f057e", "mic": "", "arch": "\uf303"}

ITEM_WORDS = {
    "workspaces": "The numbered workspace buttons, at the outer end of the left half",
    "ai": "Claude usage: a ring in Claude's colour",
    "ram": "RAM: a blue system ring", "fan": "Fan: a blue system ring (NBFC's target speed)",
    "temp": "CPU temperature: a blue system ring",
    "pomodoro": "Pomodoro: next to the clock; only while one is running (drawn here as if it were)",
    "media": "Media: the player and its visualiser; only while something plays",
    "brightness": "Brightness: sun icon and %", "wifi": "Wi-Fi: a signal-strength icon",
    "bluetooth": "Bluetooth: icon and the headset's battery %",
    "volume": "Volume: speaker icon by level and %",
    "alerts": "Mic / screen-share alerts: only while an app records or shares (drawn as if one did)",
    "quicksettings": "Quick Settings: the Arch logo at the right end; click for controls and notifications",
}


class Preview(L.DrawnPreview):
    TARGETS = {"wb_look": "bar", "wb_size": "size", "wb_height": "height", "wb_font": "font",
               "wb_icon": "rings", "wb_spacing": "spacing", "wb_pillw": "pillw",
               **{f"wb_show_{i}": i for i in E.ITEMS}}
    DETAIL_H = 230

    def __init__(self, frame):
        self.monw = 1920
        self.wall = None
        self.top = False
        super().__init__(frame)

    def read(self):                                   # worker thread
        mons = D.monitors()
        monw = int(min((m["width"] / (m.get("scale") or 1) for m in mons), default=1920))
        walls = D.wallpapers()
        wall = None
        if walls:
            wall = L.load_image(D.wallpaper_small(next(iter(walls.values()))), 960, 540)
        try:
            pos = subprocess.run([os.path.expanduser("~/.config/waybar/scripts/bar-position.sh"),
                                  "get"], capture_output=True, text=True, timeout=3).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pos = "bottom"
        return {"monw": monw, "wall": wall, "top": pos == "top"}

    def apply(self, data):
        self.monw, self.wall, self.top = data["monw"], data["wall"], data["top"]
        self.status.set_text("Drawn from these settings; the real bar follows a moment after "
                             "each change.")

    # -- the state the rows describe -----------------------------------------------------------
    def state(self) -> dict:
        st = E.load()                                 # fallback for anything not on the page
        st["look"] = self.v("wb_look") or st["look"]
        st["font_family"] = self.v("wb_tfamily") or st["font_family"]
        st["font_weight"] = self.v("wb_tweight") or st["font_weight"]
        # the bar's text as the preview draws it (Settings > Waybar > Text)
        self._tf = "Adwaita Sans, " + NF if st["font_family"] == "sans" else NF
        self._tb = st["font_weight"] in ("semibold", "bold")
        for sid, key in (("wb_height", "height"), ("wb_font", "font_px"), ("wb_icon", "icon_px"),
                         ("wb_spacing", "spacing"), ("wb_pillw", "pill_width"),
                         ("wb_wingap", "window_gap")):
            if self.v(sid) is not None:
                st[key] = int(round(self.v(sid)))
        for i in E.ITEMS:
            if self.v(f"wb_show_{i}") is not None:
                st["show"][i] = bool(self.v(f"wb_show_{i}"))
        return st

    def caption_for(self, sid):
        st = self.state()
        if sid == "wb_look":
            return {"pill": "One floating pill; the clock is the centre of the screen and of the pill",
                    "islands": "Each group floats as its own island; the wallpaper shows between",
                    "classic": "One strip along the whole screen edge; content at the far ends"
                    }[st["look"]]
        if sid == "wb_size":
            return f"{E.size_name(st).title()}: bar {st['height']} px, text {st['font_px']} px, " \
                   f"rings {st['icon_px']} px, spacing {st['spacing']} px"
        if sid == "wb_height":
            return f"The bar is {st['height']} px tall"
        if sid == "wb_font":
            return f"Numbers, clock and icons at {st['font_px']} px"
        if sid == "wb_icon":
            g = E.geom(st)
            capped = " (capped to fit the bar)" if g["I"] < st["icon_px"] else ""
            return f"Rings {g['I']} px{capped}"
        if sid == "wb_spacing":
            return f"{st['spacing']} px between sections, {max(4, st['spacing'] // 2)} px between items"
        if sid == "wb_pillw":
            if st["look"] != "pill":
                return "Only the Pill style has a width to set"
            return "Fits the content" if not st["pill_width"] else f"{st['pill_width']} px wide"
        if sid.startswith("wb_show_"):
            item = sid[8:]
            on = st["show"].get(item, True)
            return ITEM_WORDS.get(item, item) + ("" if on else " (hidden)")
        return ""

    # -- layout (screen px) ----------------------------------------------------------------------
    def halves(self, st, g):
        """Sections of each half as lists of items: (key, kind, glyph, text, colour, width)."""
        cw = g["F"] * 0.6
        ring = lambda n: g["I"] + g["rn"] + n * cw
        icon = lambda n: cw * 2.3 + n * cw
        s = st["show"]
        left, right = [], []
        if s["workspaces"]:
            left.append([("workspaces", "ws", "", "1 2 3", TEXT, 3 * (2 * g["wsp"] + cw))])
        # 2026-12-09 regroup (= bar-look.py members()): left ws · media · AI · Pomodoro,
        # right system rings · controls (one group) · alerts
        if s["media"]:
            left.append([("media", "media", G["music"], "firefox", TEXT, 9 * cw + 11 * cw)])
        if s["ai"]:
            left.append([("ai", "ring", G["ai"], "41%", CLAUDE, ring(3))])
        if s["pomodoro"]:
            left.append([("pomodoro", "ring", G["pomo"], "24:10", POMO, ring(5))])
        sysitems = [(k, "ring", G[k], t, SYS, ring(len(t)))
                    for k, t in (("ram", "32%"), ("fan", "44%"), ("temp", "61°C")) if s[k]]
        if sysitems:
            right.append(sysitems)
        ctl = [(k, "icon", G[gk], t, TEXT, icon(len(t)))
               for k, gk, t in (("brightness", "bright", "30%"), ("wifi", "wifi", "81%"),
                                ("bluetooth", "bt", "50%"), ("volume", "vol", "45%")) if s[k]]
        if ctl:
            right.append(ctl)
        if s["alerts"]:
            right.append([("alerts", "icon", G["mic"], "", TEXT, icon(0))])
        if s.get("quicksettings"):                # = bar-look qs_geom(): the Arch-logo capsule
            right.append([("quicksettings", "icon", G["arch"], "", TEXT, E.qs_geom(st, g)["w"])])
        return left, right

    def place(self, st, g, secs, side):
        """[(x from the half's outer-left edge, section, drawn width)] and the half's width.
        Pill: each half hugs its own content (bar-look pill_left_half / pill_right_half, both
        M only when a Pill width is set); the left half's sections start at
        the pill's outer end, the right half's at the clock (the real bar's group boxes). Others: sections packed against the clock (islands) or the screen edge
        (classic), SP apart."""
        content = [sum(it[5] for it in sec) + (len(sec) - 1) * g["ig"] for sec in secs]
        if st["look"] == "pill":
            half = (E.pill_left_half(st, g) if side == "left"
                    else E.clock_gap_r(g) + E.pill_right_half(st, g))
            end = max(6, g["r"] // 2)
            sws = [c + 8 for c in content]
            used = sum(sws) + max(0, len(secs) - 1) * g["SP"]
            # left from its outer end, right from the clock + clock_gap_r (2026-12-10)
            x = end if side == "left" else E.clock_gap_r(g)
            out = []
            for sec, sw in zip(secs, sws):
                out.append((x, sec, sw))
                x += sw + g["SP"]
            # a half is never narrower than what it holds: the left half hugs its content, and
            # the sample player drawn here is wider than the at-rest estimate (no player)
            # (left: x began at the outer padding `end`; right: add it at the outer end)
            used_w = x - g["SP"] + (0 if side == "left" else end)
            return out, max(half, used_w)
        out, x = [], 0
        for sec, c in zip(secs, content):
            out.append((x, sec, c + g["SP"]))
            x += c + g["SP"]
        return out, x

    def width(self, secs, g):
        if not secs:
            return 0
        return sum(sum(it[5] for it in sec) + (len(sec) - 1) * g["ig"] for sec in secs) \
            + len(secs) * g["SP"]

    # -- drawing ---------------------------------------------------------------------------------
    def draw_thumb(self, cr, w, h):
        st, g = self.state(), None
        g = E.geom(st)
        if self.wall is not None:
            L.paint_cover(cr, self.wall, 0, 0, w, h)
        else:
            cr.set_source_rgb(0.16, 0.22, 0.26)
            cr.rectangle(0, 0, w, h)
            cr.fill()
        k = w / self.monw
        y = 0 if self.top else h - g["H"] * k
        self._bar(cr, st, g, 0, y, k, full=True)
        if self.focus in ("bar", "size", "height", "pillw"):
            cr.save()
            cr.set_source_rgb(*self.hl())
            cr.set_line_width(2)
            L.rounded(cr, 1, y - 2, w - 2, g["H"] * k + 4, 4)
            cr.stroke()
            cr.restore()

    def draw_detail(self, cr, w, h):
        st = self.state()
        g = E.geom(st)
        left, right = self.halves(st, g)
        cwid = E.clock_width(g)
        half = max(self.place(st, g, left, "left")[1], self.place(st, g, right, "right")[1]) + 8
        k = min(1.0, (w - 8) / (half + cwid + g["r"]))
        L.text(cr, "Left of the clock", 4, 2, size=11, rgb=DIM)
        self._strip(cr, st, g, left, right, 4, 22, k, w, side="left")
        y2 = 22 + g["H"] * k + 26
        L.text(cr, "Right of the clock", 4, y2 - 20, size=11, rgb=DIM)
        self._strip(cr, st, g, left, right, 4, y2, k, w, side="right")
        if self.focus in ("height", "size"):
            x = w - 18
            L.arrow_dim(cr, x, 22, x, 22 + g["H"] * k, self.hl(), f"{st['height']} px")

    def _bar(self, cr, st, g, x0, y0, k, full):
        """The whole bar at scale k (thumbnail): grounds only, items as small marks."""
        W = self.monw
        left, right = self.halves(st, g)
        cwid = E.clock_width(g)
        H, m, r = g["H"], g["m"], g["r"]
        cx = W / 2
        cr.save()
        look = st["look"]
        if look == "classic":
            cr.set_source_rgba(*GROUND, 0.9)
            cr.rectangle(x0, y0, W * k, H * k)
            cr.fill()
        # sections: positions as on the real bar
        lp, lw = self.place(st, g, left, "left")
        rp, rw = self.place(st, g, right, "right")
        if look == "pill":                        # the pill spans exactly the two placed halves
            px0, px1 = cx - cwid / 2 - lw, cx + cwid / 2 + rw
            cr.set_source_rgba(*GROUND, 0.88)
            L.rounded(cr, x0 + px0 * k, y0 + m * k, (px1 - px0) * k, (H - 2 * m) * k, r * k)
            cr.fill()
        if look == "pill" or look == "islands":
            lx, rx = cx - cwid / 2 - lw, cx + cwid / 2
        else:
            lx, rx = 8, W - 8 - rw
        for placed, sx in ((lp, lx), (rp, rx)):
            for off, sec, sw in placed:
                x = sx + off
                if look == "islands":
                    cr.set_source_rgba(*GROUND, 0.88)
                    L.rounded(cr, x0 + (x + 2) * k, y0 + m * k, (sw - 4) * k, (H - 2 * m) * k, r * k)
                    cr.fill()
                elif look == "classic":
                    cr.set_source_rgba(1, 1, 1, 0.08)
                    L.rounded(cr, x0 + (x + 2) * k, y0 + g["sv"] * k, (sw - 4) * k,
                              (H - 2 * g["sv"]) * k, 4 * k)
                    cr.fill()
                ix = x + (4 if look == "pill" else g["SP"] / 2)
                for it in sec:
                    cr.set_source_rgb(*it[4])
                    cr.rectangle(x0 + ix * k, y0 + (H / 2 - 2) * k, max(1, it[5] * k * 0.8), 4 * k)
                    cr.fill()
                    ix += it[5] + g["ig"]
        if look == "islands":
            cr.set_source_rgba(*GROUND, 0.88)
            L.rounded(cr, x0 + (cx - cwid / 2) * k, y0 + m * k, cwid * k, (H - 2 * m) * k, r * k)
            cr.fill()
        cr.set_source_rgb(*TEXT)
        cr.rectangle(x0 + (cx - cwid / 2 + g["cp"]) * k, y0 + (H / 2 - 2) * k,
                     (cwid - 2 * g["cp"]) * k, 4 * k)
        cr.fill()
        cr.restore()

    def _strip(self, cr, st, g, left, right, x0, y0, k, w, side):
        """One half of the bar at a readable size, with the whole clock at the end it touches,
        over a wallpaper-coloured band so the pill / islands / strip ground shows."""
        H, m, r, look = g["H"], g["m"], g["r"], st["look"]
        cwk = E.clock_width(g) * k
        secs = left if side == "left" else right
        placed, hw = self.place(st, g, secs, side)
        swk = hw * k
        if side == "left":
            clock_x = w - 4 - cwk
            start = clock_x - swk
        else:
            clock_x = 4
            start = clock_x + cwk
        top, hh = (m, H - 2 * m) if look != "classic" else (0, H)
        cr.save()
        cr.rectangle(0, y0 - 6, w, H * k + 12)
        cr.clip()
        cr.set_source_rgb(0.16, 0.24, 0.27)                    # the wallpaper behind the bar
        cr.rectangle(0, y0 - 6, w, H * k + 12)
        cr.fill()
        cr.set_source_rgba(*GROUND, 0.92)
        if look == "classic":
            cr.rectangle(0, y0, w, H * k)
            cr.fill()
        elif look == "pill":
            pad = 0                                           # the half already holds the end
            if side == "left":                                 # rounded outer end only
                L.rounded(cr, start - pad, y0 + top * k, w + 40, hh * k, r * k)
            else:
                L.rounded(cr, -40, y0 + top * k, start + swk + pad + 40, hh * k, r * k)
            cr.fill()
        else:                                                  # islands: the clock's own island
            L.rounded(cr, clock_x, y0 + top * k, cwk, hh * k, r * k)
            cr.fill()
        L.text(cr, "Wed 9 · 1:36 PM", clock_x + g["cp"] * k,
               y0 + (H / 2 - g["F"] * 0.66) * k, size=max(5, g["F"] * k), rgb=TEXT, family=self._tf, bold=self._tb)
        for off, sec, sw in placed:
            x = start + off * k
            if look == "islands":
                cr.set_source_rgba(*GROUND, 0.92)
                L.rounded(cr, x + 2 * k, y0 + top * k, (sw - 4) * k, hh * k, r * k)
                cr.fill()
            elif look == "classic":
                cr.set_source_rgba(1, 1, 1, 0.07)
                L.rounded(cr, x + 2 * k, y0 + g["sv"] * k, (sw - 4) * k, (H - 2 * g["sv"]) * k,
                          6 * k)
                cr.fill()
            ix = x + (4 if look == "pill" else g["SP"] / 2) * k
            for it in sec:
                self._item(cr, it, ix, y0, k, g)
                if self.focus == it[0] or (self.focus == "rings" and it[1] == "ring") \
                        or (self.focus == "font" and it[1] in ("icon", "ws")):
                    cr.save()
                    cr.set_source_rgb(*self.hl())
                    cr.set_line_width(1.5)
                    L.rounded(cr, ix - 3, y0 + 2, it[5] * k + 6, H * k - 4, 4)
                    cr.stroke()
                    cr.restore()
                ix += (it[5] + g["ig"]) * k
            if self.focus == "spacing":
                cr.save()
                cr.set_source_rgba(*self.hl(), 0.35)
                cr.rectangle(x, y0 + top * k, g["SP"] / 2 * k, hh * k)
                cr.rectangle(x + (sw - g["SP"] / 2) * k, y0 + top * k, g["SP"] / 2 * k, hh * k)
                cr.fill()
                cr.restore()
        cr.restore()

    def _item(self, cr, it, x, y0, k, g):
        key, kind, glyph, txt, col, wpx = it
        H, F = g["H"], g["F"]
        cy = y0 + H / 2 * k
        fs = max(5, F * k)
        if kind == "ring":
            rad = g["I"] / 2 * k
            cr.save()
            cr.set_line_width(max(1.2, 2.2 * k))
            cr.set_source_rgb(*TRACK)
            cr.arc(x + rad, cy, rad - 1, 0, 2 * math.pi)
            cr.stroke()
            cr.set_source_rgb(*col)
            cr.arc(x + rad, cy, rad - 1, -math.pi / 2, -math.pi / 2 + 2 * math.pi * 0.4)
            cr.stroke()
            cr.restore()
            L.text(cr, glyph, x + rad - fs * 0.38, cy - fs * 0.62, size=fs * 0.8,
                   rgb=TEXT if key != "ai" else CLAUDE, family=NF)
            L.text(cr, txt, x + (g["I"] + g["rn"]) * k, cy - fs * 0.66, size=fs, rgb=col,
                   family=self._tf, bold=self._tb)
        elif kind == "ws":
            L.text(cr, txt, x, cy - fs * 0.66, size=fs, rgb=TEXT, family=self._tf, bold=self._tb)
        elif kind == "media":
            L.text(cr, f"{glyph} {txt}", x, cy - fs * 0.66, size=fs, rgb=TEXT, family=self._tf, bold=self._tb)
            cr.save()
            cr.set_source_rgb(*CAVA)
            bx = x + 9 * F * 0.6 * k
            for i, hgt in enumerate((0.3, 0.6, 0.45, 0.8, 0.5, 0.35, 0.7, 0.4)):
                bh = hgt * F * k
                cr.rectangle(bx + i * 1.3 * F * 0.6 * k, cy + F * 0.45 * k - bh,
                             F * 0.6 * k, bh)
            cr.fill()
            cr.restore()
        else:
            L.text(cr, f"{glyph} {txt}".rstrip(), x, cy - fs * 0.7, size=fs * 1.1, rgb=col,
                   family=self._tf, bold=self._tb)
