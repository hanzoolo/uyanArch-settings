"""Package facts straight from pacman. One bulk `pacman -Qi` parse (≈1100 packages) beats
a subprocess per package; `pacman -Qi` also carries Required By / Optional For, so the
reverse-dependency view needs no second tool."""
import glob
import hashlib
import json
import os
import re
import shutil
import threading
from datetime import datetime

from . import _paths
from ._run import run

# Never offered for removal. Reasons are shown in the UI; the list is deliberately
# short and obvious — pacman's own dependency check still runs underneath.
PROTECTED = {
    "base": "meta-package for the base system",
    "linux": "the running kernel", "linux-firmware": "hardware firmware",
    "systemd": "init system", "glibc": "C library (pacman HoldPkg)",
    "pacman": "the package manager (pacman HoldPkg)", "bash": "system shell scripts depend on it",
    "grub": "bootloader (CLAUDE.md §13 hard stop)", "efibootmgr": "boot entries (§13 hard stop)",
    "networkmanager": "your network stack", "hyprland": "your compositor", "uwsm": "starts your session",
    "timeshift": "your snapshot tool",
    "sudo": "administrator access", "polkit": "password prompts (pkexec) depend on it",
    "dbus": "session message bus", "dbus-broker": "session message bus",
    "pipewire": "your audio stack", "wireplumber": "your audio stack", "waybar": "your panel",
}
PROTECTED_PREFIX = (("nvidia", "NVIDIA driver (CLAUDE.md §13 hard stop)"),
                    ("linux-", "kernel / kernel modules"))

_KEYS = ("Name Version Description Architecture URL Licenses Groups Provides Depends On "
         "Optional Deps Required By Optional For Conflicts With Replaces Installed Size "
         "Packager Build Date Install Date Install Reason Install Script Validated By").split()


_UNITS = {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "TiB": 2**40}


def parse_size(s):
    """'19.53 MiB' -> bytes. pacman prints two decimals, so this is pacman's figure as
    displayed, accurate to that rounding. None when pacman printed nothing usable."""
    m = re.match(r"^([\d.]+)\s*(\S+)$", s.strip())
    return int(float(m.group(1)) * _UNITS[m.group(2)]) if m and m.group(2) in _UNITS else None


def _ts(s):
    d = parse_date(s)
    return int(d.timestamp()) if d else None


def _split(v):
    return [] if v in ("None", "") else [x for x in re.split(r"\s{2,}", v.strip()) if x]


def _parse(text):
    pkgs, cur, key = [], None, None
    for line in text.splitlines():
        if not line.strip():
            if cur:
                pkgs.append(cur)
            cur, key = None, None
            continue
        m = re.match(r"^([A-Za-z][A-Za-z ]*?)\s*:\s?(.*)$", line)
        if m and not line.startswith(" "):
            key = m.group(1)
            cur = cur if cur is not None else {}
            cur[key] = m.group(2)
        elif cur is not None and key:
            cur[key] += "  " + line.strip()      # continuation (Optional Deps etc.)
    if cur:
        pkgs.append(cur)
    out = []
    for p in pkgs:
        out.append({
            "name": p.get("Name", ""), "version": p.get("Version", ""),
            "desc": p.get("Description", ""), "url": p.get("URL", ""),
            "depends": _split(p.get("Depends On", "None")),
            "optdeps": _split(p.get("Optional Deps", "None")),
            "required_by": _split(p.get("Required By", "None")),
            "optional_for": _split(p.get("Optional For", "None")),
            "size": p.get("Installed Size", ""),
            "size_bytes": parse_size(p.get("Installed Size", "")),
            "installed": p.get("Install Date", ""),
            "installed_ts": _ts(p.get("Install Date", "")),
            "license": p.get("Licenses", ""), "arch": p.get("Architecture", ""),
            "groups": _split(p.get("Groups", "None")),
            "provides": _split(p.get("Provides", "None")),
            "explicit": p.get("Install Reason", "").startswith("Explicitly"),
        })
    return out


# ------------------------------------------------------------------ package cache
# `pacman -Qi` is the truth; this only avoids asking it again while the answer cannot have
# changed. The key is a signature of pacman's own databases, so a package change anywhere
# (including from a terminal) misses the cache on the very next call.
_lock = threading.RLock()
_mem = {"sig": None, "pkgs": None, "index": None, "provides": None, "owners": {}}
STATS = {"parses": 0, "mem_hits": 0, "disk_hits": 0}


def pm():
    """The pacman command. SYSADMIN_PACMAN_DB points it at a fixture database."""
    db = os.environ.get("SYSADMIN_PACMAN_DB")
    return ["pacman", "--dbpath", db] if db else ["pacman"]


