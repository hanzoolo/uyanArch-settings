"""Settings > Dashboard: layered headings, region colours and the live screenshot preview.

The page's section titles are paths ("Overview › System health › CLAUDE view", see schema.py).
`Layers` turns them into three heading levels -- the dashboard page, the region of that page,
the part -- and gives each row a region class: a coloured bar and tint in the colour the
dashboard itself uses for that region (green personal performance, blue system health, orange
Claude, the APPS tab's green, violet for the Note graph, the dashboard's neutral text colour for the whole window).

`DashboardFrame` puts the page on the left and a fixed preview column on the right. The preview
is a real screenshot of the dashboard, rendered off screen by dash_preview.py (a child process on
a private Xvfb, with a private copy of the data: see that file). Pointing at or focusing a row
outlines the part of the dashboard it changes; changing a value re-renders. The child runs only
while this page is shown and stops 30 s after you leave it.

Colours and the heading/column building blocks are shared with the other pages: layers.py.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
import cairo  # noqa: E402

import layers as L  # noqa: E402
import dash_preview as DP  # noqa: E402  (plain data at import: AREAS, SIZE)
import dashboard_config as DC  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEP = " › "
COL_W = L.COL_W
ZOOM_H = 280                   # most the zoomed part may take
STOP_AFTER_S = 30              # leave the page: the preview process ends this long after
POLL_MS = 500                  # dashboard.json watch while shown (rows, Reset, Show all)

# region -> (heading, what it is on the dashboard)
REGIONS = {
    "whole": ("Whole dashboard", "every page: start-up, motion, text and spacing"),
    "personal": ("Personal performance", "Overview, left side"),
    "system": ("System health", "Overview, right side: the hardware dial, then the "
                                "SYSTEM | CLAUDE | APPS views under it"),
    "claude": ("CLAUDE view", ""),
    "apps": ("APPS view", ""),
    "tasks": ("Tasks & Pomodoro", ""),
    "graph": ("Note graph", ""),
}
PAGE_NAMES = {"Whole dashboard": "Whole dashboard", "Overview": "Overview page",
              "Tasks & Pomodoro": "Tasks & Pomodoro page", "Note graph": "Note graph page"}
PAGE_KEYS = {"overview": "Overview", "tasks": "Tasks & Pomodoro", "graph": "Note graph"}
VIEW_NAMES = {"system": "SYSTEM", "claude": "CLAUDE", "apps": "APPS"}


def region_of(parts: list[str]) -> str:
    top = parts[0]
    if top == "Whole dashboard":
        return "whole"
    if top == "Note graph":
        return "graph"
    if top == "Tasks & Pomodoro":
        return "tasks"
    last = parts[-1]
    if last.startswith("CLAUDE view"):
        return "claude"
    if last.startswith("APPS view"):
        return "apps"
    return "personal" if len(parts) > 1 and parts[1] == "Personal performance" else "system"


# ---------------------------------------------------------------------- colours + headings
# (shared with the other pages: layers.py)
def region_hex() -> dict:
    return L.hue_hex()


def _hex_rgb(h: str):
    return L.hex_rgb(h)


def load_css() -> None:
    L.load_css()


def make_layers(sections):
    """Page(layers=) for the Dashboard page: its own region names and page headings."""
    return L.Layers(sections, region_of, l1_label=PAGE_NAMES,
                    l2_hint={name: hint for name, hint in REGIONS.values() if hint})


# ---------------------------------------------------------------------- child process
class PreviewProcess:
    """dash_preview.py as a child: JSON lines in and out. Its stdout is read raw from the fd
    (a buffered readline can hold a second line back where the fd watch never sees it)."""

    def __init__(self, on_message, on_exit):
        self.on_message, self.on_exit = on_message, on_exit
        self.proc = None
        self.ready = False
        self._buf = b""
        self._watch = 0
        self.started_cfg = None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, cfg: dict):
        log_dir = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                               "controlpanel")
        os.makedirs(log_dir, exist_ok=True)
        log = open(os.path.join(log_dir, "dash-preview.log"), "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "-u", os.path.join(HERE, "dash_preview.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
            start_new_session=True)      # no preexec_fn (unsafe with Settings' threads): the
                                         # child sets its own PR_SET_PDEATHSIG first thing
        log.close()
        self.ready = False
        self._buf = b""
        self.started_cfg = {k: cfg.get(k) for k in DC.RESTART_KEYS}
        os.set_blocking(self.proc.stdout.fileno(), False)
        self._watch = GLib.io_add_watch(self.proc.stdout.fileno(), GLib.PRIORITY_DEFAULT,
                                        GLib.IOCondition.IN | GLib.IOCondition.HUP, self._read)

    def _read(self, fd, cond):
        try:
            chunk = os.read(fd, 1 << 16)
        except BlockingIOError:
            return True
        except OSError:
            chunk = b""
        if chunk:
            self._buf += chunk
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("ready"):
                    self.ready = True
                self.on_message(msg)
            return True
        self._watch = 0
        self.proc = None
        self.ready = False
        self.on_exit()
        return False

    def send(self, req: dict) -> bool:
        if not self.alive():
            return False
        try:
            self.proc.stdin.write((json.dumps(req) + "\n").encode())
            self.proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def stop(self):
        """Close its stdin (it quits, its Xvfb and sandbox go with it); kill by PID if it hangs."""
        p, self.proc = self.proc, None
        self.ready = False
        if self._watch:
            GLib.source_remove(self._watch)
            self._watch = 0
        if p is None:
            return
        try:
            p.stdin.close()
        except OSError:
            pass

        def reap(n=[0]):
            if p.poll() is not None:
                return False
            n[0] += 1
            if n[0] >= 30:                    # 3 s
                try:
                    p.kill()                  # its own PID: never a name match
                except OSError:
                    pass
                return False
            return True
        GLib.timeout_add(100, reap)


# ---------------------------------------------------------------------- preview widget
def _label_for(sid: str, page) -> str:
    row = page.rows.get(sid)
    return row.st.label if row is not None else sid


class Preview(Gtk.Box):
    def __init__(self, frame):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.frame = frame
        self.surface = None          # cairo surface of the last screenshot
        self.result = None           # the child's reply for it
        self.focus_sid = None
        self.set_size_request(COL_W, -1)

        tabs = Gtk.Box(spacing=0)
        tabs.add_css_class("linked")
        tabs.add_css_class("dash-tabs")
        self.page_btns = {}
        group = None
        for key, name in PAGE_KEYS.items():
            b = Gtk.ToggleButton(label=name)
            if group is not None:
                b.set_group(group)
            group = group or b
            b.connect("toggled", lambda btn, k=key: btn.get_active() and frame.want(page=k))
            tabs.append(b)
            self.page_btns[key] = b
        views = Gtk.Box(spacing=0)
        views.add_css_class("linked")
        views.add_css_class("dash-tabs")
        self.view_btns = {}
        group = None
        for key, name in VIEW_NAMES.items():
            b = Gtk.ToggleButton(label=name)
            if group is not None:
                b.set_group(group)
            group = group or b
            b.connect("toggled", lambda btn, k=key: btn.get_active() and frame.want(view=k))
            views.append(b)
            self.view_btns[key] = b
        self.views_box = views
        tabs.set_halign(Gtk.Align.START)
        views.set_halign(Gtk.Align.START)
        self.append(tabs)
        self.append(views)

        w, h = DP.SIZE
        self.thumb = Gtk.DrawingArea(content_width=COL_W, content_height=round(COL_W * h / w))
        self.thumb.set_draw_func(self._draw_thumb)
        self.thumb.set_halign(Gtk.Align.START)
        click = Gtk.GestureClick()
        click.connect("released", self._clicked)
        self.thumb.add_controller(click)
        self.thumb.set_cursor(Gdk.Cursor.new_from_name("pointer"))
        self.thumb.set_tooltip_text("Click a part to jump to its settings")
        self.append(self.thumb)

        # wrapping labels ask for their whole text as natural width: cap it, or the column
        # grows past the picture
        self.caption = Gtk.Label(xalign=0, wrap=True, max_width_chars=30)
        self.caption.add_css_class("dash-caption")
        self.append(self.caption)
        self.zoom = Gtk.DrawingArea(content_width=COL_W, content_height=ZOOM_H)
        self.zoom.set_draw_func(self._draw_zoom)
        self.zoom.set_halign(Gtk.Align.START)          # the same width as the picture above
        self.append(self.zoom)
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=30)
        self.status.add_css_class("hint")
        self.append(self.status)
        self._caption_cls = None

    # -- state from the frame ------------------------------------------------
    def sync_buttons(self, page: str, view: str | None):
        self.frame.syncing = True
        try:
            if page in self.page_btns:
                self.page_btns[page].set_active(True)
            self.views_box.set_visible(page == "overview")
            if view in self.view_btns:
                self.view_btns[view].set_active(True)
        finally:
            self.frame.syncing = False

    def show_result(self, res: dict):
        try:
            self.surface = cairo.ImageSurface.create_from_png(res["png"])
        except (cairo.Error, OSError, MemoryError) as e:
            self.say(f"Could not read the screenshot: {e}")
            return
        self.result = res
        self.update_focus()

    def say(self, text: str):
        self.status.set_text(text)

    def _rect(self, sid):
        if not self.result or sid is None:
            return None
        return self.result.get("bounds", {}).get(sid)

    def update_focus(self):
        sid = self.focus_sid
        page = self.frame.page
        region = None
        if sid:
            for sec, settings in page.sections:
                if any(st.id == sid for st in settings):
                    region = region_of(sec.split(SEP))
                    break
        rect = self._rect(sid)
        whole = rect is not None and self.result and rect == [0, 0, *self.result["size"]]
        if self._caption_cls:
            self.caption.remove_css_class(self._caption_cls)
        self._caption_cls = f"region-{region}" if region else None
        if self._caption_cls:
            self.caption.add_css_class(self._caption_cls)
        if sid is None:
            self.caption.set_text("Point at a setting to see the part of the dashboard it changes")
        else:
            p, v, _a = DP.AREAS.get(sid, DP.WHOLE)
            where = PAGE_KEYS.get(p, p) + (f" · {VIEW_NAMES[v]} view" if v else "")
            label = _label_for(sid, page)
            if rect is None:
                self.caption.set_text(f"{label}\nHidden on {where}: switch its section on to see "
                                      "where it goes")
            elif whole:
                self.caption.set_text(f"{label}\nThe whole dashboard ({where} shown)")
            else:
                self.caption.set_text(f"{label}\n{where}")
        self.zoom.set_visible(bool(rect) and not whole)
        self.thumb.queue_draw()
        self.zoom.queue_draw()

    # -- drawing -------------------------------------------------------------
    def _colour(self):
        sid = self.focus_sid
        for sec, settings in self.frame.page.sections:
            if any(st.id == sid for st in settings):
                return _hex_rgb(region_hex()[region_of(sec.split(SEP))])
        return _hex_rgb(region_hex()["whole"])

    def _draw_thumb(self, _area, cr, w, h):
        if self.surface is None:
            cr.set_source_rgba(0.5, 0.5, 0.5, 0.10)
            cr.rectangle(0, 0, w, h)
            cr.fill()
            return
        sw, sh = self.surface.get_width(), self.surface.get_height()
        k = min(w / sw, h / sh)
        cr.save()
        cr.scale(k, k)
        cr.set_source_surface(self.surface, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint()
        rect = self._rect(self.focus_sid)
        if rect:
            x, y, rw, rh = rect
            whole = [x, y, rw, rh] == [0, 0, sw, sh]
            if not whole:                     # dim everything but the part
                cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
                cr.rectangle(0, 0, sw, sh)
                cr.rectangle(x, y, rw, rh)
                cr.set_source_rgba(0, 0, 0, 0.55)
                cr.fill()
            r, g, b = self._colour()
            cr.set_source_rgb(r, g, b)
            cr.set_line_width(3 / k)
            inset = 1.5 / k
            cr.rectangle(x + inset, y + inset, rw - 2 * inset, rh - 2 * inset)
            cr.stroke()
        cr.restore()

    def _draw_zoom(self, _area, cr, w, h):
        rect = self._rect(self.focus_sid)
        if self.surface is None or not rect:
            return
        x, y, rw, rh = rect
        pad = 12
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1 = min(self.surface.get_width(), x + rw + pad)
        y1 = min(self.surface.get_height(), y + rh + pad)
        k = min(w / (x1 - x0), h / (y1 - y0), 1.0)
        ox = (w - (x1 - x0) * k) / 2
        cr.save()
        cr.translate(ox, 0)
        cr.rectangle(0, 0, (x1 - x0) * k, (y1 - y0) * k)
        cr.clip()
        cr.scale(k, k)
        cr.set_source_surface(self.surface, -x0, -y0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint()
        r, g, b = self._colour()
        cr.set_source_rgb(r, g, b)
        cr.set_line_width(2 / k)
        cr.rectangle(x - x0 + 1 / k, y - y0 + 1 / k, rw - 2 / k, rh - 2 / k)
        cr.stroke()
        cr.restore()

    def _clicked(self, _g, _n, px, py):
        """Jump to the settings of the part under the pointer (the smallest one there)."""
        if not self.result or self.surface is None:
            return
        sw, sh = self.surface.get_width(), self.surface.get_height()
        aw, ah = self.thumb.get_width(), self.thumb.get_height()
        k = min(aw / sw, ah / sh)
        X, Y = px / k, py / k
        best = None
        for sid in self.frame.page.rows:       # schema order: the part's first row wins a tie
            r = self._rect(sid)
            if not r or r == [0, 0, sw, sh]:
                continue
            x, y, rw, rh = r
            if x <= X <= x + rw and y <= Y <= y + rh and (best is None or rw * rh < best[1]):
                best = (sid, rw * rh)
        if best:
            self.frame.point(best[0])
            self.frame.page.reveal(best[0])


# ---------------------------------------------------------------------- the frame
class DashboardFrame(Gtk.Box):
    """The Dashboard page (left, scrolls) + the preview column (right, stays put)."""

    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.inner_page = self.page = page          # app.py's search unwraps inner_page
        self.syncing = False
        self.cur_page, self.cur_view = "overview", "system"
        self.cache = {}                              # (page, view) -> result, for this config
        self.inflight = None                         # (seq, page, view)
        self.wanted = False
        self.seq = 0
        self.gen = 0                                 # bumped when dashboard.json changes
        self._cfg_stamp = DC.stamp()
        self.cfg = DC.load()
        self._poll = 0
        self._stop_timer = 0
        self.proc = PreviewProcess(self._message, self._exited)

        page.set_hexpand(True)
        self.append(page)

        self.preview = Preview(self)
        col, self.hide_btn, self.revealer = L.build_column(self, self.preview, self._hide_toggled)
        self.col = col
        self.append(col)

        for sid, row in page.rows.items():
            L.wrap_titles(row)                       # long titles would widen the window
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", lambda *_a, s=sid: self.point(s))
            row.add_controller(motion)
            focus = Gtk.EventControllerFocus()
            focus.connect("enter", lambda *_a, s=sid: self.point(s))
            row.add_controller(focus)

        self.preview.sync_buttons(self.cur_page, self.cur_view)
        self.preview.update_focus()
        self.connect("map", self._mapped)
        self.connect("unmap", self._unmapped)
        self.connect("destroy", lambda *_a: self.proc.stop())

    # -- lifecycle -----------------------------------------------------------
    def _hide_toggled(self, b):
        hidden = b.get_active()
        self.revealer.set_reveal_child(not hidden)
        b.set_label("Show" if hidden else "Hide")
        if hidden:
            self.proc.stop()
            self.cache.clear()
            self.inflight = None
        elif self.get_mapped():
            self._ensure()

    def _mapped(self, *_a):
        if self._stop_timer:
            GLib.source_remove(self._stop_timer)
            self._stop_timer = 0
        if not self._poll:
            self._poll = GLib.timeout_add(POLL_MS, self._check_cfg)
        self._check_cfg()
        if not self.hide_btn.get_active():
            self._ensure()

    def _unmapped(self, *_a):
        if self._poll:
            GLib.source_remove(self._poll)
            self._poll = 0
        if not self._stop_timer:
            self._stop_timer = GLib.timeout_add_seconds(STOP_AFTER_S, self._stop_now)

    def _stop_now(self):
        self._stop_timer = 0
        self.proc.stop()
        self.inflight = None
        return False

    def _ensure(self):
        """Make sure the child runs with the right start-up config, then ask for the view."""
        need_restart = (self.proc.alive() and self.proc.started_cfg !=
                        {k: self.cfg.get(k) for k in DC.RESTART_KEYS})
        if need_restart:
            self.proc.stop()
            self.cache.clear()
            self.inflight = None
        if not self.proc.alive():
            try:
                self.proc.start(self.cfg)
            except OSError as e:
                self.preview.say(f"The preview could not start: {e}")
                return
            self.preview.say("Starting the preview: the real dashboard, drawn off screen from a "
                             "private copy of your data…" if not need_restart else
                             "Restarting the preview with the new text size / spacing…")
        self._request()

    def _exited(self):
        self.inflight = None
        if self.get_mapped() and not self.hide_btn.get_active():
            self.preview.say("The preview stopped unexpectedly (details in "
                             "~/.cache/controlpanel/dash-preview.log). Leave and reopen the "
                             "page to try again.")

    # -- config watch --------------------------------------------------------
    def _check_cfg(self):
        stamp = DC.stamp()
        if stamp != self._cfg_stamp:
            self._cfg_stamp = stamp
            self.cfg = DC.load()
            self.gen += 1
            self.cache.clear()
            if self.get_mapped() and not self.hide_btn.get_active():
                self._ensure()
        return True

    # -- what to show --------------------------------------------------------
    def point(self, sid: str):
        if self.preview.focus_sid == sid:
            return
        self.preview.focus_sid = sid
        page, view, _a = DP.AREAS.get(sid, DP.WHOLE)
        if view is None:
            view = self.cur_view
        self.want(page=page, view=view, from_row=True)
        self.preview.update_focus()

    def want(self, page=None, view=None, from_row=False):
        if self.syncing:
            return
        if not from_row and (page or view):
            # a tab click: forget a pointed row that belongs elsewhere
            sid = self.preview.focus_sid
            if sid is not None:
                p, v, _a = DP.AREAS.get(sid, DP.WHOLE)
                if (page and p != page) or (view and v and v != view):
                    self.preview.focus_sid = None
        self.cur_page = page or self.cur_page
        self.cur_view = view or self.cur_view
        self.preview.sync_buttons(self.cur_page, self.cur_view)
        hit = self.cache.get(self._key())
        if hit is not None:
            self.preview.show_result(hit)
        elif self.get_mapped() and not self.hide_btn.get_active():
            self._ensure()
        self.preview.update_focus()

    def _key(self):
        return (self.cur_page, self.cur_view if self.cur_page == "overview" else None)

    def _request(self):
        if self.inflight is not None and self.inflight[1:] == (*self._key(), self.gen):
            return                                   # already on its way
        if not self.proc.alive() or not self.proc.ready or self.inflight is not None:
            self.wanted = True
            return
        if self.cache.get(self._key()) is not None:
            self.wanted = False
            return
        self.wanted = False
        self.seq += 1
        page, view = self._key()
        self.inflight = (self.seq, page, view, self.gen)
        if self.preview.surface is not None:
            self.preview.say("Rendering…")
        self.proc.send({"seq": self.seq, "config": self.cfg, "page": page,
                        "view": view or "system"})

    def _message(self, msg: dict):
        if msg.get("ready"):
            self._request()
            return
        if self.inflight is None or msg.get("seq") != self.inflight[0]:
            return
        _seq, page, view, gen = self.inflight
        self.inflight = None
        if not msg.get("ok"):
            self.preview.say(f"Preview failed: {msg.get('error', 'unknown error')}")
        else:
            # the view the dashboard really shows (a hidden view falls back to a shown one)
            got_view = msg.get("view") if page == "overview" else None
            if gen == self.gen:                      # not drawn from a config already replaced
                self.cache[(page, view)] = msg
            if (page, view) == self._key():
                self.preview.show_result(msg)
                if got_view and got_view != view:
                    self.cur_view = got_view
                    if gen == self.gen:
                        self.cache[(page, got_view)] = msg
                    self.preview.sync_buttons(self.cur_page, self.cur_view)
                    self.preview.update_focus()
                self.preview.say(
                    f"Rendered {time.strftime('%-I:%M %p')} from a private copy of your data. "
                    "Graphs start empty here and fill as samples come in. Click a part to jump "
                    "to its settings.")
        if self.wanted or self._key() != (page, view) or gen != self.gen:
            self._request()
