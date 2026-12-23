"""Apps › Default apps and Apps › Autostart (2026-12-13).

Default apps: one row per kind of file (browser, file manager, images, PDF, text, video, music,
email). The list is every installed app that says it opens that type (Gio.AppInfo); picking one
makes it the default for every MIME type of the row (Gio writes ~/.config/mimeapps.list, copied
to the session backup first, so Revert puts it back).

Autostart: what starts at login, from the three places it can come from —
  1. Hyprland `exec-once` lines (hyprland.conf). Off = the line is commented out in place with
     the marker `# [off: Settings] `; only lines carrying that marker are ever switched back on,
     so lines you commented out yourself stay yours. Core desktop lines are shown but locked; lines
     whose feature has its own switch elsewhere show a button to that switch instead of a second one.
  2. Desktop apps (XDG autostart). Off = a copy in ~/.config/autostart with Hidden=true, which
     systemd's autostart generator honours. Entries are filtered the way that generator does it
     (OnlyShowIn / NotShowIn for Hyprland, TryExec, X-systemd-skip, X-GNOME-Autostart-Phase).
  3. Your own systemd user units (~/.config/systemd/user, enabled or disabled; links skipped):
     `systemctl --user enable|disable`.
All of it takes effect at the next login; nothing is started or stopped now."""

import configparser
import os
import re
import shutil
import subprocess

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

import backends as B  # noqa: E402
from pages_extra import _page_box, _section, _title  # noqa: E402
from pages_more import card, clear, in_thread, label, run, say, status_label  # noqa: E402

HYPRCONF = os.path.join(B.CONF, "hypr", "hyprland.conf")
DESKTOP = "Hyprland"

# ---------------------------------------------------------------------- default apps
CATEGORIES = [
    ("Web browser", "", ["x-scheme-handler/http", "x-scheme-handler/https", "text/html",
                               "application/xhtml+xml"]),
    ("File manager", "", ["inode/directory"]),
    ("Image viewer", "", ["image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
                                "image/tiff", "image/avif", "image/svg+xml"]),
    ("PDF viewer", "", ["application/pdf"]),
    ("Text editor", "", ["text/plain"]),
    ("Video player", "", ["video/mp4", "video/x-matroska", "video/webm", "video/quicktime"]),
    ("Music player", "", ["audio/mpeg", "audio/flac", "audio/ogg", "audio/x-wav", "audio/mp4"]),
    ("Email", "", ["x-scheme-handler/mailto"]),
]


def mimeapps_path():
    return os.path.join(GLib.get_user_config_dir(), "mimeapps.list")


def candidates(mimes):
    """Apps that open any of these types, by id, sorted by name: [(id, name, AppInfo)]."""
    seen = {}
    for m in mimes:
        for a in Gio.AppInfo.get_all_for_type(m):
            if a.get_id() and a.get_id() not in seen:
                seen[a.get_id()] = a
    return sorted(((i, a.get_display_name() or i, a) for i, a in seen.items()),
                  key=lambda t: t[1].lower())


def current_default(mimes):
    """(app id or None, mixed?) — the first type's default, and whether the others disagree."""
    ids = []
    for m in mimes:
        a = Gio.AppInfo.get_default_for_type(m, False)
        ids.append(a.get_id() if a else None)
    first = ids[0]
    return first, any(i != first for i in ids[1:] if i is not None)


def set_default(app, mimes):
    path = mimeapps_path()
    if os.path.exists(path):
        B.backup(path)
    for m in mimes:
        app.set_as_default_for_type(m)
    return path


