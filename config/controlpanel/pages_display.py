"""Display page extras: the per-monitor refresh-rate chooser.

Valid rates differ per monitor (they come from Hyprland's availableModes), so unlike a
schema `Setting` this list is built from live data: `monitor-rate --list`. Applying runs
`monitor-rate --monitor NAME HZ`, which sets the rate now and remembers it (the `rates` file
in ~/.local/state/hypr-monitors, read by monitor-profile / monitor-mirror), so it survives
layout changes, replugging and reboots.

A rate the monitor cannot show would leave a blank screen, so every change is only tried
(`--try`: live, nothing written) until "Keep" is pressed; Keep then saves it. Unless Keep is
pressed within KEEP_SECS (or the page is left / the window closed) the previous rate is
restored, so a rate that blanks the screen is never saved, even if this process dies mid-way.
"""

import json
import os
import re
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import backends as B  # noqa: E402

MONITOR_RATE = os.environ.get("CP_MONITOR_RATE") or os.path.join(
    B.CONF, "hypr", "scripts", "monitors", "monitor-rate")
KEEP_SECS = 15       # time to confirm a change before it is undone
POLL_MS = 4000       # while the page is shown: pick up layout changes / hotplug


# -- pure helpers (unit-tested) ---------------------------------------------------------------
def parse_monitors(text):
    """`monitor-rate --list` JSON -> [{name, desc, current, rates, mirror}]. ValueError if malformed."""
    try:
        out = []
        for m in json.loads(text):
            out.append({"name": str(m["name"]),
                        "desc": re.sub(r"\s+\d{6,}$", "", str(m.get("description") or "").strip()),
                        "current": int(m["current"]),
                        "rates": sorted({int(r) for r in m.get("rates") or []}),
                        "mirror": bool(m.get("mirror"))})
        return out
    except (TypeError, KeyError, ValueError, AttributeError) as e:
        raise ValueError(f"unexpected monitor list ({e})") from e


def title_for(name):
    kind = "Laptop screen" if re.match(r"(eDP|LVDS|DSI)", name, re.I) else "External screen"
    return f"{kind} ({name})"


