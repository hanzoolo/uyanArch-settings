"""Pages that are not just a list of settings: Appearance (theme cards), the live
Monitor shown on Performance, and Fan."""

import os
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

import sysmon  # noqa: E402
import themes as TH  # noqa: E402

HOME = os.path.expanduser("~")
DEFAULT_SWATCH = {"bg": "#0f0f0f", "fg": "#ffffff", "red": "#ef4444", "amber": "#f5a623",
                  "green": "#22c55e", "cyan": "#7dcfff", "blue": "#7db0ff", "purple": "#a855f7"}


def _title(text):
    lab = Gtk.Label(label=text, xalign=0)
    lab.add_css_class("page-title")
    return lab


def _section(text):
    lab = Gtk.Label(label=text.upper(), xalign=0)
    lab.add_css_class("section-title")
    return lab


def _scroller(box):
    sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
    sw.set_child(box)
    return sw


def _page_box():
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=18,
                   margin_bottom=18, margin_start=24, margin_end=24)


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


# --------------------------------------------------------------------- Appearance
class AppearancePage(Gtk.ScrolledWindow):
    """Themes and wallpaper sets live in the Looks window; this page just shows the
    active look and opens it (SUPER+SHIFT+W)."""

    def __init__(self, on_theme_changed=None):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = _page_box()
        box.append(_title("Theme & wallpaper"))
        box.append(_section("Active look"))
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("setting")
        self.name = Gtk.Label(xalign=0)
        self.name.add_css_class("theme-name")
        self.desc = Gtk.Label(xalign=0, wrap=True)
        self.desc.add_css_class("hint")
        card.append(self.name)
        card.append(self.desc)
        row = Gtk.Box(spacing=10)
        btn = Gtk.Button(label="Open Looks…  (SUPER+SHIFT+W)")
        btn.add_css_class("primary")
        btn.connect("clicked", lambda _b: subprocess.Popen(
            [os.path.join(HOME, ".config", "controlpanel", "looks")], start_new_session=True))
        row.append(btn)
        card.append(row)
        box.append(card)
        note = Gtk.Label(xalign=0, wrap=True, label=(
            "A look is colours + a wallpaper set + window style (rounding, gaps, borders, blur, "
            "opacity) + icons + animation feel. Pick, tweak and apply them in Looks, where each look "
            "also gets its own wallpaper folders; SUPER+ALT+W steps to the next wallpaper."))
        note.add_css_class("hint")
        box.append(note)
        self.set_child(box)
        self.connect("map", lambda *_: self._refresh())

    def _refresh(self):
        meta = TH.theme_meta(TH.current())
        self.name.set_text(meta["name"])
        self.desc.set_text(meta.get("description", ""))


# ---------------------------------------------------------------------- Monitor
class Meter(Gtk.Box):
    def __init__(self, name):
        super().__init__(spacing=10)
        n = Gtk.Label(label=name, xalign=0, width_chars=9)
        n.add_css_class("metric-name")
        self.bar = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
        self.val = Gtk.Label(label="—", xalign=1, width_chars=22)
        self.val.add_css_class("metric-value")
        for w in (n, self.bar, self.val):
            self.append(w)

    def show(self, fraction, text, warn=0.7, hot=0.9):
        if fraction is None:
            self.bar.set_fraction(0)
            self.val.set_text("—")
            return
        f = max(0.0, min(1.0, fraction))
        self.bar.set_fraction(f)
        self.val.set_text(text)
        for c in ("warn", "hot"):
            self.bar.remove_css_class(c)
        if f >= hot:
            self.bar.add_css_class("hot")
        elif f >= warn:
            self.bar.add_css_class("warn")


