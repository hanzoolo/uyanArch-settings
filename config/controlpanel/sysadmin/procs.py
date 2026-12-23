"""Running processes grouped into applications.

Per-app systemd scopes do not exist here: every app sits directly in
wayland-wm@hyprland.service, so cgroups cannot tell Floorp from foot. `comm` cannot either
("Isolated Web Co", "Web Content"). Attribution instead walks the process tree top-down:

  1. a process with a Hyprland window starts a group, identified by its window class, Flatpak
     id or executable;
  2. other processes inherit their parent's group, so a browser's content processes count as
     the browser. Terminals and shells do NOT pass their group on: a program started in foot
     is not foot;
  3. a process with no inherited group is identified by its own executable, through pacman
     ownership and the catalog. Interpreters and Electron are looked through to their script;
  4. what still has no identity is Unattributed. It is shown, under its own name. It is never
     guessed into an application.

Safety (is_protected) is evaluated separately from attribution and again right before any
signal: see apps/terminate.py.
"""
import json
import os
import re
import subprocess
import sys
import time

from . import packages
from ._run import env

CLK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")

# name -> why it cannot be stopped from here. Names are matched against comm (the kernel cuts
# it to 15 characters) and the executable's basename.
CRITICAL = {
    "systemd": "service manager", "(sd-pam)": "service manager", "uwsm": "starts your session",
    "hyprland": "your compositor: stopping it ends the session",
    "Hyprland": "your compositor: stopping it ends the session",
    "Xwayland": "X11 apps depend on it", "waybar": "your panel", "mako": "your notifications",
    "dbus-broker": "session message bus", "dbus-broker-launch": "session message bus",
    "dbus-daemon": "session message bus", "pipewire": "your audio stack",
    "pipewire-pulse": "your audio stack", "wireplumber": "your audio stack",
    "xdg-desktop-portal": "desktop portal", "xdg-desktop-portal-hyprland": "desktop portal",
    "xdg-desktop-portal-gtk": "desktop portal", "xdg-document-portal": "desktop portal",
    "xdg-permission-store": "desktop portal",
    "polkit-gnome-authentication-agent-1": "password prompts depend on it",
    "polkit-gnome-au": "password prompts depend on it",
    "hypridle": "your idle and lock timer", "hyprlock": "your lock screen",
    "swayosd-server": "volume and brightness display", "awww-daemon": "your wallpaper",
    "gvfsd": "file system services", "gvfsd-fuse": "file system services", "login": "your login",
    "agetty": "console login", "at-spi-bus-launcher": "accessibility bus",
    "at-spi2-registryd": "accessibility bus", "gpg-agent": "credentials", "ssh-agent": "credentials",
    "gnome-keyring-daemon": "credentials",
}
# Processes that are the caller's own window. The Applications window is its own process; the
# dashboard's APPS helper (procwatch.py) adds the dashboard's pid, its parent.
SELF_PIDS = {os.getpid()}

# Children of these belong to them; children of anything else critical are judged on their own.
_CRITICAL_INHERIT = {"waybar"}

_TERMINALS = {"foot", "footclient", "kitty", "alacritty", "wezterm-gui", "konsole", "xterm", "ghostty",
              "gnome-terminal-server", "xfce4-terminal", "tilix", "st"}
_SHELLS = {"bash", "sh", "dash", "zsh", "fish", "nu", "ksh", "tcsh"}
_INTERP = re.compile(r"^(python[\d.]*|bash|sh|dash|zsh|fish|node|nodejs|perl|ruby|lua[\d.]*|php|electron\d*)$")


class Proc:
    __slots__ = ("pid", "ppid", "comm", "state", "ticks", "start", "uid", "exe", "argv", "rss", "cgroup",
                 "kernel")


