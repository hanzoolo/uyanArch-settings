"""Settings > Closing windows, below the four SUPER+Q rows: one rule per app and per
terminal program ("Ask first" / "Close instantly" / follow the row above).

Everything lives in ~/.config/hypr/close-rules.json, which hypr/scripts/claude/close-window
reads on every SUPER+Q press (nothing to reload):

    {"default": "ask", "terminal_idle": "close", "terminal_busy": "ask", "claude": "ask",
     "apps": {"floorp": "close"},          # Hyprland window class, lower-cased
     "programs": {"btop": "close"}}        # the program in the terminal's foreground

The four top-level keys are ordinary schema rows (JsonKey); this widget owns "apps" and
"programs". No entry = follow the row above. The card's "don't ask again" button writes
the same keys. The lists come from the windows open now, the apps and programs SUPER+Q
was pressed on (close-window logs them to ~/.local/state/close-confirm/seen.json), and
anything that already has a rule.
Tests: CLOSE_RULES_FILE / CLOSE_SEEN_FILE point both files at a sandbox.
"""

import json
import os
import subprocess
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402
try:                                       # GLib >= 2.86 moved DesktopAppInfo to GioUnix
    gi.require_version("GioUnix", "2.0")
    from gi.repository import GioUnix as _DAI  # noqa: E402
except (ValueError, ImportError):
    _DAI = Gio

import backends as B  # noqa: E402

RULES = os.environ.get("CLOSE_RULES_FILE") or os.path.join(B.CONF, "hypr", "close-rules.json")
SEEN = os.environ.get("CLOSE_SEEN_FILE") or os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
    "close-confirm", "seen.json")
TERMINAL_EXES = ("/foot", "/footclient")     # terminals are ruled by program, not by class

APP_CHOICES = [("", "Same as “any other app” above"), ("ask", "Ask first"),
               ("close", "Close instantly")]
PROG_CHOICES = [("", "Same as “running a program” above"), ("ask", "Ask first"),
                ("close", "Close instantly")]
ADD_CHOICES = [("close", "Close instantly"), ("ask", "Ask first")]


def _label(text, css=None, **kw):
    kw.setdefault("xalign", 0)
    lab = Gtk.Label(label=text, **kw)
    if css:
        lab.add_css_class(css)
    return lab


def _ago(ts):
    d = int(time.time() - ts)
    for n, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if d >= n:
            return f"{d // n} {unit} ago"
    return "just now"


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _rule_map(d, key):
    m = d.get(key)
    if not isinstance(m, dict):
        return {}
    return {k: v for k, v in m.items() if v in ("ask", "close")}