class DefaultAppsPage(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = _page_box()
        box.append(_title("Default apps"))
        box.append(label("Which app opens a link or a file when you open it from anywhere "
                         "(file manager, terminal `xdg-open`, another app).", "hint", wrap=True))
        box.append(_section("Open with"))
        self.rows = {}
        for name, glyph, mimes in CATEGORIES:
            box.append(self._row(name, glyph, mimes))
        foot = Gtk.Box(spacing=10)
        foot.add_css_class("footer")
        rv = Gtk.Button(label="Revert this page to how it was when I opened Settings")
        rv.connect("clicked", lambda _b: self._revert())
        foot.append(rv)
        self.note = label("", "status", hexpand=True)
        foot.append(self.note)
        box.append(foot)
        self.set_child(box)
        self.files = [mimeapps_path()]
        self.reload()

    def _row(self, name, glyph, mimes):
        c = card()
        top = Gtk.Box(spacing=12)
        g = label(glyph, "tag")
        g.add_css_class("home-glyph-small")
        top.append(g)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(label(name, "setting-label"))
        hint = label("", "hint", wrap=True)
        text.append(hint)
        top.append(text)
        drop = Gtk.DropDown.new_from_strings([])
        drop.set_valign(Gtk.Align.CENTER)
        top.append(drop)
        c.append(top)
        status = status_label()
        c.append(status)
        r = {"mimes": mimes, "drop": drop, "hint": hint, "status": status, "apps": [],
             "loading": False}
        drop.connect("notify::selected", lambda *_: self._picked(name))
        self.rows[name] = r
        return c

    def reload(self):
        for name, r in self.rows.items():
            r["loading"] = True
            apps = candidates(r["mimes"])
            cur, mixed = current_default(r["mimes"])
            ids = [i for i, _n, _a in apps]
            labels = [n for _i, n, _a in apps]
            if cur is None or cur not in ids:
                labels = ["(none set)"] + labels
                apps = [(None, "(none set)", None)] + apps
                ids = [None] + ids
            r["apps"] = apps
            r["drop"].set_model(Gtk.StringList.new(labels))
            r["drop"].set_selected(ids.index(cur) if cur in ids else 0)
            r["drop"].set_sensitive(len(apps) > 1 or cur is not None)
            types = ", ".join(m.split("/")[-1] for m in r["mimes"][:4]) + \
                ("…" if len(r["mimes"]) > 4 else "")
            r["hint"].set_text(("mixed: some of these types open in another app — picking one "
                                "sets them all. " if mixed else "") + types)
            r["loading"] = False

    def _picked(self, name):
        r = self.rows[name]
        if r["loading"]:
            return
        i = r["drop"].get_selected()
        if not (0 <= i < len(r["apps"])) or r["apps"][i][2] is None:
            return
        app_id, app_name, app = r["apps"][i]
        try:
            set_default(app, r["mimes"])
            say(r["status"], f"✓ {app_name} opens these now", "ok")
        except GLib.Error as e:
            say(r["status"], f"✗ {e.message}", "err")

    def _revert(self):
        done = B.restore(self.files)
        GLib.timeout_add(300, lambda: (self.reload(), False)[1])   # Gio re-reads the file
        self.note.set_text("restored" if done else "nothing changed yet this session")


# ---------------------------------------------------------------------- autostart: Hyprland
OFF_MARK = "# [off: Settings] "
_EXEC = re.compile(r"^(?P<ind>\s*)(?P<off># \[off: Settings\] )?exec-once\s*=\s*(?P<cmd>.+?)\s*$")

# program (the command's first word, path stripped) -> name; these are the desktop itself: shown,
# never switched off here. Matched on the program, not a substring: "waybar" must not catch
# ~/.config/waybar/scripts/autohide.sh.
CORE = [("waybar", "Waybar (the bar)"), ("mako", "Notifications (mako)"),
        ("polkit-gnome-authentication-agent-1", "Password prompts (polkit agent)"),
        ("hypridle", "Idle lock and screen-off (hypridle)"), ("awww-daemon", "Wallpaper daemon"),
        ("monitor-watch", "Screen plug/unplug watcher"), ("swayosd-server", "Volume / brightness pop-ups"),
        ("wl-paste --watch cliphist", "Clipboard history")]
# command fragment -> (name, where its own switch is: a setting id or a page)
MANAGED = [("dashboard --autostart", "Dashboard at login", ("find", "dash_autostart")),
           ("autohide.sh", "Waybar auto-hide", ("find", "autohide")),
           ("quote-notify.sh", "Quote notifications", ("find", "quotes_notify")),
           ("cursor-motion-daemon", "Cursor motion effects", ("find", "curpulse")),
           ("nightlight.sh login", "Night light schedule", ("find", "nl_sched")),
           ("rotate.py daemon", "Wallpaper rotation", ("page", "Appearance")),
           ("screen-glitch-daemon", "Screen glitch effect", ("page", "Appearance"))]


def _match(cmd, table):
    return next((row for row in table if row[0] in cmd), None)


def _core(cmd):
    words = cmd.split()
    prog = os.path.basename(words[0].strip("'\"")) if words else ""
    return next((row for row in CORE if row[0] == prog or (" " in row[0] and row[0] in cmd)), None)


def hypr_entries(text):
    """[{line, cmd, on, kind core|managed|free, name, target}] for every exec-once line that is
    active or switched off by us (a line you commented out yourself is not listed)."""
    out = []
    for n, ln in enumerate(text.splitlines()):
        m = _EXEC.match(ln)
        if not m:
            continue
        cmd = m.group("cmd")
        man = _match(cmd, MANAGED)
        core = None if man else _core(cmd)
        e = {"line": n, "cmd": cmd, "on": not m.group("off")}
        if core:
            e.update(kind="core", name=core[1], target=None)
        elif man:
            e.update(kind="managed", name=man[1], target=man[2])
        else:
            first = cmd.split()[0] if cmd.split() else cmd
            e.update(kind="free", name=os.path.basename(first.strip("'\"")), target=None)
        out.append(e)
    return out


def hypr_set(path, cmd, on):
    """Switch the exec-once line running `cmd` on or off, in place. Core lines are refused."""
    if _core(cmd) and not _match(cmd, MANAGED):
        raise B.ConfigError("a core desktop line: not switched off from here")
    text = B._read(path)
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        m = _EXEC.match(ln)
        if m and m.group("cmd") == cmd:
            ind = m.group("ind")
            body = ln[len(ind) + (len(OFF_MARK) if m.group("off") else 0):]
            lines[i] = ind + ("" if on else OFF_MARK) + body
            new = "\n".join(lines)
            if new != text:
                B._write(path, new)
            return
    raise B.ConfigError("line not found (was hyprland.conf edited meanwhile?)")


# ---------------------------------------------------------------------- autostart: XDG
LOCKED_XDG = ("at-spi-dbus-bus.desktop", "xdg-user-dirs.desktop")


def _desktop(path):
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    try:
        cp.read(path, encoding="utf-8")
        return dict(cp["Desktop Entry"]) if cp.has_section("Desktop Entry") else None
    except (configparser.Error, OSError, UnicodeDecodeError):
        return None


def xdg_dirs():
    user = os.path.join(GLib.get_user_config_dir(), "autostart")
    system = [os.path.join(d, "autostart") for d in GLib.get_system_config_dirs()]
    return user, system


def xdg_entries(user_dir, system_dirs, desktop=DESKTOP, which=shutil.which):
    """[{file, name, exec, on, user_copy, locked}] the way systemd-xdg-autostart-generator sees
    them: the user dir overrides a system file of the same name."""
    files = {}
    for d in list(reversed(system_dirs)) + [user_dir]:
        try:
            for f in os.listdir(d):
                if f.endswith(".desktop"):
                    files[f] = os.path.join(d, f)
        except OSError:
            pass
    out = []
    for f, path in sorted(files.items()):
        e = _desktop(path)
        if not e:
            continue
        only = [x for x in e.get("OnlyShowIn", "").split(";") if x]
        notin = [x for x in e.get("NotShowIn", "").split(";") if x]
        if (only and desktop not in only) or desktop in notin:
            continue
        if e.get("X-systemd-skip", "").lower() == "true":     # (a Phase does not skip: Easy
            continue                                          # Effects has one and starts)
        if e.get("TryExec") and not which(e["TryExec"]):
            continue
        hidden = e.get("Hidden", "").lower() == "true" or \
            e.get("X-GNOME-Autostart-enabled", "true").lower() == "false"
        out.append({"file": f, "path": path, "name": e.get("Name", f), "exec": e.get("Exec", ""),
                    "comment": e.get("Comment", ""),
                    "on": not hidden, "user_copy": path.startswith(user_dir + os.sep),
                    "locked": f in LOCKED_XDG})
    return out


def _set_key(text, key, value):
    """Set key=value inside [Desktop Entry] (add it at the end of that group if missing)."""
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.strip() == "[Desktop Entry]"), None)
    if start is None:
        raise B.ConfigError("no [Desktop Entry] group")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("[")), len(lines))
    for i in range(start + 1, end):
        if re.match(rf"^{re.escape(key)}\s*=", lines[i]):
            lines[i] = f"{key}={value}"
            return "\n".join(lines)
    ins = end
    while ins > start + 1 and not lines[ins - 1].strip():
        ins -= 1
    lines.insert(ins, f"{key}={value}")
    return "\n".join(lines)