def read_proc(pid):
    """One process from /proc, or None if it is gone. Unreadable fields are None, not guessed."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            raw = f.read().decode(errors="replace")
        st = os.stat(f"/proc/{pid}")
    except OSError:
        return None
    # comm can contain spaces and parentheses: it ends at the LAST ')'.
    lp, rp = raw.index("("), raw.rindex(")")
    rest = raw[rp + 2:].split()
    p = Proc()
    p.pid, p.comm, p.state = pid, raw[lp + 1:rp], rest[0]
    p.ppid = int(rest[1])
    p.ticks = int(rest[11]) + int(rest[12])
    p.start = int(rest[19])
    p.rss = int(rest[21]) * PAGE
    p.uid = st.st_uid
    p.kernel = pid == 2 or p.ppid == 2
    try:
        p.exe = os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)")
    except OSError:
        p.exe = None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            p.argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    except OSError:
        p.argv = []
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            p.cgroup = f.read().strip().split(":", 2)[-1]
    except OSError:
        p.cgroup = ""
    return p


def table():
    res = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            p = read_proc(int(d))
            if p is not None:
                res[p.pid] = p
    return res


def windows():
    """Hyprland clients, or [] outside a session (the running view then has no window column)."""
    try:
        r = subprocess.run(["hyprctl", "clients", "-j"], capture_output=True, text=True, timeout=3, env=env())
        return [{"pid": c["pid"], "class": c.get("class") or c.get("initialClass") or "",
                 "title": c.get("title", ""), "address": c.get("address", ""),
                 "workspace": (c.get("workspace") or {}).get("name", "")}
                for c in json.loads(r.stdout) if c.get("pid", 0) > 0]
    except (OSError, ValueError, subprocess.TimeoutExpired, KeyError):
        return []


def pss_of(pid):
    """Proportional set size in bytes: shared pages divided among their users, so a group's
    sum is honest where RSS would count each shared library once per process. None when the
    kernel will not show it (another user's process)."""
    try:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            for ln in f:
                if ln.startswith("Pss:"):
                    return int(ln.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def service_unit(cgroup, uid):
    """The systemd unit that owns a process, unless it is the compositor's catch-all unit."""
    m = re.findall(r"([^/]+\.service)", cgroup or "")
    if not m:
        return None
    unit = m[-1]
    if unit.startswith(("wayland-wm@", "user@")) or unit.startswith("app-"):
        return None
    return unit


def _ancestors(pid, tab):
    seen = []
    while pid in tab and pid > 1 and pid not in seen:
        seen.append(pid)
        pid = tab[pid].ppid
    return seen


def compositor_chain(tab):
    """The compositor and everything above it. The tty1 shell that started uwsm is on this
    chain: an ordinary-looking fish whose death would end the session."""
    chain = set()
    for p in tab.values():
        if p.comm.lower() == "hyprland" and p.uid == os.getuid():
            chain.update(_ancestors(p.pid, tab))
    return chain


def is_protected(p, tab, chain=None, me=None):
    """Why this process must not be signalled, or None. Conservative by construction: anything
    that cannot be established as safe is protected."""
    me = os.getuid() if me is None else me
    chain = compositor_chain(tab) if chain is None else chain
    if p.pid == 1:
        return "PID 1: the init system"
    if p.kernel:
        return "kernel thread"
    if p.uid != me:
        return "belongs to another user or the system"
    if p.pid in chain:
        return "your session runs under this process"
    if p.pid in SELF_PIDS:
        return "this window"
    name = os.path.basename(p.exe) if p.exe else ""
    for n in (p.comm, name):
        if n in CRITICAL:
            return CRITICAL[n]
    unit = service_unit(p.cgroup, p.uid)
    if unit:
        return f"managed by the systemd unit {unit}; use systemctl --user"
    return None


def script_of(p):
    """The script an interpreter is running, or None."""
    if not p.exe or not _INTERP.match(os.path.basename(p.exe)) or len(p.argv) < 2:
        return None
    for a in p.argv[1:]:
        if a in ("-m", "-c", "-e"):
            return None
        if a.startswith("-"):
            continue
        if not os.path.isabs(a):
            try:
                a = os.path.join(os.readlink(f"/proc/{p.pid}/cwd"), a)
            except OSError:
                return None
        return os.path.realpath(a) if os.path.exists(a) else None
    return None


def _flatpak_id(p):
    try:
        with open(f"/proc/{p.pid}/root/.flatpak-info") as f:
            m = re.search(r"^name=(\S+)", f.read(), re.M)
            return m.group(1) if m else None
    except OSError:
        return None


def _appimage_path(p):
    if not (p.exe or "").startswith("/tmp/.mount_"):
        return None
    try:
        with open(f"/proc/{p.pid}/environ", "rb") as f:
            for kv in f.read().split(b"\0"):
                if kv.startswith(b"APPIMAGE="):
                    return os.path.realpath(kv[9:].decode(errors="replace"))
    except OSError:
        pass
    return None


class Resolver:
    """process -> catalog record, from evidence only."""

    def __init__(self, cat):
        self.cat = cat

    def _by_path(self, path):
        if not path:
            return None
        for prefix, rid in self.cat.prefixes:
            if path == prefix or path.startswith(prefix + "/"):
                return rid
        return None

    def own(self, p, script=None):
        """(record id or None, how it was established)."""
        if p.uid == os.getuid():
            fid = _flatpak_id(p)
            if fid:
                rid = f"flatpak:{fid}"
                return (rid, "Flatpak sandbox id") if rid in self.cat.by_id else (None, "")
            ai = _appimage_path(p)
            if ai and f"appimage:{ai}" in self.cat.by_id:
                return f"appimage:{ai}", "APPIMAGE variable"
        target = script if script else p.exe
        rid = self._by_path(target)
        if rid:
            return rid, "install location"
        if target:
            pkg = packages.owners([target], check=False).get(target.rstrip("/"))
            if pkg and f"pacman:{pkg}" in self.cat.by_id:
                return f"pacman:{pkg}", f"pacman owns {target}"
        return None, ""

    def window(self, p, cls, script=None):
        by_class = self.cat.by_class.get(cls.lower()) or self.cat.by_stem.get(cls.lower())
        if by_class:
            return by_class, "window class"
        rid, how = self.own(p, script)
        if rid and self.cat.by_id[rid]["kind"] != "system":
            return rid, how
        return None, ""


class _Group:
    def __init__(self, key, name, state):
        self.key, self.name, self.state = key, name, state
        self.id, self.icon, self.why = None, None, ""
        self.procs, self.windows, self.protected = [], [], None
        self.terminal = False


def _label(p, script):
    if script:
        return os.path.basename(script)
    return os.path.basename(p.exe) if p.exe else p.comm


def attribute(tab, wins, cat, me=None):
    """Assign every non-kernel process to exactly one group. Returns {key: _Group}."""
    me = os.getuid() if me is None else me
    res = Resolver(cat)
    chain = compositor_chain(tab)
    kids = {}
    for p in tab.values():
        kids.setdefault(p.ppid, []).append(p.pid)
    by_pid = {}
    for w in wins:
        by_pid.setdefault(w["pid"], []).append(w)
    groups, of_pid = {}, {}

    def group(key, name, state):
        return groups.setdefault(key, _Group(key, name, state))

    def app_group(rid, how):
        r = cat.by_id[rid]
        state = "system" if r["kind"] == "system" else "background"
        g = group(f"app:{rid}", r["name"], state)
        g.id, g.icon, g.why = rid, r["icon"], how
        return g

    def place(p, parent):
        script = script_of(p)
        base = os.path.basename(p.exe) if p.exe else p.comm
        terminal = base in _TERMINALS
        shell = base in _SHELLS and script is None
        prot = is_protected(p, tab, chain, me)

        if p.pid in by_pid and p.uid == me and (prot is None or p.pid in SELF_PIDS):
            # the caller's own window is listed as the app it is, but can never be closed
            w0 = by_pid[p.pid][0]
            rid, how = res.window(p, w0["class"], script)
            if rid:
                g = app_group(rid, how)
                g.state = "window"
            else:
                g = group(f"window:{w0['class']}", w0["title"] or w0["class"], "window")
                g.why = "has a window, but no installed package could be tied to it"
            g.windows += by_pid[p.pid]
            g.protected = g.protected or prot
            passes = not (terminal or shell)
        elif prot is not None:
            name = _label(p, script)
            inherit = parent is not None and parent.protected and parent.state == "session" and \
                parent.name in _CRITICAL_INHERIT
            if inherit:
                g = parent
            elif p.uid != me:
                g = group(f"system:{name}", name, "system")
            else:
                unit = service_unit(p.cgroup, p.uid)
                g = group(f"service:{unit}" if unit else f"session:{name}", unit or name, "session")
            g.protected = g.protected or prot
            passes = g.name in _CRITICAL_INHERIT
        elif parent is not None:
            g, passes = parent, not (terminal or shell)
        else:
            rid, how = res.own(p, script)
            if rid:
                g = app_group(rid, how)
                if g.state == "system":
                    g.protected = g.protected or "system component; stopping it may break other software"
            else:
                g = group(f"unknown:{script or p.exe or p.comm}", _label(p, script), "unattributed")
                g.why = "no package, Flatpak or known location owns it"
            passes = not (terminal or shell)
        g.terminal = g.terminal or terminal
        g.procs.append(p)
        of_pid[p.pid] = g
        for k in kids.get(p.pid, ()):
            if k in tab and not tab[k].kernel:
                place(tab[k], g if passes else None)

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 8000))
    for p in tab.values():
        if p.kernel or p.pid == 2:
            continue
        if p.ppid not in tab:                    # the roots: PID 1, and anything in another pid ns
            place(p, None)
    # bwrap's outer process runs on the host and has no sandbox id; its child does.
    for g in list(groups.values()):
        if g.state == "unattributed" or g.key.startswith("app:pacman:bubblewrap"):
            for p in list(g.procs):
                if os.path.basename(p.exe or "") == "bwrap":
                    target = next((of_pid[k] for k in kids.get(p.pid, ()) if k in of_pid
                                   and of_pid[k] is not g and of_pid[k].id), None)
                    if target:
                        g.procs.remove(p)
                        target.procs.append(p)
            if not g.procs:
                del groups[g.key]
    return groups


