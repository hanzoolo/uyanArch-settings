"""Live system readings for the Performance and Fan pages. No GTK in here.

Cheap /proc and /sys reads are done inline; nvidia-smi and `nbfc status` are slow
and are meant to be called from a worker thread. Every reader returns None (or an
empty list) instead of raising, so a missing sensor just shows as "—".
"""

import glob
import os
import re
import subprocess
import time


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


class CpuLoad:
    """Busy percentage since the previous call (first call primes and returns None)."""

    def __init__(self):
        self._last = self._times()

    @staticmethod
    def _times():
        line = (_read("/proc/stat") or "").splitlines()[:1]
        if not line:
            return None
        v = [int(x) for x in line[0].split()[1:]]
        idle = v[3] + (v[4] if len(v) > 4 else 0)
        return idle, sum(v)

    def sample(self):
        now, last = self._times(), self._last
        self._last = now
        if not now or not last or now[1] == last[1]:
            return None
        return 100.0 * (1 - (now[0] - last[0]) / (now[1] - last[1]))


def cpu_freq_ghz():
    vals = [int(x) for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq")
            if (x := _read(p))]
    return sum(vals) / len(vals) / 1e6 if vals else None


def cpu_temp_c():
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        if _read(f"{d}/name") == "coretemp":
            t = _read(f"{d}/temp1_input")
            return int(t) / 1000 if t else None
    return None


def memory():
    """{'used','total','swap_used','swap_total'} in GiB."""
    info = {}
    for line in (_read("/proc/meminfo") or "").splitlines():
        k, _, rest = line.partition(":")
        info[k] = int(rest.split()[0]) / 1048576      # kB -> GiB
    if "MemTotal" not in info:
        return None
    return {"total": info["MemTotal"], "used": info["MemTotal"] - info.get("MemAvailable", 0),
            "swap_total": info.get("SwapTotal", 0),
            "swap_used": info.get("SwapTotal", 0) - info.get("SwapFree", 0)}


def disk_root():
    st = os.statvfs("/")
    total = st.f_blocks * st.f_frsize / 2**30
    return {"total": total, "used": total - st.f_bavail * st.f_frsize / 2**30}