def open_windows():
    """{class_lower: (title, class)} of the windows open now, terminals left out."""
    try:
        out = subprocess.run(["hyprctl", "-j", "clients"], capture_output=True, text=True,
                             timeout=3).stdout
        clients = json.loads(out or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    wins = {}
    for c in clients:
        orig = c.get("class") or ""
        cls = orig.lower()
        if not cls:
            continue
        try:
            exe = os.readlink(f"/proc/{c.get('pid')}/exe")
        except OSError:
            exe = ""
        if exe.endswith(TERMINAL_EXES):
            continue
        wins.setdefault(cls, (c.get("title") or "", orig))
    return wins


class AppNames:
    """Class -> the name in its .desktop file, the way close-window finds it:
    <class>.desktop, else a StartupWMClass match, else the class's last dotted part."""

    def __init__(self):
        self.by_wm = {}
        for info in Gio.AppInfo.get_all():
            wm = info.get_startup_wm_class() if hasattr(info, "get_startup_wm_class") else None
            if wm:
                self.by_wm.setdefault(wm.lower(), info.get_name())

    def get(self, key, orig="", seen_name=""):
        """key = lower-cased class; orig = the class as Hyprland reports it (desktop file
        names are case-sensitive: org.gnome.Nautilus.desktop)."""
        for cls in dict.fromkeys(c for c in (orig, key) if c):
            try:
                info = _DAI.DesktopAppInfo.new(f"{cls}.desktop")
            except TypeError:                 # the constructor raises on "not found"
                info = None
            if info is not None:
                return info.get_name()
        return self.by_wm.get(key) or seen_name or (orig or key).rsplit(".", 1)[-1]


class RuleRow(Gtk.Box):
    """One app or program: name, where it was seen, and its rule."""

    def __init__(self, owner, kind, key, title, note, rule):
        super().__init__(spacing=10)
        self.add_css_class("setting")
        self.owner, self.kind, self.key, self._building = owner, kind, key, True
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(_label(title, "setting-label"))
        if note:
            hint = _label(note, "hint", ellipsize=3)   # END
            text.append(hint)
        self.append(text)
        self.choices = APP_CHOICES if kind == "apps" else PROG_CHOICES
        self.drop = Gtk.DropDown.new_from_strings([lbl for _v, lbl in self.choices])
        self.drop.set_valign(Gtk.Align.CENTER)
        self.drop.set_selected([v for v, _l in self.choices].index(rule or ""))
        self.drop.connect("notify::selected", self._picked)
        self.append(self.drop)
        self._building = False

    def _picked(self, *_):
        if self._building:
            return
        self.owner.set_rule(self.kind, self.key, self.choices[self.drop.get_selected()][0])


class CloseRules(Gtk.Box):
    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.page = page
        self.apps_b = B.JsonKey(RULES, "apps", {})
        self.progs_b = B.JsonKey(RULES, "programs", {})

        self.append(_label("APPS", "section-title"))
        self.append(_label("Windows open now and apps you've pressed SUPER+Q on. Give one its own "
                           "rule, or leave it following “any other app” above.", "hint", wrap=True))
        self.app_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.append(self.app_list)
        self.app_entry, self.app_add = self._add_row(
            "Window class (hyprctl clients), e.g. obsidian", "apps")

        self.append(_label("TERMINAL PROGRAMS", "section-title"))
        self.append(_label("Programs a terminal was running when you pressed SUPER+Q, e.g. btop or "
                           "nvim. A terminal at its shell prompt follows “at its prompt” above. "
                           "Claude Code has its own row above.", "hint", wrap=True))
        self.prog_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.append(self.prog_list)
        self.prog_entry, self.prog_add = self._add_row("Program name, e.g. htop", "programs")

        refresh = Gtk.Button(label="Refresh lists", halign=Gtk.Align.START)
        refresh.connect("clicked", lambda _b: self.reload())
        self.append(refresh)
        self.status = _label("", "status", wrap=True)
        self.status.set_visible(False)
        self.append(self.status)
        self._shown_once = False
        self.connect("map", self._mapped)     # pick up apps SUPER+Q met since the last look
        self.reload()

    def _mapped(self, *_):
        if self._shown_once:                  # the first map follows the build: already fresh
            GLib.idle_add(lambda: (self.rebuild(), False)[-1])
        self._shown_once = True

    def _add_row(self, placeholder, kind):
        box = Gtk.Box(spacing=8)
        entry = Gtk.Entry(placeholder_text=placeholder, hexpand=True)
        drop = Gtk.DropDown.new_from_strings([lbl for _v, lbl in ADD_CHOICES])
        btn = Gtk.Button(label="Add")

        def add(*_):
            key = entry.get_text().strip()
            if kind == "apps":
                key = key.lower()
            if not key:
                return
            entry.set_text("")
            self.set_rule(kind, key, ADD_CHOICES[drop.get_selected()][0], rebuild=True)
        entry.connect("activate", add)
        btn.connect("clicked", add)
        for w in (entry, drop, btn):
            box.append(w)
        self.append(box)
        return entry, drop

    # -- state ---------------------------------------------------------------
    def reload(self):
        """Re-read both files (also run by the page's Revert)."""
        self.rebuild()

    def rebuild(self):
        for box in (self.app_list, self.prog_list):
            child = box.get_first_child()
            while child:
                nxt = child.get_next_sibling()
                box.remove(child)
                child = nxt
        rules, seen = _load(RULES), _load(SEEN)
        apps, progs = _rule_map(rules, "apps"), _rule_map(rules, "programs")
        seen_apps = seen.get("apps") if isinstance(seen.get("apps"), dict) else {}
        seen_progs = seen.get("programs") if isinstance(seen.get("programs"), dict) else {}
        wins, names = open_windows(), AppNames()

        def last(m, k):
            v = m.get(k)
            return v.get("last", 0) if isinstance(v, dict) else 0

        keys = set(wins) | set(seen_apps) | set(apps)
        order = sorted(keys, key=lambda k: (k not in wins, -last(seen_apps, k), k))
        if not order:
            self.app_list.append(_label("No apps yet.", "hint"))
        for k in order:
            s = seen_apps.get(k) if isinstance(seen_apps.get(k), dict) else {}
            bits = [k]
            if k in wins:
                bits.append("open now")
            if s.get("last"):
                bits.append(f"SUPER+Q {_ago(s['last'])}")
            orig = wins[k][1] if k in wins else s.get("class", "")
            self.app_list.append(RuleRow(self, "apps", k, names.get(k, orig, s.get("name", "")),
                                         " · ".join(bits), apps.get(k)))

        pkeys = set(seen_progs) | set(progs)
        porder = sorted(pkeys, key=lambda k: (-last(seen_progs, k), k))
        if not porder:
            self.prog_list.append(_label("None yet — they appear after the first SUPER+Q on a "
                                         "terminal running them.", "hint", wrap=True))
        for k in porder:
            s = seen_progs.get(k) if isinstance(seen_progs.get(k), dict) else {}
            note = f"SUPER+Q {_ago(s['last'])}" if s.get("last") else "added by hand"
            self.prog_list.append(RuleRow(self, "programs", k, k, note, progs.get(k)))

    def set_rule(self, kind, key, value, rebuild=False):
        backend = self.apps_b if kind == "apps" else self.progs_b
        m = _rule_map(_load(RULES), kind)           # the file is the truth; never write stale state
        if value:
            m[key] = value
        else:
            m.pop(key, None)
        try:
            backend.set(m)
        except Exception as e:      # noqa: BLE001 — show it, never crash the window
            self.say(f"Not saved: {e}", "err")
            return
        what = {"": "follows the row above", "ask": "asks first",
                "close": "closes instantly"}[value]
        self.say(f"saved: {key} {what} (from the next SUPER+Q)", "ok")
        if rebuild:
            GLib.idle_add(lambda: (self.rebuild(), False)[-1])

    def say(self, text, cls=""):
        self.status.set_text(text)
        self.status.set_visible(bool(text))
        for c in ("ok", "err"):
            self.status.remove_css_class(c)
        if cls:
            self.status.add_css_class(cls)