class Monitor(Gtk.Box):
    """Live readout. Ticks only while mapped (visible), so it costs nothing otherwise —
    the GPU query in particular can wake the NVIDIA card from idle."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("setting")
        self.cpu, self.freq, self.temp = Meter("CPU"), Meter("Clock"), Meter("CPU temp")
        self.ram, self.swap, self.disk = Meter("Memory"), Meter("Swap"), Meter("Disk /")
        self.gpu, self.vram = Meter("GPU"), Meter("VRAM")
        for m in (self.cpu, self.freq, self.temp, self.ram, self.swap, self.disk, self.gpu, self.vram):
            self.append(m)
        self._load = sysmon.CpuLoad()
        self._gpu, self._busy, self._n, self._timer = None, False, 0, 0
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    def _start(self):
        if not self._timer:
            self._tick()
            self._timer = GLib.timeout_add(2000, self._tick)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self):
        c = self._load.sample()
        self.cpu.show(None if c is None else c / 100, f"{c:.0f}%" if c is not None else "", 0.7, 0.9)
        f = sysmon.cpu_freq_ghz()
        self.freq.show(None if f is None else f / 4.5, f"{f:.2f} GHz" if f else "", 2, 2)
        t = sysmon.cpu_temp_c()
        self.temp.show(None if t is None else t / 100, f"{t:.0f} °C" if t else "", 0.75, 0.9)
        m = sysmon.memory()
        if m:
            self.ram.show(m["used"] / m["total"], f"{m['used']:.1f} / {m['total']:.1f} GiB", 0.75, 0.9)
            self.swap.show(m["swap_used"] / m["swap_total"] if m["swap_total"] else 0,
                           f"{m['swap_used']:.1f} / {m['swap_total']:.1f} GiB", 0.25, 0.6)
        d = sysmon.disk_root()
        self.disk.show(d["used"] / d["total"], f"{d['used']:.0f} / {d['total']:.0f} GiB · {d['total'] - d['used']:.0f} free", 0.8, 0.92)
        self._n += 1
        if not self._busy and self._n % 2 == 1:      # nvidia-smi every ~4 s, off the UI thread
            self._busy = True
            threading.Thread(target=self._gpu_worker, daemon=True).start()
        self._draw_gpu()
        return True

    def _gpu_worker(self):
        self._gpu = sysmon.gpu()
        self._busy = False

    def _draw_gpu(self):
        g = self._gpu
        if not g:
            self.gpu.show(None, "")
            self.vram.show(None, "")
            return
        self.gpu.show((g["util"] or 0) / 100,
                      f"{g['util']:.0f}%  {g['temp']:.0f} °C  {g['power']:.0f} W", 0.7, 0.9)
        if g["vram_total"]:
            self.vram.show(g["vram_used"] / g["vram_total"],
                           f"{g['vram_used']:.1f} / {g['vram_total']:.1f} GiB", 0.75, 0.9)


# -------------------------------------------------------------------------- Fan
FAN_SCRIPTS = os.path.join(HOME, ".config", "hypr", "scripts")
FAN_MODES = [("Auto", "Firmware / NBFC decides (quiet)", "fan-quiet.sh", "Auto"),
             ("20%", "A fixed light airflow", "fan-balanced.sh", "20%"),
             ("100%", "Full speed — loud", "fan-gaming.sh", "100%")]


class FanPage(Gtk.ScrolledWindow):
    """Settings › Power › Fan: the panel below on a page of its own (2026-12-13)."""

    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = _page_box()
        box.append(_title("Fan"))
        box.append(FanPanel())
        self.set_child(box)


class FanPanel(Gtk.Box):
    """The body of Settings › Power › Fan. Polls NBFC only while mapped (on screen)."""

    def __init__(self, _page=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box = self

        banner = Gtk.Label(xalign=0, wrap=True, label=(
            "⚠ Fan control on this laptop is unverified. NBFC has no profile for the "
            "Predator PT315-51; it is using the PH315-53 profile, which reads the CPU fan as "
            "0 RPM while asking for ~40%. The readings below and the modes may not match the "
            "real fans. Listen to the laptop, not the numbers."))
        banner.add_css_class("banner")
        box.append(banner)

        box.append(_section("Mode"))
        self.mode_btns = {}
        row = Gtk.Box(spacing=10, homogeneous=True)
        for label, hint, script, key in FAN_MODES:
            b = Gtk.Button()
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            t = Gtk.Label(label=label)
            t.add_css_class("theme-name")
            h = Gtk.Label(label=hint, wrap=True)
            h.add_css_class("hint")
            col.append(t)
            col.append(h)
            b.set_child(col)
            b.connect("clicked", lambda _b, s=script: self._set_mode(s))
            self.mode_btns[key] = b
            row.append(b)
        box.append(row)
        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("status")
        box.append(self.status)

        box.append(_section("What NBFC reports"))
        self.fans = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.fans.add_css_class("setting")
        box.append(self.fans)
        self._timer = 0
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())
        self._mark_mode()

    def _start(self):
        self._poll()
        if not self._timer:
            self._timer = GLib.timeout_add(4000, self._poll)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _poll(self):
        threading.Thread(target=lambda: GLib.idle_add(self._show, sysmon.nbfc_fans()),
                         daemon=True).start()
        return True

    def _show(self, fans):
        child = self.fans.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.fans.remove(child)
            child = nxt
        if not fans:
            self.fans.append(Gtk.Label(label="nbfc_service is not answering", xalign=0))
        for f in fans:
            m = Meter(f["name"].split(" (")[0])
            m.val.set_width_chars(34)
            cur, tgt = f.get("current", 0), f.get("target", 0)
            m.show(cur / 100, f"{cur:.0f}% now · {tgt:.0f}% asked · {f.get('temp', 0):.0f} °C", 2, 2)
            self.fans.append(m)
        self._mark_mode()
        return False

    def _mark_mode(self):
        cur = sysmon.fan_mode()
        for key, b in self.mode_btns.items():
            (b.add_css_class if key == cur else b.remove_css_class)("mode-on")

    def _set_mode(self, script):
        self.status.set_text("waiting for authentication…")
        threading.Thread(target=self._mode_worker, args=(script,), daemon=True).start()

    def _mode_worker(self, script):
        # same route as SUPER+SHIFT+1/2/3: pkexec runs the script as root
        r = subprocess.run(["pkexec", os.path.join(FAN_SCRIPTS, script)],
                           capture_output=True, text=True, timeout=120)
        msg = "✓ mode set" if r.returncode == 0 else (
            "authentication cancelled" if r.returncode in (126, 127) else f"✗ {r.stderr.strip()}")
        GLib.idle_add(lambda: (self.status.set_text(msg), self._mark_mode(), False)[-1])


# ------------------------------------------------------------------- Dashboard
PREF_ROWS = {"dash_autostart": "autostart", "dash_page": "default_page", "dash_anim": "animations",
             "dash_interval": "monitor_interval", "dash_text": "text_size",
             "dash_density": "density", "dash_focus_days": "focus_days",
             "dash_focus_weeks": "focus_weeks", "dash_cal_weeks": "calendar_weeks",
             "dash_history": "history_minutes", "dash_temp_warn": "temp_warn",
             "dash_temp_crit": "temp_critical", "dash_use_warn": "use_warn",
             "dash_use_crit": "use_critical", "dash_claude_budget": "claude_daily_budget",
             "dash_top_size": "top_size", "dash_split_sides": "split_sides",
             "dash_split_tasks": "split_tasks", "dash_split_focus": "split_focus",
             "dash_focus_extra": "focus_extra", "dash_routine_autotick": "routine_autotick"}


def restore_dashboard_defaults(page, rows):
    """Put the given Dashboard rows (``{row id: file key}``) back to their defaults: the widgets,
    then ONE atomic write of dashboard.json (the open dashboard polls that file and must never
    see a half-finished reset). Only the named keys are written, so every other preference in
    the file is left exactly as it was. Same backend and backup as a row's own write, so
    "Revert this page" still works."""
    import dashboard_config as DC
    values, backend = {}, None
    for sid, key in rows.items():
        row = page.rows[sid]
        default = DC.DEFAULTS[key]
        row.set_widget(str(default) if row.st.kind == "choice" else default)
        values[key] = row._file_value(row.value())
        backend = backend or row.st.backend
    backend.set_many(values)


def _say(label, msg, cls):
    label.set_text(msg)
    for c in ("ok", "err"):
        label.remove_css_class(c)
    label.add_css_class(cls)
    label.set_visible(True)


class SectionsReset(Gtk.Box):
    """Show every dashboard section again. One click, no confirmation: it only changes which
    parts are visible and loses nothing. The other dashboard preferences are not touched."""

    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.page = page
        self.add_css_class("setting")
        title = Gtk.Label(label="Restore section visibility", xalign=0)
        title.add_css_class("setting-label")
        self.append(title)
        hint = Gtk.Label(label="Shows every dashboard section again. Page, animations, monitoring "
                               "interval, text size, density and the analytics settings stay as "
                               "they are.",
                         xalign=0, wrap=True)
        hint.add_css_class("hint")
        self.append(hint)
        button = Gtk.Button(label="Show all sections", halign=Gtk.Align.START)
        button.connect("clicked", self._restore)
        self.append(button)
        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("status")
        self.status.set_visible(False)
        self.append(self.status)

    def _restore(self, _b):
        import dashboard_config as DC
        try:
            restore_dashboard_defaults(self.page, {k: k for k in DC.SECTION_KEYS})
            _say(self.status, "✓ all sections shown", "ok")
        except Exception as e:                      # surface, never crash the window
            _say(self.status, f"✗ {e}", "err")


def DashboardExtras(page):
    """What the Dashboard page adds under its rows: the sections button, then the full reset."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.append(SectionsReset(page))
    box.append(DashboardReset(page))
    return box