def db_path():
    return os.environ.get("SYSADMIN_PACMAN_DB") or "/var/lib/pacman"


def db_signature():
    """Changes when any package is installed, removed, upgraded or re-marked (`-D --asdeps`
    only rewrites `desc`, which a directory mtime would miss), and when the sync databases
    change (that is what decides which packages count as foreign). About 1100 stats."""
    h, local = hashlib.sha1(), os.path.join(db_path(), "local")
    try:
        with os.scandir(local) as it:
            names = sorted(e.name for e in it if e.is_dir())
    except OSError:
        return None
    for n in names:
        try:
            h.update(f"{n}:{os.stat(os.path.join(local, n, 'desc')).st_mtime_ns}\n".encode())
        except OSError:
            h.update(f"{n}:?\n".encode())
    for f in sorted(glob.glob(os.path.join(db_path(), "sync", "*.db"))):
        try:
            h.update(f"{f}:{os.stat(f).st_mtime_ns}\n".encode())
        except OSError:
            pass
    return h.hexdigest()


def _cache_file():
    return os.path.join(_paths.cache_dir(), "packages.json")


def _load_disk(sig):
    try:
        with open(_cache_file()) as f:
            d = json.load(f)
        return d["pkgs"] if d.get("sig") == sig and d.get("v") == 2 else None
    except (OSError, ValueError, KeyError):
        return None


def _save_disk(sig, pkgs):
    try:
        os.makedirs(_paths.cache_dir(), exist_ok=True)
        tmp = f"{_cache_file()}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump({"v": 2, "sig": sig, "pkgs": pkgs}, f)
        os.replace(tmp, _cache_file())
    except OSError:
        pass                                     # a cache that cannot be written is only slower


def _ensure(refresh=False):
    sig = db_signature()
    with _lock:
        if not refresh and sig and _mem["sig"] == sig and _mem["pkgs"] is not None:
            STATS["mem_hits"] += 1
            return
        pkgs = None if refresh or not sig else _load_disk(sig)
        if pkgs is not None:
            STATS["disk_hits"] += 1
        else:
            STATS["parses"] += 1
            rc, out, err = run(pm() + ["-Qi"], 60)
            pkgs = _parse(out) if rc == 0 else []
            foreign = set(run(pm() + ["-Qqm"])[1].split())
            for p in pkgs:
                p["source"] = "aur/foreign" if p["name"] in foreign else "repo"
            if sig and pkgs:
                _save_disk(sig, pkgs)
        prov = {}
        for p in pkgs:
            for item in p["provides"]:
                prov.setdefault(dep_name(item), []).append(p["name"])
        _mem.update(sig=sig, pkgs=pkgs, index={p["name"]: p for p in pkgs}, provides=prov, owners={})


def invalidate():
    """Forget everything; the next call re-reads pacman. Used by Refresh and after a removal."""
    with _lock:
        _mem.update(sig=None, pkgs=None, index=None, provides=None, owners={})
    try:
        os.remove(_cache_file())
    except OSError:
        pass


def cache_info():
    sig = db_signature()
    with _lock:
        return {"signature": sig, "memory_valid": _mem["sig"] == sig and _mem["pkgs"] is not None,
                "disk_valid": _load_disk(sig) is not None, "file": _cache_file(), "stats": dict(STATS)}


def all_packages(refresh=False):
    """Every installed package with its facts + source tag ('repo' or 'aur/foreign').
    Returns copies, so a caller adding keys cannot change the cache."""
    _ensure(refresh)
    return [dict(p) for p in _mem["pkgs"]]


def index(refresh=False):
    """name -> package. Shared with the cache: treat it as read-only."""
    _ensure(refresh)
    return _mem["index"]


def dep_name(dep):
    """'libfoo.so=1-64' -> 'libfoo.so', 'java-runtime>=8' -> 'java-runtime'."""
    return re.split(r"[<>=]", dep.strip(), maxsplit=1)[0].split(":")[0].strip()


def satisfiers(dep, check=True):
    """Installed packages that satisfy a dependency string (by name, or through Provides).
    check=False skips re-validating the cache, for loops that validated once already."""
    if check:
        _ensure()
    n = dep_name(dep)
    hits = [n] if n in _mem["index"] else []
    return hits + [x for x in _mem["provides"].get(n, []) if x not in hits]