def xdg_set(entry, user_dir, on):
    if entry["locked"]:
        raise B.ConfigError("needed by the session: not switched off from here")
    dest = os.path.join(user_dir, entry["file"])
    if entry["user_copy"]:
        text = B._read(dest)
        new = _set_key(text, "Hidden", "false" if on else "true")
        if not on and "X-GNOME-Autostart-enabled" in text:
            new = _set_key(new, "X-GNOME-Autostart-enabled", "false")
        elif on:
            new = _set_key(new, "X-GNOME-Autostart-enabled", "true") \
                if "X-GNOME-Autostart-enabled" in text else new
        if new != text:
            B._write(dest, new)
        return dest
    text = B._read(entry["path"])
    if on:
        if entry["on"]:
            return None                            # a system entry is on unless overridden
        # off in its own file (Hidden=true / X-GNOME-Autostart-enabled=false): a user copy
        # that switches it on, since the user copy wins over the system file
        text = _set_key(text, "Hidden", "false")
        if "X-GNOME-Autostart-enabled" in text:
            text = _set_key(text, "X-GNOME-Autostart-enabled", "true")
    else:
        text = _set_key(text, "Hidden", "true")    # first override: a user copy, Hidden=true
    os.makedirs(user_dir, exist_ok=True)
    tmp = dest + ".cp-tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, dest)
    return dest


