"""Settings > Display: a live drawing of the screens and Waybar.

Screens: the monitors Hyprland reports (`hyprctl monitors -j`), each with the wallpaper awww shows
on it, arranged the way the chosen layout profile would put them -- the same fixed offsets
hypr/scripts/monitors/monitor-profile writes (external right/left at x=±1920, above/below at
y=±1080, edges aligned at 0). With only the laptop screen connected, the second screen is drawn
dashed where it would go when plugged in.

Waybar: a real picture of your bar, grabbed with grim from its layer surface while it is shown
(cached in ~/.cache/controlpanel/waybar-bar.png for when auto-hide has it hidden; a drawn bar until
one exists), placed at the top or bottom per the Position row. With auto-hide on the bar is drawn
faded and the reveal edge is marked; the detail below shows that screen corner at real size.
"""
from __future__ import annotations

import layers as L  # noqa: E402
import preview_data as D  # noqa: E402

PROFILE_WORDS = {
    "extend-right": "The second screen sits to the right of the laptop screen",
    "extend-left": "The second screen sits to the left of the laptop screen",
    "extend-top": "The second screen sits above the laptop screen",
    "extend-bottom": "The second screen sits below the laptop screen",
    "external": "Only the second screen; the laptop screen is switched off",
    "laptop": "Only the laptop screen; a second screen stays off",
    "mirror": "The second screen shows the same picture as the laptop screen",
}
EXT_STANDIN = {"name": "second screen", "description": "when plugged in", "width": 1920,
               "height": 1080, "scale": 1.0, "refreshRate": 60.0, "standin": True}
BAR_H = 36                    # waybar/config.jsonc "height"


def hover_extras(page):
    """The refresh-rate part (hand-built) points the preview at the screens' Hz labels."""
    return {page.extra_w: ("__refresh", "blue")} if page.extra_w is not None else {}


def arrange(mons: list[dict], profile: str):
    """[(monitor, x, y, w, h, state)] in layout px for `profile`; state is 'on', 'off'
    (switched off by the profile), 'standin' (not connected) or 'mirror'."""
    def size(m):
        s = m.get("scale") or 1.0
        return m["width"] / s, m["height"] / s
    internal = next((m for m in mons if str(m.get("name", "")).startswith("eDP")), mons[0])
    others = [m for m in mons if m is not internal]
    ext = others[0] if others else dict(EXT_STANDIN)
    ext_state = "on" if others else "standin"
    iw, ih = size(internal)
    ew, eh = size(ext)
    if profile == "extend-left":
        return [(ext, 0, 0, ew, eh, ext_state), (internal, 1920, 0, iw, ih, "on")]
    if profile == "extend-top":
        return [(ext, 0, 0, ew, eh, ext_state), (internal, 0, 1080, iw, ih, "on")]
    if profile == "extend-bottom":
        return [(internal, 0, 0, iw, ih, "on"), (ext, 0, 1080, ew, eh, ext_state)]
    if profile == "external":
        return [(internal, 0, 0, iw, ih, "off"), (ext, 1920 + 160, 0, ew, eh, ext_state)]
    if profile == "laptop":                      # a second screen, connected or not, stays off
        return [(internal, 0, 0, iw, ih, "on"), (ext, 1920 + 160, 0, ew, eh, "off")]
    if profile == "mirror":
        return [(internal, 0, 0, iw, ih, "on"),
                (ext, 1920 + 160, 0, ew, eh, "mirror" if others else "standin")]
    return [(internal, 0, 0, iw, ih, "on"), (ext, 1920, 0, ew, eh, ext_state)]   # extend-right


BAR_IDS = ("barpos", "autohide", "autohide_reveal", "autohide_hide", "autohide_edge")


def _bar_values():
    """Worker thread: the Waybar position / auto-hide values, read the way their rows read them."""
    import backends as B
    import schema as S
    out = {}
    for sid in BAR_IDS:
        try:
            st = S.find(sid)
            raw = st.backend.get()
            out[sid] = (B.to_bool(raw) if st.kind == "switch" else
                        float(raw) / st.scale if st.kind == "spin" else raw)
        except Exception:                            # noqa: BLE001  (drawn with defaults)
            pass
    return out