def _roots(procs):
    """Members whose parent is outside the group: signalling these lets the app shut down in
    its own order."""
    pids = {p.pid for p in procs}
    return [p for p in procs if p.ppid not in pids]


class Sampler:
    """CPU needs two readings; this keeps the previous one. cpu is percent of ONE core, so a
    busy 4-thread app can read 400. A process seen for the first time counts from its start
    only if it began inside this interval; otherwise it is left out of this one reading."""

    PSS_EVERY = 3                                # smaps_rollup walks page tables: not every tick

    def __init__(self):
        self.prev, self.at = {}, None
        self.pss, self.tick = {}, 0

    def sample(self, cat, tab=None, wins=None, pss=True):
        tab = table() if tab is None else tab
        wins = windows() if wins is None else wins
        packages.index()                         # validate the owner cache once per sample
        now = time.monotonic()
        dt = now - self.at if self.at else None
        groups = attribute(tab, wins, cat)
        cur, out = {}, []
        fresh_pss = self.tick % self.PSS_EVERY == 0
        self.tick += 1
        pss_now = {}
        for g in groups.values():
            cpu, pss_sum, pss_known, rss = 0.0, 0, 0, 0
            for p in g.procs:
                cur[(p.pid, p.start)] = p.ticks
                rss += p.rss
                if dt:
                    prev = self.prev.get((p.pid, p.start))
                    if prev is not None:
                        cpu += max(0, p.ticks - prev) / CLK / dt * 100
                if pss:
                    k = (p.pid, p.start)
                    v = pss_of(p.pid) if fresh_pss or k not in self.pss else self.pss[k]
                    pss_now[k] = v
                    if v is not None:
                        pss_sum += v
                        pss_known += 1
            n = len(g.procs)
            if pss_known == n and n:
                mem = {"value": pss_sum, "kind": "pss", "note": "proportional set size"}
            elif pss_known:
                mem = {"value": pss_sum, "kind": "partial",
                       "note": f"PSS of {pss_known} of {n} processes; the rest are not readable"}
            else:
                mem = {"value": rss, "kind": "rss",
                       "note": "RSS: PSS is not readable here, and RSS counts shared memory repeatedly"}
            out.append({"key": g.key, "id": g.id, "name": g.name, "icon": g.icon, "state": g.state,
                        "why": g.why, "cpu": cpu if dt else None, "memory": mem, "count": n,
                        "pids": sorted(p.pid for p in g.procs),
                        "targets": [(p.pid, p.start) for p in g.procs],
                        "roots": [(p.pid, p.start) for p in _roots(g.procs)],
                        "windows": g.windows, "protected": g.protected,
                        "own": all(p.uid == os.getuid() for p in g.procs), "terminal": g.terminal,
                        "exe": next((p.exe for p in g.procs if p.exe), None)})
        self.prev, self.at = cur, now
        if pss:
            self.pss = pss_now
        return sorted(out, key=lambda x: -(x["memory"]["value"] or 0))


def snapshot(interval=0.4, cat=None):
    """Grouped applications with one CPU interval. Same call as before; richer rows."""
    from .apps import catalog
    cat = cat or catalog.get()
    s = Sampler()
    s.sample(cat, pss=False)
    time.sleep(interval)
    return s.sample(cat)
