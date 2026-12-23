"""Pages that manage the machine rather than tune a config file: Audio, Network, Updates and
Snapshots, plus the storage helpers (mounts, short_meter) used by Apps & Storage
(appman/cleanup.py, which replaced the Storage panel and the Applications launcher page).

Nothing here keeps state of its own. Every page re-reads the system when it is
shown; anything that changes the system runs the real tool (pactl / nmcli / pacman /
timeshift) and anything destructive asks first. Slow reads run in a thread.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from pages_extra import Meter, _page_box, _section, _title  # noqa: E402

HOME = os.path.expanduser("~")
LAUNCH = os.path.join(HOME, ".config", "hypr", "panels", "launch")


# ---------------------------------------------------------------------- helpers
def run(cmd, timeout=30):
    """(returncode, stdout, stderr); never raises."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, "", str(e)


def in_thread(work, done):
    """Run work() off the UI thread, then done(result) on it."""
    def go():
        res = work()
        GLib.idle_add(lambda: (done(res), False)[-1])
    threading.Thread(target=go, daemon=True).start()


def clear(box):
    child = box.get_first_child()
    while child:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def card():
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    b.add_css_class("setting")
    return b


def label(text, css=None, **kw):
    kw.setdefault("xalign", 0)
    lab = Gtk.Label(label=text, **kw)
    if css:
        lab.add_css_class(css)
    return lab


def size(n):
    g = n / 2**30
    if g >= 100:
        return f"{g:.0f} GiB"
    if g >= 1:
        return f"{g:.1f} GiB"
    return f"{n / 2**20:.0f} MiB"


def confirm(widget, heading, detail, buttons, on_pick):
    """Modal question. buttons[0] is Cancel; on_pick(index) runs for any other choice.
    The last button is the default, so Enter picks the recommended one."""
    dlg = Gtk.AlertDialog(message=heading, detail=detail, buttons=buttons,
                          cancel_button=0, default_button=len(buttons) - 1, modal=True)

    def done(d, res):
        try:
            idx = d.choose_finish(res)
        except GLib.Error:
            return
        if idx > 0:
            on_pick(idx)

    dlg.choose(widget.get_root(), None, done)


def in_terminal(script, after=None):
    """Run `script` in a foot window (so sudo/paru can ask for a password and the user
    can watch), keep it open until a key is pressed, then call after() on the UI thread."""
    full = script + '; echo; read -n1 -rsp "Done — press any key to close."'

    def go():
        subprocess.run(["foot", "-e", "bash", "-c", full])
        if after:
            GLib.idle_add(lambda: (after(), False)[-1])
    threading.Thread(target=go, daemon=True).start()


def status_label():
    s = label("", "status", wrap=True)
    s.set_visible(False)
    return s


def say(lab, text, cls=""):
    lab.set_text(text)
    lab.set_visible(bool(text))
    for c in ("ok", "err"):
        lab.remove_css_class(c)
    if cls:
        lab.add_css_class(cls)


def kv(box, key, value):
    row = Gtk.Box(spacing=10)
    k = label(key, "metric-name", width_chars=12)
    v = label(value, "metric-value", hexpand=True, wrap=True, selectable=True)
    row.append(k)
    row.append(v)
    box.append(row)


class MappedPoll:
    """Mixin: call self.refresh() when the widget is shown and every `every` ms while it is."""
    every = 0

    def _poll_init(self):
        self._pt = 0
        self.connect("map", lambda *_: self._poll_start())
        self.connect("unmap", lambda *_: self._poll_stop())

    def _poll_start(self):
        self.refresh()
        if self.every and not self._pt:
            self._pt = GLib.timeout_add(self.every, lambda: (self.refresh(), True)[-1])

    def _poll_stop(self):
        if self._pt:
            GLib.source_remove(self._pt)
            self._pt = 0