class Preview(L.DrawnPreview):
    TARGETS = {"profile": "layout", "barpos": "bar", "autohide": "autohide",
               "autohide_reveal": "autohide", "autohide_hide": "autohide",
               "autohide_edge": "edge", "__refresh": "hz"}
    DETAIL_H = 170

    def __init__(self, frame):
        self.mons = [dict(D.FALLBACK_MONITOR)]
        self.walls = {}
        self.bar_vals = {}       # Waybar position / auto-hide: rows on the Waybar page since 2026-12-13
        self.bar = None
        self.bar_note = ""
        super().__init__(frame)

    def read(self):                                   # worker thread (layers.DrawnPreview)
        path, note = D.waybar_snapshot()
        return {"mons": D.monitors(),
                "walls": {n: L.load_image(D.wallpaper_small(p), 960, 540)
                          for n, p in D.wallpapers().items()},
                "bar": L.load_image(path, 3840, 80) if path else None, "bar_note": note,
                "bar_vals": _bar_values()}

    def apply(self, data):
        self.mons, self.walls = data["mons"], data["walls"]
        self.bar, self.bar_note = data["bar"], data["bar_note"]
        self.bar_vals = data.get("bar_vals") or {}
        notes = [f"Waybar: {self.bar_note}"]
        if self.mons and self.mons[0].get("placeholder"):
            notes.append("Hyprland not reachable: a placeholder screen stands in")
        if not self.walls:
            notes.append("wallpaper not readable: a plain background stands in")
        self.status.set_text(". ".join(notes) + ".")

    # -- values ----------------------------------------------------------------
    def v(self, sid, default=None):
        """This page's rows first; the Waybar rows (moved to the Waybar page) from their files."""
        if sid in self.values:
            return self.values[sid]
        return self.bar_vals.get(sid, default)

    def bar_top(self):
        return (self.v("barpos") or "bottom") == "top"

    def caption_for(self, sid):
        prof = self.v("profile") or "extend-right"
        if sid == "profile":
            one = len(self.mons) < 2 and prof != "laptop"
            return (PROFILE_WORDS.get(prof, prof)
                    + (" (none is connected now: the dashed one shows where it goes)"
                       if one else ""))
        if sid == "barpos":
            return f"Waybar at the {'top' if self.bar_top() else 'bottom'} of every screen"
        if sid in ("autohide", "autohide_reveal", "autohide_hide"):
            if not self.v("autohide"):
                return "Off: the bar always shows"
            return (f"Hidden until the pointer rests {self.v('autohide_reveal', 150):.0f} ms at "
                    f"the edge; hides {self.v('autohide_hide', 600):.0f} ms after it leaves")
        if sid == "autohide_edge":
            return f"The {self.v('autohide_edge', 4):.0f} px strip at the edge that reveals it"
        if sid == "__refresh":
            return "How often each screen redraws"
        return ""

    def _choices(self, sid):
        row = self.frame.page.rows.get(sid)
        return row.st.choices if row is not None else []

    # -- drawing ---------------------------------------------------------------
    def _bar(self, cr, x, y, w, h, alpha=1.0):
        if self.bar is not None:
            L.paint_cover(cr, self.bar, x, y, w, h, alpha)
            return
        cr.save()                                    # a drawn stand-in: dark capsules
        cr.set_source_rgba(0.06, 0.06, 0.06, 0.75 * alpha)
        cr.rectangle(x, y, w, h)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.25 * alpha)
        for fx, fw in ((0.01, 0.18), (0.42, 0.16), (0.74, 0.25)):
            L.rounded(cr, x + w * fx, y + h * 0.18, w * fw, h * 0.64, h * 0.32)
            cr.stroke()
        cr.restore()

    def _screen(self, cr, m, x, y, w, h, state, k, focus):
        hl = self.hl()
        if state in ("standin", "off"):
            cr.save()
            cr.set_source_rgba(0.5, 0.5, 0.5, 0.10)
            cr.rectangle(x, y, w, h)
            cr.fill()
            cr.restore()
            L.outline(cr, x, y, w, h, (0.6, 0.6, 0.6), 1.2, dash=[5, 4])
            word = "not connected" if state == "standin" else (
                "not used" if m.get("standin") else "switched off")
            L.text(cr, f"{m['name']}\n{word}", x + 6, y + 6, 10, (0.8, 0.8, 0.8))
            return
        wall = self.walls.get(m["name"]) or (next(iter(self.walls.values()), None)
                                            if state == "mirror" else None)
        if not L.paint_cover(cr, wall, x, y, w, h):
            L.fallback_ground(cr, x, y, w, h)
        bh = BAR_H * k
        by = y if self.bar_top() else y + h - bh
        auto = bool(self.v("autohide"))
        self._bar(cr, x, by, w, bh, 0.35 if auto else 1.0)
        if auto:
            L.outline(cr, x, by, w, bh, (1, 1, 1), 1, dash=[3, 3])
            edge = max(1.5, self.v("autohide_edge", 4) * k)
            ey = y if self.bar_top() else y + h - edge
            cr.save()
            cr.set_source_rgba(*(hl if focus in ("edge", "autohide") else (1, 1, 1)), 0.95)
            cr.rectangle(x, ey, w, edge)
            cr.fill()
            cr.restore()
        if focus in ("bar", "autohide"):
            L.outline(cr, x, by, w, bh, hl, 2)
        hz = m.get("refreshRate") or 60
        res = f"{m['width']}×{m['height']} · {hz:.0f} Hz"
        lab = f"{m['name']}  {res}" + ("  (mirror)" if state == "mirror" else "")
        ly = y + h - bh - 22 if not self.bar_top() else y + bh + 4
        L.label_chip(cr, lab, x + 4, ly if h > 60 else y + 2, hl if focus == "hz" else (1, 1, 1),
                     size=9)

    def draw_thumb(self, cr, w, h):
        prof = self.v("profile") or "extend-right"
        placed = arrange(self.mons, prof)
        x0 = min(p[1] for p in placed)
        y0 = min(p[2] for p in placed)
        x1 = max(p[1] + p[3] for p in placed)
        y1 = max(p[2] + p[4] for p in placed)
        pad = 6
        k = min((w - 2 * pad) / (x1 - x0), (h - 2 * pad) / (y1 - y0))
        ox = (w - (x1 - x0) * k) / 2 - x0 * k
        oy = (h - (y1 - y0) * k) / 2 - y0 * k
        focus = self.focus
        for m, x, y, mw, mh, state in placed:
            self._screen(cr, m, ox + x * k, oy + y * k, mw * k, mh * k, state, k, focus)
        if focus == "layout":
            for m, x, y, mw, mh, state in placed:
                if state != "off":
                    L.outline(cr, ox + x * k, oy + y * k, mw * k, mh * k, self.hl(), 2,
                              dash=[5, 4] if state == "standin" else None)

    def draw_detail(self, cr, w, h):
        if self.focus in ("layout", "hz"):
            self._detail_screens(cr, w, h)
        else:
            self._detail_bar(cr, w, h)

    def _detail_screens(self, cr, w, h):
        """The screens as Hyprland reports them, and where the profile puts each."""
        cr.set_source_rgba(0.5, 0.5, 0.5, 0.08)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        hl = self.hl()
        prof = self.v("profile") or "extend-right"
        y = 10
        for m, x, yy, mw, mh, state in arrange(self.mons, prof):
            hz = m.get("refreshRate") or 60
            name = m["name"] if not m.get("standin") else "Second screen"
            desc = m.get("description") or ""
            where = {"on": f"at {x:.0f},{yy:.0f}", "off": "off", "standin": f"would be at "
                     f"{x:.0f},{yy:.0f}", "mirror": "mirrors the laptop screen"}[state]
            if m.get("standin") and state == "off":
                where = "off"
            _tw, th = L.text(cr, name, 10, y, 12, hl if self.focus == "layout" else (1, 1, 1),
                             bold=True)
            y += th + 2
            line = (f"{desc}\n" if desc and not m.get("standin") else "") + \
                (f"{m['width']}×{m['height']} · " if not m.get("standin") else "") + \
                (f"{hz:.0f} Hz · " if not m.get("standin") else "not connected · ") + where
            _tw, th = L.text(cr, line, 10, y, 11, hl if self.focus == "hz" else (0.8, 0.8, 0.8),
                             width=w - 20)
            y += th + 12

    def _detail_bar(self, cr, w, h):
        """The focused screen's bar corner at real size: bar, reveal edge, auto-hide timing."""
        m = next((m for m in self.mons if m.get("focused")), self.mons[0])
        wall = self.walls.get(m["name"])
        mh = m["height"] / (m.get("scale") or 1)
        top = self.bar_top()
        src_y = 0 if top else mh - h          # the matching strip of the wallpaper
        if wall is not None:
            sk = wall.get_height() / mh
            L.paint_cover(cr, wall, 0, 0, w, h,
                          src=(0, src_y * sk, w * sk, h * sk))
        else:
            L.fallback_ground(cr, 0, 0, w, h)
        by = 0 if top else h - BAR_H
        auto = bool(self.v("autohide"))
        hl = self.hl()
        focus = self.focus
        if self.bar is not None:                       # the bar's left end at 1:1
            bw = self.bar.get_width()
            bk = self.bar.get_height() / BAR_H
            L.paint_cover(cr, self.bar, 0, by, w, BAR_H, 0.35 if auto else 1.0,
                          src=(0, 0, min(bw, w * bk), self.bar.get_height()))
        else:
            self._bar(cr, 0, by, w * 5, BAR_H, 0.35 if auto else 1.0)
        if auto:
            edge = self.v("autohide_edge", 4)
            ey = 0 if top else h - edge
            cr.save()
            cr.set_source_rgba(*(hl if focus in ("edge", "autohide") else (1, 1, 1)), 0.95)
            cr.rectangle(0, ey, w, edge)
            cr.fill()
            cr.restore()
            ty = BAR_H + 8 if top else h - BAR_H - 60
            L.label_chip(cr, f"reveal edge {edge:.0f} px", 8, ty, hl if focus == "edge" else
                         (1, 1, 1))
            L.label_chip(cr, f"shows after {self.v('autohide_reveal', 150):.0f} ms · hides "
                         f"{self.v('autohide_hide', 600):.0f} ms after you leave", 8, ty + 22,
                         hl if focus == "autohide" else (1, 1, 1))
        else:
            ty = BAR_H + 8 if top else h - BAR_H - 30
            L.label_chip(cr, "always shown", 8, ty, (1, 1, 1))
        if focus == "bar":
            L.outline(cr, 0, by, w, BAR_H, hl, 2)
        L.label_chip(cr, f"{m['name']}, {'top' if top else 'bottom'} left corner at real size",
                     8, 8 if not top else h - 26, (1, 1, 1), size=9)