def owners(paths, check=True):
    """path -> package for each path pacman owns; unowned paths are simply absent.
    One `pacman -Qo` call for all of them; answers are kept until the database changes."""
    if check:
        _ensure()
    with _lock:
        known = _mem["owners"]
        paths = [p.rstrip("/") or "/" for p in paths if p]
        todo = [p for p in dict.fromkeys(paths) if p not in known]
    if todo:
        found = dict.fromkeys(todo)
        for i in range(0, len(todo), 200):
            _, out, _ = run(pm() + ["-Qo", "--"] + todo[i:i + 200], 60)
            for ln in out.splitlines():
                m = re.match(r"^(.*) is owned by (\S+) \S+$", ln)
                if m:                            # pacman prints directories with a trailing /
                    found[m.group(1).rstrip("/") or "/"] = m.group(2)
        with _lock:
            known.update(found)
    return {p: known[p] for p in paths if known.get(p)}


def package_files(names):
    """name -> file list, from `pacman -Ql` (one call for all names)."""
    res = {n: [] for n in names}
    names = list(names)
    for i in range(0, len(names), 300):
        _, out, _ = run(pm() + ["-Ql", "--"] + names[i:i + 300], 60)
        for ln in out.splitlines():
            n, _, f = ln.partition(" ")
            if n in res:
                res[n].append(f)
    return res


def hold_packages():
    """pacman.conf HoldPkg: pacman will not remove these without asking; neither do we."""
    held = set()
    try:
        with open("/etc/pacman.conf") as f:
            for ln in f:
                m = re.match(r"\s*HoldPkg\s*=\s*(.+)", ln)
                if m:
                    held.update(m.group(1).split())
    except OSError:
        pass
    return held


def orphans(strict=True):
    """Dependencies nothing requires any more. strict=False (-Qdtt) also counts packages
    kept only by *optional* dependencies. These are CANDIDATES to review, never a to-do list."""
    cmd = pm() + ["-Qdt" + ("" if strict else "t")]
    rc, out, _ = run(cmd)
    return [ln.split()[0] for ln in out.splitlines() if ln.strip()] if rc in (0, 1) else []


def owner(path):
    rc, out, _ = run(pm() + ["-Qqo", "--", path])
    return out.strip() if rc == 0 else None


def why(name):
    """Reverse-dependency tree (who pulls this in). Parsed from `pactree -r`."""
    rc, out, err = run(["pactree", "-r", name])
    return out.rstrip() if rc == 0 else err.strip()


def protected_reason(name, info=None):
    if name in PROTECTED:
        return PROTECTED[name]
    for pre, why_ in PROTECTED_PREFIX:
        if name.startswith(pre):
            return why_
    return None


def removal_preview(name, with_deps=False):
    """What pacman WOULD remove, via its own dry run (`-R[s] --print`). Changes nothing.
    The dry run is always live; only the package facts around it come from the cache.
    Returns dict(ok, packages, versions, error, protected, required_by)."""
    # -Rs, NOT -Rns: pacman rejects `--nosave` together with `--print`. -n only decides
    # whether .pacsave backups are kept, so the package list is identical either way.
    flag = "-Rs" if with_deps else "-R"
    rc, out, err = run(pm() + [flag, "--print", "--print-format", "%n %v", "--", name])
    lines = [ln.split() for ln in out.splitlines() if ln.strip()] if rc == 0 else []
    pk = [ln[0] for ln in lines]
    info = index()
    hits = [p for p in set(pk) | {name} if protected_reason(p)]   # target too: pacman may refuse before listing
    detail = "\n".join(x for x in (err.strip(), out.strip()) if x) if rc else ""
    return {"ok": rc == 0, "target": name, "packages": pk,
            "versions": {ln[0]: ln[1] for ln in lines if len(ln) > 1}, "error": detail,
            "protected": {p: protected_reason(p) for p in hits},
            "required_by": info.get(name, {}).get("required_by", [])}


def db_locked():
    return os.path.exists(os.path.join(db_path(), "db.lck"))


def parse_date(s):
    for fmt in ("%a %b %d %H:%M:%S %Y",):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def other_sources():
    """Non-pacman installs that actually exist on this machine (discovered, not assumed)."""
    res = {}
    if shutil.which("flatpak"):
        rc, out, _ = run(["flatpak", "list", "--app", "--columns=name,application,origin,installation"])
        res["flatpak"] = [ln.split("\t") for ln in out.splitlines() if ln.strip()] if rc == 0 else []
    if shutil.which("npm"):
        rc, out, _ = run(["npm", "ls", "-g", "--depth=0", "--parseable"])
        res["npm"] = [ln for ln in out.splitlines()[1:] if ln.strip()] if rc in (0, 1) else []
    return res