class DashboardReset(Gtk.Box):
    """Reset the dashboard's preferences (dashboard.json only). The confirmation is inline:
    the button swaps for a question and Reset / Cancel. Themes, Pomodoro, tasks and routines
    are other files and are never touched."""

    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.page = page
        self.add_css_class("setting")
        title = Gtk.Label(label="Reset dashboard settings", xalign=0)
        title.add_css_class("setting-label")
        self.append(title)
        hint = Gtk.Label(label="Puts every dashboard setting above, including which sections "
                               "show, back to its default. Your theme, Pomodoro settings, tasks "
                               "and routines are not touched.",
                         xalign=0, wrap=True)
        hint.add_css_class("hint")
        self.append(hint)
        self.ask = Gtk.Button(label="Reset…", halign=Gtk.Align.START)
        self.ask.connect("clicked", lambda _b: self._confirm(True))
        self.append(self.ask)
        self.sure = Gtk.Box(spacing=10)
        q = Gtk.Label(label="Reset all dashboard settings to their defaults?", xalign=0)
        yes = Gtk.Button(label="Reset")
        yes.add_css_class("primary")
        yes.connect("clicked", self._reset)
        no = Gtk.Button(label="Cancel")
        no.connect("clicked", lambda _b: self._confirm(False))
        for w in (q, yes, no):
            self.sure.append(w)
        self.sure.set_visible(False)
        self.append(self.sure)
        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("status")
        self.status.set_visible(False)
        self.append(self.status)

    def _confirm(self, asking):
        self.ask.set_visible(not asking)
        self.sure.set_visible(asking)

    def _reset(self, _b):
        import dashboard_config as DC
        try:
            rows = dict(PREF_ROWS)
            rows.update({k: k for k in DC.SECTION_KEYS})
            restore_dashboard_defaults(self.page, rows)
            _say(self.status, "✓ defaults restored", "ok")
        except Exception as e:                      # surface, never crash the window
            _say(self.status, f"✗ {e}", "err")
        self._confirm(False)
