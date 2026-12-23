"""Settings > Night light: what the filter will do, drawn beside the rows.

Top: a still of your screen, split in two. The left half is as it is (true colours: grim captures
the screen BEFORE hyprsunset's colour matrix, checked 2026-12-12); the right half is the same
still multiplied, channel by channel, by what hyprsunset would apply for the rows' displayed
values (nightlight_model.screen_factors: its own kelvin formula times the dimming). So the halves
compare fairly even while night light is on (then both are warmed by the real screen too); hold
**Compare** to see the screen without night light for as long as the button is held.

Below: the temperature scale with familiar light sources and your choice, the red / green / blue
that are kept, and the 24-hour schedule with "now".

The still is grabbed in the worker read() when the page opens, kept in memory only and dropped
when the page is left (as on the Input page). "On screen now" is re-read every 2 s while shown.
"""
from __future__ import annotations

import datetime as dt
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import layers as L  # noqa: E402
import nightlight_model as NL  # noqa: E402
import preview_data as D  # noqa: E402

SCALE_LO, SCALE_HI = NL.K_MIN, NL.NEUTRAL


class Preview(L.DrawnPreview):
    TARGETS = {"nl_on": "split", "nl_preset": "scale", "nl_warm_k": "scale", "nl_dim": "channels",
               "nl_sched": "timeline", "nl_on_at": "timeline", "nl_off_at": "timeline"}
    DETAIL_H = 272

    def __init__(self, frame):
        self.screen = None           # pixbuf: still of the focused monitor (or its wallpaper)
        self.from_wall = False
        self.live = {}               # nightlight.sh get: on, kelvin, gamma, available, watcher
        self._peeking = False
        self._live_busy = False
        self._edited_at = 0.0         # monotonic time of the last edit made in the rows
        self._synced = {}             # sid -> value this preview put into a row (not an edit)
        super().__init__(frame)

    # -- controls: hold to compare + what the screen shows now ---------------------------
    def controls(self):
        box = Gtk.Box(spacing=8)
        self.cmp = Gtk.Button(label="Hold to compare")
        self.cmp.set_tooltip_text("While held: the screen without night light. Let go: back.")
        # Capture phase + claim: GtkButton's own click gesture claims the press, which left this
        # one with no "released" (only a "cancel" at release; XTest probe 2026-12-12)
        g = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def pressed(gest, *_a):
            gest.set_state(Gtk.EventSequenceState.CLAIMED)
            self._peek(True)
        g.connect("pressed", pressed)
        g.connect("released", lambda *_a: self._peek(False))
        g.connect("cancel", lambda *_a: self._peek(False))
        g.connect("unpaired-release", lambda *_a: self._peek(False))
        self.cmp.add_controller(g)
        self.cmp.set_sensitive(False)
        box.append(self.cmp)
        self.now_lbl = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.now_lbl.add_css_class("hint")
        box.append(self.now_lbl)
        return box

    def _peek(self, on: bool):
        if on == self._peeking or (on and not self.live.get("on")):
            return
        self._peeking = on
        threading.Thread(target=lambda: subprocess.run(
            [NL.SCRIPT, "peek" if on else "unpeek"], capture_output=True, timeout=5),
            daemon=True).start()

    # -- the real pieces -------------------------------------------------------------------
    def read(self):                                   # worker thread (layers.DrawnPreview)
        mons = D.monitors()
        mon = next((m for m in mons if m.get("focused")), mons[0])
        shot = L.load_png_bytes(D.grim(output=mon["name"], scale=0.5))
        wall = None
        if shot is None:
            wall = L.load_image(D.wallpaper_small(D.wallpapers().get(mon["name"])), 1920, 1080)
        return {"screen": shot or wall, "from_wall": shot is None, "live": NL.live()}

    def apply(self, data):
        self.screen, self.from_wall = data["screen"], data["from_wall"]
        self._take_live(data["live"])
        self.every(2000, self._poll_live)

    def stop(self):
        if self._peeking:                            # never leave the screen un-warmed
            self._peek(False)
        super().stop()
        self.screen = None                           # the still is not kept after a visit

    def _poll_live(self):
        if not self._live_busy:
            self._live_busy = True
            gen = self._gen

            def work():
                t0 = time.monotonic()
                d = NL.live()
                GLib.idle_add(self._live_done, gen, d, t0)
            threading.Thread(target=work, daemon=True).start()
        return True

    def _live_done(self, gen, d, t0):
        self._live_busy = False
        if gen == self._gen and self.running:
            self._take_live(d)
            self._sync_rows(d, t0)
            self.redraw()
        return False

    # -- keep the rows true while the page is open -----------------------------------------
    # Rows are read once, when Settings opens. Night light also changes from the bar, the
    # Quick Settings tile / popover and the schedule, and a stale switch then seemed to do
    # nothing. Each live read puts the real values back into rows nobody is editing.
    SYNC = ("nl_on", "nl_warm_k", "nl_preset", "nl_dim", "nl_sched", "nl_on_at", "nl_off_at")

    def on_values(self, old, new):
        for sid in self.SYNC:
            if old.get(sid) != new.get(sid) and self._synced.get(sid, object()) != new.get(sid):
                self._edited_at = time.monotonic()       # a real edit, not one of ours

    def _sync_rows(self, d, t0):
        if not d or t0 < self._edited_at + 1.0:          # read started before/around an edit
            return
        rows = self.frame.page.rows
        k = d.get("warm_k", NL.DEFAULTS["warm_k"])
        want = {"nl_warm_k": float(k), "nl_preset": NL.preset_for(k),
                "nl_dim": float(d.get("dim", 100)), "nl_sched": bool(d.get("schedule")),
                "nl_on_at": d.get("on_at"), "nl_off_at": d.get("off_at")}
        if d.get("available"):
            want["nl_on"] = bool(d.get("on"))
        changed = False
        for sid, v in want.items():
            row = rows.get(sid)
            if row is None or not row._ok or row._timer or row.value() == v:
                continue
            if row.status.get_text() == "applying…":
                continue
            if row.control.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN:
                continue                                 # someone is typing in it
            if row.st.kind == "choice" and v not in [c[0] for c in row.st.choices]:
                continue                                 # e.g. a hand-set 21:15: leave it
            self._synced[sid] = v
            row.set_widget(v)
            changed = True
        if changed:
            self.frame.page.update_deps()

    def _take_live(self, d):
        self.live = d or {}
        on, k = self.live.get("on"), self.live.get("kelvin")
        if not self.live.get("available"):
            self.now_lbl.set_text("hyprsunset is not installed: nothing changes on screen")
        elif on:
            g = self.live.get("gamma")
            self.now_lbl.set_text(f"On screen now: {k} K" + (f" · dimmed to {g} %"
                                                            if g and g < 100 else ""))
        else:
            self.now_lbl.set_text("On screen now: off (true colours)")
        self.cmp.set_sensitive(bool(on))
        notes = ["Left half: a still of your screen in true colours (screenshots are taken "
                 "before night light's tint). Right half: the same with your settings, using "
                 "hyprsunset's own formula."]
        if self.from_wall:
            notes = ["The screen could not be captured, so your wallpaper stands in. Right "
                     "half: it with your settings, using hyprsunset's own formula."]
        if on:
            notes.append("Night light is on right now, so this whole window is warmed too: "
                         "compare the two halves, or hold Compare.")
        self.status.set_text(" ".join(notes))

    # -- values --------------------------------------------------------------------------
    def _k(self):
        try:
            return int(round(float(self.v("nl_warm_k", NL.DEFAULTS["warm_k"]))))
        except (TypeError, ValueError):
            return NL.DEFAULTS["warm_k"]

    def _dim(self):
        try:
            return int(round(float(self.v("nl_dim", 100))))
        except (TypeError, ValueError):
            return 100

    def _sched(self):
        return NL.clean({"schedule": self.v("nl_sched", False),
                         "on_at": self.v("nl_on_at", NL.DEFAULTS["on_at"]),
                         "off_at": self.v("nl_off_at", NL.DEFAULTS["off_at"])})

    def caption_for(self, sid):
        k = self._k()
        if sid in ("nl_preset", "nl_warm_k"):
            desc = next((d for _p, _l, pk, d in NL.PRESETS if pk == k), None)
            return f"{k} K · {NL.strength_text(k)}" + (f" · {desc}" if desc else "")
        if sid == "nl_dim":
            d = self._dim()
            return "No dimming" if d >= 100 else f"Every colour at {d} % on top of the warmth"
        if sid == "nl_on":
            return "Left: without night light · right: with your settings"
        if sid in ("nl_sched", "nl_on_at", "nl_off_at"):
            return NL.schedule_text(self._sched())
        return ""

    # -- drawing: the split screen ---------------------------------------------------------
    def draw_thumb(self, cr, w, h):
        import cairo
        if self.screen is not None:
            L.paint_cover(cr, self.screen, 0, 0, w, h)
        else:
            L.fallback_ground(cr, 0, 0, w, h)
        half = w / 2
        r, g, b = NL.screen_factors(self._k(), self._dim())
        cr.save()
        cr.rectangle(half, 0, w - half, h)
        cr.clip()
        cr.set_operator(cairo.OPERATOR_MULTIPLY)     # each channel times hyprsunset's factor
        cr.set_source_rgb(r, g, b)
        cr.paint()
        cr.restore()
        cr.set_source_rgba(1, 1, 1, 0.85)
        cr.rectangle(half - 1, 0, 2, h)
        cr.fill()
        hl = self.hl() if self.focus == "split" else (1, 1, 1)
        L.label_chip(cr, "Off · 6500 K", 8, 8, (1, 1, 1))
        lab = f"{self._k()} K" + (f" · {self._dim()} %" if self._dim() < 100 else "")
        L.label_chip(cr, lab, half + 8, 8, hl if self.focus else (1, 0.8, 0.55))
        if self.focus == "split":
            L.outline(cr, 0, 0, w, h, hl, 2.5, r=4)

    # -- drawing: scale, channels, timeline ------------------------------------------------
    def _x(self, k, x0, x1):
        return x0 + (min(max(k, SCALE_LO), SCALE_HI) - SCALE_LO) / (SCALE_HI - SCALE_LO) * (x1 - x0)

    def draw_detail(self, cr, w, h):
        fg, mute = (0.9, 0.9, 0.9), (0.6, 0.6, 0.6)
        hl = self.hl()
        k, dim = self._k(), self._dim()

        # 1. the temperature scale (warm left, neutral right)
        y0 = 4
        L.text(cr, "Colour temperature", 4, y0, 11, fg, bold=True)
        bx0, bx1, by, bh = 8, w - 8, y0 + 46, 16
        steps = 120
        for i in range(steps):
            kk = SCALE_LO + (SCALE_HI - SCALE_LO) * i / (steps - 1)
            rr, gg, b2 = NL.kelvin_rgb(kk)
            cr.set_source_rgb(rr * 0.95, gg * 0.95, b2 * 0.95)
            cr.rectangle(bx0 + (bx1 - bx0) * i / steps, by, (bx1 - bx0) / steps + 1, bh)
            cr.fill()
        for rk, name in NL.REFERENCES:                # familiar light sources
            x = self._x(rk, bx0, bx1)
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.rectangle(x - 0.5, by + bh, 1, 5)
            cr.fill()
            tw = len(name) * 5.2
            L.text(cr, name, min(max(x - tw / 2, 0), w - tw - 2), by + bh + 6, 9, mute)
        lk = self.live.get("kelvin") if self.live.get("on") else None
        if lk and abs(lk - k) >= 50:                  # what the screen shows now, if different
            x = self._x(lk, bx0, bx1)
            cr.set_source_rgba(1, 1, 1, 0.8)
            cr.set_dash([2, 2])
            cr.set_line_width(1.5)
            cr.move_to(x, by - 3)
            cr.line_to(x, by + bh + 3)
            cr.stroke()
            cr.set_dash([])
        x = self._x(k, bx0, bx1)                     # yours
        cr.set_source_rgb(*(hl if self.focus == "scale" else (1, 1, 1)))
        cr.move_to(x - 6, by - 9)
        cr.line_to(x + 6, by - 9)
        cr.line_to(x, by - 1)
        cr.close_path()
        cr.fill()
        chip = f"{k} K · {NL.preset_label(k)}"
        L.label_chip(cr, chip, min(max(x - 40, 0), w - 120), y0 + 18,
                     hl if self.focus == "scale" else (1, 0.8, 0.55))
        if self.focus == "scale":
            L.outline(cr, 0, y0 - 2, w, 86, hl, 2, r=4)

        # 2. what is kept of red / green / blue (and the dimming on top)
        y1 = 100
        L.text(cr, "What is kept of each colour", 4, y1, 11, fg, bold=True)
        fr, fg_, fb = NL.screen_factors(k, dim)
        rows = (("Red", fr, (0.93, 0.33, 0.33)), ("Green", fg_, (0.38, 0.80, 0.42)),
                ("Blue", fb, (0.38, 0.55, 0.98)))
        for i, (name, f, col) in enumerate(rows):
            yy = y1 + 20 + i * 17
            L.text(cr, name, 8, yy - 1, 10, mute)
            bx, bw = 56, w - 56 - 52
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.rectangle(bx, yy + 1, bw, 10)
            cr.fill()
            cr.set_source_rgb(*col)
            cr.rectangle(bx, yy + 1, bw * f, 10)
            cr.fill()
            L.text(cr, f"{round(f * 100)} %", w - 46, yy - 1, 10, fg)
        if self.focus == "channels":
            L.outline(cr, 0, y1 - 2, w, 76, hl, 2, r=4)

        # 3. the schedule: 24 hours, the on window shaded, now
        y2 = 184
        s = self._sched()
        L.text(cr, "Schedule", 4, y2, 11, fg, bold=True)
        tx0, tx1, ty, th = 8, w - 8, y2 + 22, 14
        cr.set_source_rgba(1, 1, 1, 0.08)
        cr.rectangle(tx0, ty, tx1 - tx0, th)
        cr.fill()
        span = (tx1 - tx0) / (24 * 60)
        if s["schedule"] and s["on_at"] != s["off_at"]:
            on, off = NL.minutes(s["on_at"]), NL.minutes(s["off_at"])
            parts = [(on, off)] if on < off else [(on, 24 * 60), (0, off)]
            cr.set_source_rgb(1, 0.72, 0.42)
            for a, b in parts:
                cr.rectangle(tx0 + a * span, ty, (b - a) * span, th)
                cr.fill()
        now = dt.datetime.now()
        nx = tx0 + (now.hour * 60 + now.minute) * span
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(nx - 1, ty - 3, 2, th + 6)
        cr.fill()
        for hh, name in ((0, "12 AM"), (6, "6 AM"), (12, "12 PM"), (18, "6 PM")):
            xx = tx0 + hh * 60 * span
            L.text(cr, name, min(xx, w - 40), ty + th + 3, 9, mute)
        L.text(cr, NL.schedule_text(s, now), 8, ty + th + 17, 10,
               fg if s["schedule"] else mute, width=w - 12)
        if self.focus == "timeline":
            L.outline(cr, 0, y2 - 2, w, h - y2 + 2, hl, 2, r=4)
