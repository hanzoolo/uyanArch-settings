"""System › About this computer, and the hand-built parts of System › Date & time (2026-12-13).

About is read-only: DMI, /proc, lspci, lsblk, /proc/driver/nvidia/version (not nvidia-smi, which
can wake the NVIDIA card) and `hyprctl version -j`, read in a worker each time the page is shown.
Nothing under /boot is read. "Copy all" puts the same text on the clipboard (wl-copy) for a bug
report.

Date & time's rows (NTP, clock format) are ordinary schema Settings; this file adds its header (a
live clock, the hardware-clock fact) and the time zone picker, a searchable DropDown over
`timedatectl list-timezones` that sets the zone with `timedatectl set-timezone` (polkit asks for the
password through the polkit-gnome agent)."""

import json
import os
import platform
import re
import subprocess
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from pages_extra import _page_box, _section, _title  # noqa: E402
from pages_more import card, clear, in_thread, kv, label, run, say, status_label  # noqa: E402

DMI = "/sys/class/dmi/id"
NV_VERSION = "/proc/driver/nvidia/version"


# ---------------------------------------------------------------------- facts (no GTK)
def _cat(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def cpu_info(cpuinfo_text):
    """-> (model, threads, cores) from /proc/cpuinfo text."""
    model = next((ln.split(":", 1)[1].strip() for ln in cpuinfo_text.splitlines()
                  if ln.startswith("model name")), "")
    threads = sum(1 for ln in cpuinfo_text.splitlines() if ln.startswith("processor"))
    cores = {}
    phys = None
    for ln in cpuinfo_text.splitlines():
        if ln.startswith("physical id"):
            phys = ln.split(":", 1)[1].strip()
        elif ln.startswith("cpu cores"):
            cores[phys] = int(ln.split(":", 1)[1])
    return re.sub(r"\s+", " ", model), threads, sum(cores.values()) or threads


def gpus(lspci_mm):
    """-> ['NVIDIA Corporation TU117M [GeForce GTX 1650 Mobile / Max-Q]', …] from `lspci -mm`."""
    out = []
    for ln in lspci_mm.splitlines():
        f = re.findall(r'"([^"]*)"', ln)
        if len(f) >= 3 and re.search(r"VGA|3D|Display", f[0]):
            out.append(f"{f[1]} {f[2]}".replace(" Corporation", ""))
    return out


def nvidia_driver(text):
    m = re.search(r"Module\s+for\s+\S+\s+([\d.]+)|Kernel Module\s+([\d.]+)", text)
    return (m.group(1) or m.group(2)) if m else ""


def disks(lsblk_json):
    """-> [(name, size, model, transport, [(part, size, fstype, mounts)])] from lsblk -J."""
    try:
        devs = json.loads(lsblk_json).get("blockdevices", [])
    except ValueError:
        return []
    out = []
    for d in devs:
        if d.get("type") != "disk":
            continue
        parts = [(c.get("name"), c.get("size"), c.get("fstype") or "",
                  [m for m in (c.get("mountpoints") or []) if m])
                 for c in d.get("children") or []]
        out.append((d.get("name"), d.get("size"), (d.get("model") or "").strip(),
                    (d.get("tran") or "").upper(), parts))
    return out


def mem_total():
    m = re.search(r"MemTotal:\s+(\d+)", _cat("/proc/meminfo"))
    return f"{int(m.group(1)) / 1024 / 1024:.1f} GiB" if m else "?"


def os_name():
    m = re.search(r'^PRETTY_NAME="?([^"\n]*)', _cat("/etc/os-release"), re.M)
    return m.group(1) if m else "Linux"


def hyprland_version():
    rc, out, _e = run(["hyprctl", "version", "-j"], 5)
    try:
        d = json.loads(out) if rc == 0 else {}
    except ValueError:
        d = {}
    return d.get("version") or (d.get("tag") or "").lstrip("v") or "?"


def about():
    """Worker thread: [(section, [(key, value)])] — everything the About page shows."""
    import pages_home as PH
    model, threads, cores = cpu_info(_cat("/proc/cpuinfo"))
    gpu_list = gpus(run(["lspci", "-mm"], 10)[1])
    drv = nvidia_driver(_cat(NV_VERSION))
    vendor, product = _cat(f"{DMI}/sys_vendor"), _cat(f"{DMI}/product_name")
    out = [("Device", [("Model", f"{vendor} {product}".strip() or "?"),
                       ("Name", platform.node()),
                       ("Firmware", f"{_cat(f'{DMI}/bios_vendor')} {_cat(f'{DMI}/bios_version')}".strip()
                        or "?"),
                       ("Boot mode", "UEFI" if os.path.isdir("/sys/firmware/efi") else "BIOS (legacy)")]),
           ("Processor & graphics", [("CPU", model or "?"),
                                     ("Cores", f"{cores} cores, {threads} threads")]
            + [("GPU", g) for g in gpu_list]
            + ([("NVIDIA driver", drv)] if drv else [])),
           ("Memory & storage", [("Memory", mem_total())])]
    for name, size, mdl, tran, parts in disks(run(["lsblk", "-J", "-o",
                                                   "NAME,SIZE,MODEL,TYPE,TRAN,FSTYPE,MOUNTPOINTS"],
                                                  10)[1]):
        out[-1][1].append((f"Disk {name}", " · ".join(x for x in (mdl, size, tran) if x)))
        for p, psize, fs, mounts in parts:
            where = ", ".join(mounts) or "not mounted"
            out[-1][1].append((f"  {p}", f"{psize} {fs} → {where}".replace("  ", " ")))
    out.append(("Software", [("System", os_name()), ("Kernel", platform.release()),
                             ("Hyprland", hyprland_version()),
                             ("Look", PH._look()), ("Uptime", PH._uptime())]))
    return out


def about_text(data):
    lines = []
    for sec, rows in data:
        lines.append(f"## {sec}")
        lines += [f"{k.strip()}: {v}" for k, v in rows]
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def timezones():
    rc, out, _e = run(["timedatectl", "list-timezones"], 10)
    return [z for z in out.split() if z] if rc == 0 else []


def time_status():
    """-> {Timezone, NTP, NTPSynchronized, LocalRTC} from `timedatectl show`."""
    rc, out, _e = run(["timedatectl", "show"], 5)
    d = {}
    for ln in out.splitlines() if rc == 0 else []:
        k, _, v = ln.partition("=")
        d[k] = v
    return d


# ---------------------------------------------------------------------- About page
class AboutPage(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = _page_box()
        box.append(_title("About this computer"))
        bar = Gtk.Box(spacing=10)
        self.copy_btn = Gtk.Button(label="Copy all")
        self.copy_btn.set_tooltip_text("copy everything below as text (for a bug report)")
        self.copy_btn.connect("clicked", lambda _b: self._copy())
        bar.append(self.copy_btn)
        self.status = status_label()
        bar.append(self.status)
        box.append(bar)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(self.body)
        self.data = []
        self.set_child(box)
        self.connect("map", lambda *_: self.refresh())

    def refresh(self):
        in_thread(about, self._show)

    def _show(self, data):
        self.data = data
        clear(self.body)
        for sec, rows in data:
            self.body.append(_section(sec))
            c = card()
            for k, v in rows:
                kv(c, k, v)
            self.body.append(c)

    def _copy(self):
        text = about_text(self.data)
        try:
            subprocess.run(["wl-copy"], input=text, text=True, timeout=5, check=True)
            say(self.status, "✓ copied", "ok")
        except (OSError, subprocess.SubprocessError) as e:
            say(self.status, f"✗ {e}", "err")


# ---------------------------------------------------------------------- Date & time parts
class DateTimeHeader(Gtk.Box):
    """The page header: the time now (12-hour, ticks while shown) and the hardware-clock fact."""

    def __init__(self, _page=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("setting")
        self.now = label("", "home-name")
        self.date = label("", "hint")
        self.rtc = label("", "hint", wrap=True)
        for w in (self.now, self.date, self.rtc):
            self.append(w)
        self._timer = 0
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    def _start(self):
        self._tick()
        if not self._timer:
            self._timer = GLib.timeout_add(1000, self._tick)
        in_thread(time_status, self._status)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self):
        self.now.set_text(time.strftime("%-I:%M:%S %p"))
        self.date.set_text(time.strftime("%A, %-d %B %Y  ·  %Z (UTC%z)"))
        return True

    def _status(self, st):
        if not st:
            self.rtc.set_text("timedatectl did not answer")
            return
        local = st.get("LocalRTC") == "yes"
        sync = "synchronised" if st.get("NTPSynchronized") == "yes" else "not synchronised yet"
        self.rtc.set_text(
            f"Network time: {sync}.  Hardware clock keeps {'local time' if local else 'UTC'} "
            "— left as it is on purpose: on a dual boot, changing it shifts Windows' clock.")

    def reload(self):
        in_thread(time_status, self._status)


class TimezonePicker(Gtk.Box):
    """A searchable list of every zone; picking one runs `timedatectl set-timezone` (polkit)."""

    def __init__(self, _page=None, run_set=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add_css_class("setting")
        self.run_set = run_set or (lambda z: run(["timedatectl", "set-timezone", z], 120))
        top = Gtk.Box(spacing=12)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(label("Time zone", "setting-label"))
        text.append(label("type in the list to search (e.g. Manila); changing it asks for your "
                          "password", "hint", wrap=True))
        top.append(text)
        self.zones = []
        self.model = Gtk.StringList()
        expr = Gtk.PropertyExpression.new(Gtk.StringObject, None, "string")
        self.drop = Gtk.DropDown(model=self.model, expression=expr, enable_search=True,
                                 valign=Gtk.Align.CENTER)
        self.drop.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
        self._loading = True
        self.drop.connect("notify::selected", lambda *_: self._picked())
        top.append(self.drop)
        self.append(top)
        self.status = status_label()
        self.append(self.status)
        self.reload()

    def reload(self):
        in_thread(lambda: (timezones(), time_status().get("Timezone", "")), self._fill)

    def _fill(self, res):
        zones, cur = res
        self._loading = True
        self.zones = zones
        self.model.splice(0, self.model.get_n_items(), zones)
        if cur in zones:
            self.drop.set_selected(zones.index(cur))
        self.drop.set_sensitive(bool(zones))
        if not zones:
            say(self.status, "unavailable: timedatectl list-timezones failed", "err")
        self.current = cur
        self._loading = False

    def _picked(self):
        if self._loading:
            return
        i = self.drop.get_selected()
        if not (0 <= i < len(self.zones)) or self.zones[i] == self.current:
            return
        zone = self.zones[i]
        say(self.status, f"setting {zone}… (approve the password prompt)")
        self.drop.set_sensitive(False)

        def done(res):
            rc, _o, err = res
            self.drop.set_sensitive(True)
            if rc == 0:
                self.current = zone
                # glibc keeps the zone it loaded; re-read /etc/localtime (TZ is unset) so the
                # clock header above, which ticks every second, shows the new zone at once
                time.tzset()
                say(self.status, f"✓ time zone is now {zone}", "ok")
            else:
                say(self.status, f"✗ {err.strip() or 'not changed'}", "err")
                self.reload()
        in_thread(lambda: self.run_set(zone), done)