def gpu():
    """NVIDIA readings via nvidia-smi (slow: call from a thread)."""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,memory.used,"
             "memory.total,power.draw", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5)
        if r.returncode:
            return None
        u, t, mu, mt, pw = [x.strip() for x in r.stdout.strip().split(",")]
        num = lambda s: float(s) if re.fullmatch(r"[\d.]+", s) else None   # noqa: E731
        return {"util": num(u), "temp": num(t), "vram_used": num(mu) / 1024 if num(mu) is not None else None,
                "vram_total": num(mt) / 1024 if num(mt) is not None else None, "power": num(pw)}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def nbfc_fans():
    """[{'name','temp','current','target','auto'}] from `nbfc status` (slow)."""
    try:
        r = subprocess.run(["nbfc", "status"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return []
    fans, cur = [], None
    for line in r.stdout.splitlines():
        k, _, v = line.partition(":")
        k, v = k.strip(), v.strip()
        if k == "Fan Display Name":
            cur = {"name": v}
            fans.append(cur)
        elif cur is not None:
            key = {"Temperature": "temp", "Current Fan Speed": "current",
                   "Target Fan Speed": "target", "Auto Control Enabled": "auto"}.get(k)
            if key:
                cur[key] = (v == "true") if key == "auto" else float(v)
    return fans


def fan_mode():
    """Last mode chosen through the fan scripts (~/.cache/fanmode), or None."""
    return _read(os.path.expanduser("~/.cache/fanmode"))


def gpu_cached(max_age=15):
    """The reading Waybar's sysinfo.sh already caches -- never spawns nvidia-smi.
    {'util','temp','vram_used','vram_total','age','stale'} (VRAM in GiB), or None
    when there is no cache. `stale` = older than max_age, i.e. Waybar isn't refreshing it."""
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "waybar-gpu")
    raw = _read(path)
    if not raw:
        return None
    try:
        age = time.time() - os.stat(path).st_mtime
        parts = [x.strip() for x in raw.split(",")]
        num = lambda s: float(s) if re.fullmatch(r"[\d.]+", s) else None   # noqa: E731
        u, t, mu, mt = (num(x) for x in parts[:4])
    except (OSError, ValueError):
        return None
    return {"util": u, "temp": t, "vram_used": mu / 1024 if mu is not None else None,
            "vram_total": mt / 1024 if mt is not None else None,
            "age": age, "stale": age > max_age}


def gpu_asleep():
    """True when the NVIDIA GPU is runtime-suspended; reading sysfs doesn't wake it."""
    states = [_read(p) for p in glob.glob("/sys/bus/pci/drivers/nvidia/0000:*/power/runtime_status")]
    return any(s == "suspended" for s in states)


def net_iface():
    """The interface holding the default route, or None when offline."""
    for line in (_read("/proc/net/route") or "").splitlines()[1:]:
        f = line.split()
        if len(f) > 1 and f[1] == "00000000":
            return f[0]
    return None


class NetRates:
    """(iface, down, up) in bytes/s since the previous call; rates are None on the
    first call and after the default route moves to another interface."""

    def __init__(self):
        self._last = None

    def sample(self):
        iface = net_iface()
        if not iface:
            self._last = None
            return None, None, None
        rx = _read(f"/sys/class/net/{iface}/statistics/rx_bytes")
        tx = _read(f"/sys/class/net/{iface}/statistics/tx_bytes")
        if rx is None or tx is None:
            return iface, None, None
        now, last = (iface, int(rx), int(tx), time.monotonic()), self._last
        self._last = now
        if not last or last[0] != iface or now[3] <= last[3]:
            return iface, None, None
        dt = now[3] - last[3]
        return iface, max(0, now[1] - last[1]) / dt, max(0, now[2] - last[2]) / dt


def net_name(iface):
    """The connection's name via nmcli, or None (slow: call from a thread)."""
    try:
        r = subprocess.run(["nmcli", "-g", "GENERAL.CONNECTION", "dev", "show", iface],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip().replace("\\:", ":") or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def wifi_signal(iface):
    """Wi-Fi signal %, None on a wired link. /proc/net/wireless reports quality out of 70."""
    for line in (_read("/proc/net/wireless") or "").splitlines()[2:]:
        f = line.split()
        if f and f[0].rstrip(":") == iface:
            return min(100.0, float(f[2].rstrip(".")) * 100 / 70)
    return None


def disk(path):
    """{'total','used','pct'} (GiB, %) counted the way df does: blocks reserved for
    root are in neither used nor available. None if the path can't be read."""
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    used, avail = st.f_blocks - st.f_bfree, st.f_bavail
    if not used + avail:
        return None
    return {"total": st.f_blocks * st.f_frsize / 2**30, "used": used * st.f_frsize / 2**30,
            "pct": 100.0 * used / (used + avail)}


def ac_online():
    """True / False from the Mains supply, None if the machine exposes none."""
    for d in glob.glob("/sys/class/power_supply/*"):
        if _read(f"{d}/type") == "Mains":
            return _read(f"{d}/online") == "1"
    return None


def power_profile():
    """The power-profiles-daemon profile, or None. Read over D-Bus: powerprofilesctl is a
    Python script, so asking it costs a whole interpreter start (~175 ms) each time."""
    try:
        from gi.repository import Gio, GLib
        reply = Gio.bus_get_sync(Gio.BusType.SYSTEM, None).call_sync(
            "net.hadess.PowerProfiles", "/net/hadess/PowerProfiles",
            "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", ("net.hadess.PowerProfiles", "ActiveProfile")),
            None, Gio.DBusCallFlags.NONE, 2000, None)
        return reply.unpack()[0] or None
    except Exception:       # no bus, no daemon, GLib.Error: same as "no reading"
        return None


def mounts():
    """Mount points of real block devices, / first."""
    out = []
    for line in (_read("/proc/mounts") or "").splitlines():
        f = line.split()
        if len(f) > 1 and f[0].startswith("/dev/") and f[1] not in out:
            out.append(f[1])
    return sorted(out, key=lambda m: (m != "/", m))