# ---------------------------------------------------------------------- autostart: user units
LOCKED_UNITS = ("hyprland-session.service",)


def unit_entries(unit_dir, systemctl=None):
    """[{unit, on, locked, desc}] for your own units (regular files in unit_dir; links such as
    masks are skipped) that can be enabled or disabled."""
    systemctl = systemctl or (lambda *a: run(["systemctl", "--user", *a], 10))
    names = []
    try:
        for f in sorted(os.listdir(unit_dir)):
            p = os.path.join(unit_dir, f)
            if f.endswith((".service", ".timer")) and os.path.isfile(p) and not os.path.islink(p):
                names.append(f)
    except OSError:
        return []
    out = []
    for u in names:
        rc, state, _e = systemctl("is-enabled", u)
        state = state.strip()
        if state not in ("enabled", "disabled"):
            continue                                # static / masked / generated: not ours to flip
        desc = ""
        e = _desktop_unit(os.path.join(unit_dir, u))
        if e:
            desc = e
        out.append({"unit": u, "on": state == "enabled", "locked": u in LOCKED_UNITS,
                    "desc": desc})
    return out


def _desktop_unit(path):
    try:
        with open(path, encoding="utf-8") as fh:
            m = re.search(r"(?m)^Description\s*=\s*(.+)$", fh.read())
        return m.group(1).strip() if m else ""
    except OSError:
        return ""


def unit_set(unit, on, systemctl=None):
    if unit in LOCKED_UNITS:
        raise B.ConfigError("the session itself: not switched off from here")
    systemctl = systemctl or (lambda *a: run(["systemctl", "--user", *a], 20))
    rc, _o, err = systemctl("enable" if on else "disable", unit)
    if rc:
        raise B.ConfigError(err.strip() or "systemctl failed")