def run_rate(args, timeout=10):
    """Run monitor-rate; return stdout, raise RuntimeError with its message on failure."""
    try:
        r = subprocess.run([MONITOR_RATE, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(str(e)) from e
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "monitor-rate failed")
    return r.stdout


# -- the widget -------------------------------------------------------------------------------
class RefreshRates(Gtk.Box):
    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.page = page
        self._rows = []             # one dict per monitor row
        self._last = None           # last --list text shown, to skip no-op rebuilds
        self._gen = 0               # newest fetch; older results are dropped
        self._building = False      # dropdowns fire notify::selected while being filled / reset
        self._busy = False          # a monitor-rate call is running
        self._pending = None        # {"row", "prev", "new", "left"} while awaiting Keep / Revert
        self._tick = 0
        self._poll = 0

        title = Gtk.Label(label="SCREEN REFRESH RATE", xalign=0)
        title.add_css_class("section-title")
        self.append(title)
        hint = Gtk.Label(
            label="How many times per second the screen redraws. Higher is smoother but uses more "
                  "power; only rates the screen itself reports are offered. A change is kept "
                  f"across restarts and replugging, but goes back after {KEEP_SECS} seconds "
                  "unless you press Keep.",
            xalign=0, wrap=True)
        hint.add_css_class("hint")
        self.append(hint)

        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.append(self.list)

        self.strip = Gtk.Box(spacing=10)
        self.strip.add_css_class("setting")
        self.strip_label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.keep_btn = Gtk.Button(label="Keep")
        self.keep_btn.add_css_class("primary")
        self.keep_btn.connect("clicked", self._on_keep)
        self.revert_btn = Gtk.Button(label="Revert")
        self.revert_btn.connect("clicked", lambda _b: self._start_revert())
        for w in (self.strip_label, self.keep_btn, self.revert_btn):
            self.strip.append(w)
        self.strip.set_visible(False)
        self.append(self.strip)

        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("status")
        self.status.set_visible(False)
        self.append(self.status)

        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    # -- loading ---------------------------------------------------------------------------
    def reload(self):
        """Called by the page on open / its Revert button, and by the poll while shown."""
        if self._pending or self._busy:
            return
        self._gen += 1
        threading.Thread(target=self._fetch, args=(self._gen,), daemon=True).start()

    def _fetch(self, gen):
        try:
            text = run_rate(["--list"], 5)
            mons, err = parse_monitors(text), None
        except (RuntimeError, ValueError) as e:
            text, mons, err = None, None, str(e)
        GLib.idle_add(self._loaded, gen, text, mons, err)

    def _loaded(self, gen, text, mons, err):
        if gen != self._gen or self._pending or self._busy:
            return False
        key = text if err is None else "ERR:" + err
        if key == self._last:
            return False
        self._last = key
        self._building = True
        try:
            child = self.list.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.list.remove(child)
                child = nxt
            self._rows = []
            if err is not None:
                self._note(f"unavailable: {err}", "status err")
            elif not mons:
                self._note("No active screen found.", "hint")
            else:
                for m in mons:
                    self._add_row(m)
        finally:
            self._building = False
        self._sync_sensitivity()
        return False

    def _note(self, text, css):
        lab = Gtk.Label(label=text, xalign=0, wrap=True)
        for c in css.split():
            lab.add_css_class(c)
        self.list.append(lab)

    def _add_row(self, m):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("setting")
        top = Gtk.Box(spacing=10)
        name = Gtk.Label(label=title_for(m["name"]), xalign=0, hexpand=True, wrap=True)
        name.add_css_class("setting-label")
        dd = Gtk.DropDown.new_from_strings([f"{hz} Hz" for hz in m["rates"]])
        dd.set_valign(Gtk.Align.CENTER)
        dd.set_selected(m["rates"].index(m["current"]) if m["current"] in m["rates"]
                        else Gtk.INVALID_LIST_POSITION)
        top.append(name)
        top.append(dd)
        box.append(top)
        notes = [m["desc"]] if m["desc"] else []
        if m["mirror"]:
            notes.append("mirroring: this screen copies another, so its rate follows that one")
        elif len(m["rates"]) < 2:
            notes.append("only offers " + (f"{m['rates'][0]} Hz" if m["rates"] else "its current rate")
                         + " at its current resolution")
        if notes:
            hint = Gtk.Label(label=" · ".join(notes), xalign=0, wrap=True)
            hint.add_css_class("hint")
            box.append(hint)
        row = {"m": m, "dd": dd, "shown": m["current"]}
        dd.connect("notify::selected", self._on_selected, row)
        self._rows.append(row)
        self.list.append(box)

    def _sync_sensitivity(self):
        free = not (self._busy or self._pending)
        for r in self._rows:
            m = r["m"]
            r["dd"].set_sensitive(free and not m["mirror"] and len(m["rates"]) > 1)

    def _reset_dropdown(self, row, hz):
        row["shown"] = hz
        rates = row["m"]["rates"]
        self._building = True
        try:
            row["dd"].set_selected(rates.index(hz) if hz in rates else Gtk.INVALID_LIST_POSITION)
        finally:
            self._building = False

    def _say(self, text, cls=""):
        self.status.set_text(text)
        for c in ("ok", "err"):
            self.status.remove_css_class(c)
        if cls:
            self.status.add_css_class(cls)
        self.status.set_visible(bool(text))

    # -- changing a rate -------------------------------------------------------------------
    def _on_selected(self, dd, _pspec, row):
        if self._building or self._busy or self._pending:
            return
        sel, rates = dd.get_selected(), row["m"]["rates"]
        if sel == Gtk.INVALID_LIST_POSITION or sel >= len(rates) or rates[sel] == row["shown"]:
            return
        self._busy = True
        self._sync_sensitivity()
        self._say("applying…")
        threading.Thread(target=self._apply, args=(row, row["shown"], rates[sel]), daemon=True).start()

    def _apply(self, row, prev, new):
        try:
            run_rate(["--try", "--monitor", row["m"]["name"], str(new)])
            err = None
        except RuntimeError as e:
            err = str(e)
        GLib.idle_add(self._applied, row, prev, new, err)

    def _applied(self, row, prev, new, err):
        self._busy = False
        if err is not None:
            self._reset_dropdown(row, prev)
            self._sync_sensitivity()
            self._say(f"✗ {err}", "err")
            return False
        if not self.get_mapped():        # the page was left while this was applying: nobody can confirm
            self._revert_call({"row": row, "prev": prev, "new": new})
            self._reset_dropdown(row, prev)
            self._sync_sensitivity()
            return False
        row["shown"] = new
        self._pending = {"row": row, "prev": prev, "new": new, "left": KEEP_SECS}
        self._sync_sensitivity()
        self._say("")
        self._show_strip()
        self._tick = GLib.timeout_add_seconds(1, self._on_tick)
        return False

    def _show_strip(self):
        p = self._pending
        self.strip_label.set_text(
            f"Keep {p['new']} Hz on {p['row']['m']['name']}? Going back to {p['prev']} Hz in "
            f"{p['left']} s if you don't press Keep.")
        self.strip.set_visible(True)

    def _stop_tick(self):
        if self._tick:
            GLib.source_remove(self._tick)
            self._tick = 0

    def _on_tick(self):
        if not self._pending:
            self._tick = 0
            return False
        self._pending["left"] -= 1
        if self._pending["left"] <= 0:
            self._tick = 0
            self._start_revert()
            return False
        self._show_strip()
        return True

    def _on_keep(self, _b):
        p = self._pending
        if not p or self._busy:
            return
        self._stop_tick()
        self._busy = True
        self.strip_label.set_text("Saving…")
        self.keep_btn.set_sensitive(False)
        self.revert_btn.set_sensitive(False)

        def work():           # the same call without --try: applies again (no change) and saves
            try:
                run_rate(["--monitor", p["row"]["m"]["name"], str(p["new"])])
                err = None
            except RuntimeError as e:
                err = str(e)
            GLib.idle_add(self._kept, p, err)
        threading.Thread(target=work, daemon=True).start()

    def _kept(self, p, err):
        self._busy = False
        self._pending = None
        self.strip.set_visible(False)
        self.keep_btn.set_sensitive(True)
        self.revert_btn.set_sensitive(True)
        self._last = None            # next poll re-reads the real state
        self._sync_sensitivity()
        name = p["row"]["m"]["name"]
        if err is None:
            self._say(f"✓ {name} is now {p['new']} Hz", "ok")
        else:
            self._say(f"✗ {name} is on {p['new']} Hz for now, but it could not be saved: {err}", "err")
        return False

    # -- reverting -------------------------------------------------------------------------
    def _revert_call(self, p):
        """Put the previous rate back (blocking). Returns an error string or None.
        If monitor-rate refuses (the screen dropped out of Hyprland's list, or the old rate is not
        offered), fall back to `hyprctl reload`: it re-reads the saved config, which never
        contains an unkept rate."""
        try:
            run_rate(["--try", "--monitor", p["row"]["m"]["name"], str(p["prev"])])
            return None
        except RuntimeError as e:
            first = str(e)
        try:
            r = subprocess.run(["hyprctl", "reload"], capture_output=True, text=True, timeout=10)
            return None if r.returncode == 0 else first
        except (OSError, subprocess.SubprocessError):
            return first

    def _start_revert(self):
        p = self._pending
        if not p or self._busy:
            return
        self._stop_tick()
        self._busy = True
        self.strip_label.set_text(f"Going back to {p['prev']} Hz…")
        self.keep_btn.set_sensitive(False)
        self.revert_btn.set_sensitive(False)

        def work():
            GLib.idle_add(self._reverted, p, self._revert_call(p))
        threading.Thread(target=work, daemon=True).start()

    def _reverted(self, p, err):
        self._busy = False
        self._pending = None
        self.strip.set_visible(False)
        self.keep_btn.set_sensitive(True)
        self.revert_btn.set_sensitive(True)
        self._reset_dropdown(p["row"], p["prev"] if err is None else p["new"])
        self._last = None
        self._sync_sensitivity()
        if err is None:
            self._say(f"Went back to {p['prev']} Hz on {p['row']['m']['name']}")
        else:
            self._say(f"✗ could not go back to {p['prev']} Hz: {err}", "err")
        return False

    # -- lifecycle -------------------------------------------------------------------------
    def _on_map(self, _w):
        if not self._poll:
            self._poll = GLib.timeout_add(POLL_MS, self._on_poll)
        self.reload()

    def _on_poll(self):
        self.reload()
        return True

    def _on_unmap(self, _w):
        """Page left or window closed. An unconfirmed change goes back at once (synchronously:
        the process may be exiting, so a worker thread could be killed half-way)."""
        if self._poll:
            GLib.source_remove(self._poll)
            self._poll = 0
        p = self._pending
        if p and not self._busy:     # busy = Keep is saving or a revert is already running: leave it
            self._stop_tick()
            err = self._revert_call(p)
            self._pending = None
            self.strip.set_visible(False)
            self._reset_dropdown(p["row"], p["prev"] if err is None else p["new"])
            self._last = None
            self._sync_sensitivity()
            self._say(f"Went back to {p['prev']} Hz (not kept)" if err is None
                      else f"✗ could not go back to {p['prev']} Hz: {err}", "" if err is None else "err")