# ---------------------------------------------------------------------- Storage helpers
REAL_FS = {"ext4", "ext3", "btrfs", "xfs", "vfat", "ntfs", "ntfs3", "fuseblk", "exfat", "f2fs"}
PKG_CACHE = "/var/cache/pacman/pkg"


def mounts():
    """[(mountpoint, total, used, free)] for real filesystems, one per device. Same
    arithmetic as `df`: used excludes the root-reserved blocks, free is what a user can write."""
    seen, out = set(), []
    try:
        lines = open("/proc/mounts", encoding="utf-8").read().splitlines()
    except OSError:
        return out
    for line in lines:
        dev, mp, fs = line.split()[:3]
        if fs not in REAL_FS or dev in seen:
            continue
        seen.add(dev)
        mp = mp.replace("\\040", " ")
        try:
            st = os.statvfs(mp)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        if total:
            out.append((mp, total, (st.f_blocks - st.f_bfree) * st.f_frsize, st.f_bavail * st.f_frsize))
    return out


def short_meter(name, width=14):
    m = Meter(name)
    n = m.get_first_child()
    n.set_width_chars(width)
    n.set_max_width_chars(width)
    n.set_ellipsize(Pango.EllipsizeMode.END)
    return m


# ---------------------------------------------------------------------- Audio
class AudioBlock(Gtk.Box):
    """Device picker + volume + mute for the default sink (output) or source (input)."""

    def __init__(self, kind):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("setting")
        self.kind = kind
        self.target = "@DEFAULT_AUDIO_SINK@" if kind == "sink" else "@DEFAULT_AUDIO_SOURCE@"
        self.names, self._loading, self._touched, self._vt = [], False, 0.0, 0

        row = Gtk.Box(spacing=12)
        row.append(label("Device", "metric-name", width_chars=9))
        self.drop = Gtk.DropDown.new_from_strings([""])
        self.drop.set_hexpand(True)
        self.drop.connect("notify::selected", self._picked)
        row.append(self.drop)
        self.append(row)

        row = Gtk.Box(spacing=12)
        row.append(label("Volume", "metric-name", width_chars=9))
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        self.scale.connect("value-changed", self._vol_changed)
        row.append(self.scale)
        self.pct = label("", "metric-value", width_chars=5, xalign=1)
        row.append(self.pct)
        row.append(label("Muted", "hint"))
        self.mute = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.mute.connect("notify::active", self._mute_changed)
        row.append(self.mute)
        self.append(row)
        self.status = status_label()
        self.append(self.status)

    def refresh(self):
        """Read pactl/wpctl in a worker (~100 ms: on the GTK thread it stalled the page's fade-in
        and every 3 s poll), then fill the widgets."""
        if time.monotonic() - self._touched < 1.5:      # do not fight the user's own drag
            return
        if getattr(self, "_reading", False):
            return
        self._reading = True
        in_thread(self._read, self._fill)

    def _read(self):                                    # worker thread: never raises
        rc, out, _ = run(["pactl", "-f", "json", "list", self.kind + "s"], 5)
        try:
            devs = [d for d in json.loads(out) if not d["name"].endswith(".monitor")]
        except (ValueError, KeyError, TypeError):
            devs = []
        default = run(["pactl", "get-default-" + self.kind], 5)[1].strip()
        _rc, vol, _ = run(["wpctl", "get-volume", self.target], 5)
        return devs, default, vol

    def _fill(self, res):
        self._reading = False
        if time.monotonic() - self._touched < 1.5:      # dragged while it was reading
            return
        devs, default, vol = res
        m = re.search(r"([\d.]+)", vol)
        self._loading = True
        try:
            self.names = [d["name"] for d in devs]
            shown = [d.get("description") or d["name"] for d in devs]
            if shown != getattr(self, "_shown", None):   # a new model only when the list changed
                self._shown = shown
                self.drop.set_model(Gtk.StringList.new(shown))
            if default in self.names:
                self.drop.set_selected(self.names.index(default))
            self.scale.set_value(min(100, float(m.group(1)) * 100) if m else 0)
            self.pct.set_text(f"{float(m.group(1)) * 100:.0f}%" if m else "—")
            self.mute.set_active("MUTED" in vol)
            for w in (self.drop, self.scale, self.mute):
                w.set_sensitive(bool(devs))
            say(self.status, "" if devs else f"no {self.kind} devices found")
        finally:
            self._loading = False

    def _bg(self, cmd):
        self._touched = time.monotonic()
        threading.Thread(target=run, args=(cmd, 10), daemon=True).start()

    def _picked(self, *_):
        if self._loading:
            return
        i = self.drop.get_selected()
        if 0 <= i < len(self.names):
            self._bg(["pactl", "set-default-" + self.kind, self.names[i]])
            GLib.timeout_add(700, lambda: (self.refresh(), False)[-1])

    def _vol_changed(self, sc):
        self.pct.set_text(f"{sc.get_value():.0f}%")
        if self._loading:
            return
        self._touched = time.monotonic()
        if self._vt:
            GLib.source_remove(self._vt)
        self._vt = GLib.timeout_add(120, self._commit_vol)

    def _commit_vol(self):
        self._vt = 0
        self._bg(["wpctl", "set-volume", self.target, f"{self.scale.get_value():.0f}%"])
        return False

    def _mute_changed(self, *_):
        if not self._loading:
            self._bg(["wpctl", "set-mute", self.target, "1" if self.mute.get_active() else "0"])