# ---------------------------------------------------------------------- Autostart page
class AutostartPage(Gtk.ScrolledWindow):
    """hypr_conf / xdg / unit_dir / systemctl / open_setting can be swapped for tests."""

    def __init__(self, open_setting=None, hypr_conf=HYPRCONF, xdg=None, unit_dir=None,
                 systemctl=None):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.open_setting = open_setting or (lambda kind, target: None)
        self.hypr_conf = hypr_conf
        self.xdg = xdg or xdg_dirs()
        self.unit_dir = unit_dir or os.path.join(GLib.get_user_config_dir(), "systemd", "user")
        self.systemctl = systemctl
        box = _page_box()
        box.append(_title("Autostart"))
        box.append(label("What starts when you log in. Switching something here takes effect at "
                         "the next login; nothing is started or stopped now.", "hint", wrap=True))
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(self.body)
        self.set_child(box)
        self.files = [hypr_conf]
        self.connect("map", lambda *_: self.reload())

    def reload(self):
        def work():
            try:
                hyp = hypr_entries(B._read(self.hypr_conf))
            except OSError as e:
                hyp = e
            return (hyp, xdg_entries(*self.xdg),
                    unit_entries(self.unit_dir, self.systemctl))
        in_thread(work, self._show)

    def _show(self, res):
        hyp, xdg, units = res
        clear(self.body)
        self.switches = {}
        self.body.append(_section("Started by Hyprland (hyprland.conf)"))
        c = card()
        if isinstance(hyp, Exception):
            c.append(label(f"hyprland.conf unreadable: {hyp}", "status"))
        for e in hyp if not isinstance(hyp, Exception) else []:
            c.append(self._hypr_row(e))
        self.body.append(c)
        self.body.append(_section("Desktop apps (XDG autostart)"))
        c = card()
        if not xdg:
            c.append(label("none", "hint"))
        for e in xdg:
            c.append(self._row(e["name"], " · ".join(x for x in (e["comment"], e["exec"]) if x),
                               e["on"], e["locked"],
                               "needed by the session" if e["locked"] else "",
                               lambda on, e=e: xdg_set(e, self.xdg[0], on), ("xdg", e["file"])))
        self.body.append(c)
        self.body.append(_section("Your background services (systemd --user)"))
        c = card()
        if not units:
            c.append(label("none", "hint"))
        for u in units:
            c.append(self._row(u["desc"] or u["unit"], u["unit"], u["on"], u["locked"],
                               "the session itself" if u["locked"] else "",
                               lambda on, u=u: unit_set(u["unit"], on, self.systemctl),
                               ("unit", u["unit"])))
        self.body.append(c)

    def _hypr_row(self, e):
        if e["kind"] == "managed":
            row = self._row(e["name"], e["cmd"], e["on"], True, "", None, ("hypr", e["cmd"]))
            btn = Gtk.Button(label="Its own switch ›", valign=Gtk.Align.CENTER)
            btn.set_tooltip_text("this starts by itself and is turned on or off by its own setting")
            btn.connect("clicked", lambda _b, t=e["target"]: self.open_setting(*t))
            sw = self.switches[("hypr", e["cmd"])]
            sw.get_parent().insert_child_after(btn, sw)
            sw.set_visible(False)
            return row
        reason = "part of the desktop" if e["kind"] == "core" else ""
        return self._row(e["name"], e["cmd"], e["on"], e["kind"] == "core", reason,
                         lambda on, e=e: hypr_set(self.hypr_conf, e["cmd"], on), ("hypr", e["cmd"]))

    def _row(self, name, detail, on, locked, reason, write, key):
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        row.add_css_class("autostart-row")
        top = Gtk.Box(spacing=12)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        text.append(label(name, "setting-label"))
        text.append(label(detail + (f"  ·  {reason}" if reason else ""), "hint", wrap=True,
                          selectable=True))
        top.append(text)
        sw = Gtk.Switch(active=on, valign=Gtk.Align.CENTER, sensitive=not locked)
        top.append(sw)
        if locked and write is not None or (locked and reason):
            # a greyed switch reads as "on and changeable" in most looks: say it in words
            sw.set_visible(False)
            tag = label("Always on" if on else "Off", "tag", valign=Gtk.Align.CENTER)
            tag.set_tooltip_text(reason or "not switched from here")
            top.append(tag)
        row.append(top)
        status = status_label()
        row.append(status)
        self.switches[key] = sw
        if write is not None and not locked:
            sw.connect("notify::active", lambda s, _p: self._flip(s, write, status))
        return row

    def _flip(self, sw, write, status):
        on = sw.get_active()

        def done(err):
            if err:
                say(status, f"✗ {err}", "err")
                GLib.timeout_add(2500, lambda: (self.reload(), False)[1])  # show the real state
            else:
                say(status, "✓ " + ("starts at the next login" if on
                                    else "won't start at the next login"), "ok")

        def work():
            try:
                write(on)
                return None
            except (B.ConfigError, OSError) as e:
                return str(e)
        in_thread(work, done)