class AudioPage(MappedPoll, Gtk.ScrolledWindow):
    every = 3000

    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = _page_box()
        box.append(_title("Sound"))
        box.append(_section("Output"))
        self.out = AudioBlock("sink")
        box.append(self.out)
        box.append(_section("Input"))
        self.inp = AudioBlock("source")
        box.append(self.inp)
        box.append(_section("EasyEffects"))
        c = card()
        row = Gtk.Box(spacing=10)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(label("Effects engine", "setting-label"))
        self.ee = label("", "hint", wrap=True)
        text.append(self.ee)
        row.append(text)
        b = Gtk.Button(label="Open EasyEffects", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda _b: subprocess.Popen(
            ["easyeffects"], start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        row.append(b)
        c.append(row)
        box.append(c)
        self.set_child(box)
        self._poll_init()

    def refresh(self):
        self.out.refresh()
        self.inp.refresh()
        in_thread(lambda: run(["pgrep", "-x", "easyeffects"], 3)[0] == 0, self._ee_state)

    def _ee_state(self, up):
        self.ee.set_text(("Running in the background." if up else "Not running.") +
                         " No presets are saved yet — build one in the app and it will appear "
                         "in `easyeffects -p`.")


# ---------------------------------------------------------------------- Network
def nm_fields(line):
    """Split one `nmcli -t` line on unescaped colons."""
    return [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", line)]


def net_snapshot():
    """Everything the Network page shows, gathered in one worker."""
    devs = []
    for line in run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"], 8)[1].splitlines():
        f = nm_fields(line)
        if len(f) >= 4 and f[1] in ("wifi", "ethernet"):
            dev = {"dev": f[0], "type": f[1], "state": f[2], "conn": f[3]}
            show = run(["nmcli", "-t", "-f", "IP4.ADDRESS,IP4.GATEWAY,IP4.DNS", "dev", "show", f[0]], 8)[1]
            for sl in show.splitlines():
                k, _, v = sl.partition(":")
                k = re.sub(r"\[\d+\]$", "", k)
                if v and k not in dev:
                    dev[k] = v
            devs.append(dev)
    wifi = {}
    for line in run(["nmcli", "-t", "-f", "IN-USE,SIGNAL,SSID,RATE,SECURITY", "dev", "wifi", "list",
                     "--rescan", "no"], 8)[1].splitlines():
        f = nm_fields(line)
        if len(f) >= 5 and f[0].strip() == "*":
            wifi = {"signal": f[1], "ssid": f[2], "rate": f[3], "sec": f[4]}
            break
    radio = run(["nmcli", "radio", "wifi"], 5)[1].strip()
    route = run(["ip", "-4", "route", "show", "default"], 5)[1].splitlines()
    return {"devs": devs, "wifi": wifi, "radio": radio, "route": route[0] if route else ""}


class NetworkPage(MappedPoll, Gtk.ScrolledWindow):
    every = 5000

    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = _page_box()
        box.append(_title("Network"))
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(self.body)

        box.append(_section("Open"))
        c = card()
        row = Gtk.Box(spacing=10)
        for text, cmd in (("Wi-Fi panel", [LAUNCH, "wifi"]), ("Bluetooth panel", [LAUNCH, "bt"]),
                          ("Connection editor", ["nm-connection-editor"])):
            if cmd[0] != LAUNCH and not shutil.which(cmd[0]):
                continue
            b = Gtk.Button(label=text)
            b.connect("clicked", lambda _b, c=cmd: subprocess.Popen(
                c, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            row.append(b)
        c.append(row)
        box.append(c)
        self.set_child(box)
        self._last, self._busy = None, False
        self._poll_init()

    def refresh(self):
        if self._busy:
            return
        self._busy = True
        in_thread(net_snapshot, self._show)

    def _show(self, snap):
        self._busy = False
        if snap == self._last:
            return
        self._last = snap
        clear(self.body)
        self.body.append(_section("Wi-Fi radio"))
        c = card()
        row = Gtk.Box(spacing=10)
        row.append(label("Wi-Fi", "setting-label", hexpand=True))
        sw = Gtk.Switch(valign=Gtk.Align.CENTER, active=snap["radio"] == "enabled")
        sw.connect("notify::active", lambda s, *_: in_thread(
            lambda: run(["nmcli", "radio", "wifi", "on" if s.get_active() else "off"], 10),
            lambda _r: self.refresh()))
        row.append(sw)
        c.append(row)
        self.body.append(c)

        if not snap["devs"]:
            self.body.append(label("NetworkManager reports no Wi-Fi or Ethernet devices.", "hint"))
        for d in snap["devs"]:
            kind = "Wi-Fi" if d["type"] == "wifi" else "Ethernet"
            self.body.append(_section(f"{kind} · {d['dev']}"))
            c = card()
            if d["state"] == "connected":
                kv(c, "Connection", d["conn"])
                if d["type"] == "wifi" and snap["wifi"]:
                    w = snap["wifi"]
                    kv(c, "Signal", f"{w['signal']}%  ·  {w['rate']}  ·  {w['sec'] or 'open'}")
                kv(c, "Address", d.get("IP4.ADDRESS", "—"))
                kv(c, "Gateway", d.get("IP4.GATEWAY", "—"))
                kv(c, "DNS", d.get("IP4.DNS", "—"))
            else:
                why = {"unavailable": "no cable" if d["type"] == "ethernet" else "radio off",
                       "disconnected": "not connected"}.get(d["state"])
                kv(c, "State", f"{d['state']} ({why})" if why else d["state"])
            self.body.append(c)
        if snap["route"]:
            self.body.append(_section("Default route"))
            c = card()
            kv(c, "Route", snap["route"])
            self.body.append(c)


# ---------------------------------------------------------------------- Updates
# Packages where a bad update is a boot / graphics / login problem, not an app glitch.
SENSITIVE = re.compile(r"^(linux($|-)|nvidia|egl-wayland|dkms$|systemd($|-)|glibc$|grub$|"
                       r"mkinitcpio|efibootmgr|pacman$|mesa$|hyprland$|xorg-xwayland$)")


def parse_pkgs(text):
    out = []
    for line in text.splitlines():
        p = line.split()
        if len(p) >= 4 and p[2] == "->":
            out.append((p[0], p[1], p[3]))
    return out


def fetch_updates():
    rc, out, err = run(["checkupdates"], 240)
    error = None
    if rc not in (0, 2):
        error = (err.strip().splitlines() or ["checkupdates failed"])[-1]
    aur = parse_pkgs(run(["paru", "-Qua"], 180)[1])
    return {"official": parse_pkgs(out), "aur": aur, "error": error, "at": time.strftime("%H:%M")}


class UpdatesPage(MappedPoll, Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.data, self._busy, self._loaded = None, False, 0.0
        box = _page_box()
        box.append(_title("Updates"))

        banner = label(
            "Arch does not support partial upgrades. Updating one package is safe only when "
            "nothing else it depends on is also pending — otherwise libraries can end up "
            "mismatched. When in doubt, use Update everything.", "banner", wrap=True)
        box.append(banner)

        top = Gtk.Box(spacing=10, margin_top=6)
        self.summary = label("checking…", "setting-label", hexpand=True)
        top.append(self.summary)
        self.refresh_btn = Gtk.Button(label="Refresh")
        self.refresh_btn.connect("clicked", lambda _b: self.refresh(force=True))
        top.append(self.refresh_btn)
        self.all_btn = Gtk.Button(label="Update everything…")
        self.all_btn.add_css_class("primary")
        self.all_btn.set_sensitive(False)
        self.all_btn.connect("clicked", lambda _b: self.update_all())
        top.append(self.all_btn)
        box.append(top)
        self.note = status_label()
        box.append(self.note)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.list)
        self.set_child(box)
        self._poll_init()

    def refresh(self, force=False):
        # opening the page re-checks at most every 10 minutes: checkupdates syncs a copy of
        # the package databases, so it is not free
        if self._busy or (not force and self.data and time.monotonic() - self._loaded < 600):
            return
        self._busy = True
        self.refresh_btn.set_sensitive(False)
        self.summary.set_text("checking for updates…")
        in_thread(fetch_updates, self._got)

    def _got(self, data):
        self._busy = False
        self._loaded = time.monotonic()
        self.data = data
        self.refresh_btn.set_sensitive(True)
        clear(self.list)
        say(self.note, ("✗ " + data["error"]) if data["error"] else "", "err")
        off, aur = data["official"], data["aur"]
        n = len(off) + len(aur)
        self.all_btn.set_sensitive(n > 0)
        self.summary.set_text(("System is up to date" if not n else
                               f"{len(off)} official · {len(aur)} AUR pending") +
                              f"  ·  checked {data['at']}")
        pkgs = [(p, o, nw, False) for p, o, nw in off] + [(p, o, nw, True) for p, o, nw in aur]
        pkgs.sort(key=lambda t: (not SENSITIVE.match(t[0]), t[3], t[0]))
        c = card()
        for name, old, new, is_aur in pkgs:
            c.append(self._row(name, old, new, is_aur))
        if pkgs:
            self.list.append(c)

    def _row(self, name, old, new, is_aur):
        row = Gtk.Box(spacing=10)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        head = Gtk.Box(spacing=8)
        head.append(label(name, "setting-label"))
        if is_aur:
            head.append(label("AUR", "tag"))
        if SENSITIVE.match(name):
            head.append(label("⚠ boot / driver", "status err"))
        left.append(head)
        left.append(label(f"{old}  →  {new}", "hint", ellipsize=Pango.EllipsizeMode.END))
        row.append(left)
        b = Gtk.Button(label="Update", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda _b: self.update_one(name, is_aur))
        row.append(b)
        return row

    # -- doing the update ----------------------------------------------------
    def _after(self):
        subprocess.run(["pkill", "-RTMIN+8", "-x", "waybar"])     # same signal updates-run.sh sends
        self.refresh(force=True)

    def update_one(self, name, is_aur):
        extra = ""
        if SENSITIVE.match(name):
            extra = ("\n\n⚠ This package is part of the boot, graphics or login path. Take a "
                     "snapshot first (Snapshots page) and expect to reboot afterwards.")
        confirm(self, f"Update {name}?",
                "This runs in a terminal and asks for your password. It updates only this "
                "package (plus whatever it newly requires) against the package database "
                "already on disk — if pacman answers 'target not found' or a 404, that database "
                "is older than the list shown here, so use Update everything instead." + extra,
                ["Cancel", "Update"],
                lambda _i: in_terminal(
                    ("paru -S " if is_aur else "sudo pacman -S ") + shlex.quote(name), self._after))

    def update_all(self):
        d = self.data or {}
        risky = [p for p, *_ in d.get("official", []) + d.get("aur", []) if SENSITIVE.match(p)]
        detail = ("Runs `paru -Syu` in a terminal: refreshes the package databases, then "
                  f"upgrades all {len(d.get('official', []))} official and {len(d.get('aur', []))} "
                  "AUR packages.")
        if risky:
            detail += "\n\n⚠ Includes boot / driver packages: " + ", ".join(risky[:8]) + \
                      (" …" if len(risky) > 8 else "") + ". Reboot afterwards."
        detail += ("\n\nA snapshot first lets you roll back from a TTY if the update breaks "
                   "something (`sudo timeshift --restore`).")

        def pick(i):
            if i == 2:
                script = ('sudo timeshift --create --comments "Before update $(date +%F)" '
                          '--scripted && paru -Syu')
            else:
                script = "paru -Syu"
            in_terminal(script, self._after)

        confirm(self, "Update the whole system?", detail,
                ["Cancel", "Update only", "Snapshot, then update"], pick)


# ---------------------------------------------------------------------- Snapshots
SNAP_DIR = "/timeshift/snapshots"


def read_snapshots():
    """[(name, created_epoch, comments, tags, files)] newest first, from Timeshift's own
    info.json files (world-readable, so no password just to look)."""
    out = []
    try:
        names = os.listdir(SNAP_DIR)
    except OSError:
        return None
    for n in names:
        try:
            with open(os.path.join(SNAP_DIR, n, "info.json"), encoding="utf-8") as fh:
                j = json.load(fh)
            out.append((n, int(j.get("created", 0)), j.get("comments", ""), j.get("tags", ""),
                        j.get("file_count", "")))
        except (OSError, ValueError):
            out.append((n, 0, "", "", ""))
    out.sort(key=lambda t: t[0], reverse=True)
    return out


def ago(epoch):
    d = time.time() - epoch
    for span, unit in ((86400 * 30, "month"), (86400 * 7, "week"), (86400, "day"), (3600, "hour"),
                       (60, "minute")):
        if d >= span:
            n = int(d // span)
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "just now"


class SnapshotsPage(MappedPoll, Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._creating = False
        box = _page_box()
        box.append(_title("Snapshots"))

        box.append(_section("New snapshot"))
        c = card()
        row = Gtk.Box(spacing=10)
        self.comment = Gtk.Entry(hexpand=True, placeholder_text="Comment — what are you about to do?")
        row.append(self.comment)
        self.create_btn = Gtk.Button(label="Create snapshot now")
        self.create_btn.add_css_class("primary")
        self.create_btn.connect("clicked", lambda _b: self.create())
        row.append(self.create_btn)
        c.append(row)
        self.status = status_label()
        c.append(self.status)
        c.append(label("Copies the system (/) with Timeshift; it asks for your password. Your "
                       "home folder is excluded, and the snapshot lives on the same disk — it "
                       "protects against a bad change, not a dead disk. The first snapshot is a "
                       "full copy; later ones only add what changed.", "hint", wrap=True))
        box.append(c)

        box.append(_section("Existing snapshots"))
        self.head = label("", "hint")
        box.append(self.head)
        self.listbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.listbox)
        box.append(label("Restore is deliberately not a button here: it rewrites / and reboots. "
                         "Do it from a TTY with `sudo timeshift --restore`.", "hint", wrap=True,
                         margin_top=8))
        self.set_child(box)
        self._poll_init()

    def refresh(self):
        clear(self.listbox)
        snaps = read_snapshots()
        st = os.statvfs("/")
        free = size(st.f_bavail * st.f_frsize)
        if snaps is None:
            self.head.set_text(f"{SNAP_DIR} is not readable — is Timeshift set up?")
            return
        self.head.set_text(f"{len(snaps)} snapshot{'s' if len(snaps) != 1 else ''}  ·  / has {free} free")
        if not snaps:
            return
        c = card()
        for name, created, comment, tags, files in snaps:
            row = Gtk.Box(spacing=10)
            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
            head = Gtk.Box(spacing=8)
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(created)) if created else name
            head.append(label(when, "setting-label"))
            if created:
                head.append(label(ago(created), "hint"))
            if tags:
                head.append(label(tags, "tag"))
            left.append(head)
            detail = comment or "no comment"
            if files:
                detail += f"  ·  {int(files):,} files" if str(files).isdigit() else ""
            left.append(label(detail, "hint", ellipsize=Pango.EllipsizeMode.END))
            row.append(left)
            b = Gtk.Button(label="Delete", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, n=name, w=when, cm=comment: self.delete(n, w, cm))
            row.append(b)
            c.append(row)
        self.listbox.append(c)

    # -- create --------------------------------------------------------------
    def create(self):
        if self._creating:
            return
        self._creating = True
        self.create_btn.set_sensitive(False)
        comment = self.comment.get_text().strip() or f"Manual snapshot {time.strftime('%Y-%m-%d')}"
        say(self.status, "waiting for authentication…")
        threading.Thread(target=self._create_worker, args=(comment,), daemon=True).start()

    def _create_worker(self, comment):
        t0, last_ui, tail = time.monotonic(), 0.0, ""
        try:
            p = subprocess.Popen(["pkexec", "timeshift", "--create", "--comments", comment,
                                  "--scripted"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, errors="replace")
            for line in p.stdout:
                line = line.strip()
                if line:
                    tail = line
                now = time.monotonic()
                if now - last_ui > 0.5:          # rsync prints a line per file: do not flood the UI
                    last_ui = now
                    msg = f"creating… {int(now - t0)} s · {tail[:80]}"
                    GLib.idle_add(lambda m=msg: (say(self.status, m), False)[-1])
            rc = p.wait()
        except OSError as e:
            rc, tail = -1, str(e)
        GLib.idle_add(self._created, rc, tail, int(time.monotonic() - t0))

    def _created(self, rc, tail, secs):
        self._creating = False
        self.create_btn.set_sensitive(True)
        if rc == 0:
            say(self.status, f"✓ snapshot created in {secs} s", "ok")
            self.comment.set_text("")
        elif rc in (126, 127):
            say(self.status, "authentication cancelled")
        else:
            say(self.status, f"✗ {tail or 'timeshift failed'}", "err")
        self.refresh()
        return False

    # -- delete --------------------------------------------------------------
    def delete(self, name, when, comment):
        confirm(self, "Delete this snapshot?",
                f"{when}\n{comment or 'no comment'}\n\nThe snapshot is removed for good and can "
                "no longer be restored. You will be asked for your password.",
                ["Cancel", "Delete"], lambda _i: self._do_delete(name))

    def _do_delete(self, name):
        say(self.status, "deleting — waiting for authentication…")
        in_thread(lambda: run(["pkexec", "timeshift", "--delete", "--snapshot", name, "--scripted"],
                              600), self._deleted)

    def _deleted(self, res):
        rc, out, err = res
        if rc == 0:
            say(self.status, "✓ snapshot deleted", "ok")
        elif rc in (126, 127):
            say(self.status, "authentication cancelled")
        else:
            say(self.status, "✗ " + ((err or out).strip().splitlines() or ["failed"])[-1], "err")
        self.refresh()
