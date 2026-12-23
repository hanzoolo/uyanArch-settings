"""What can be cleared to win back disk space, how big it is, and clearing it safely.

No GTK. Read by Settings > Apps & Storage > Storage & cleanup and by
`python3 -m sysadmin cleanup` (which only reads).

Every item says which tier it is in, so the window can tell the user what happens next:
  safe        rebuilt automatically, nothing to download
  redownload  downloaded or rebuilt again the next time something needs it
  password    system files; runs the tool's own command through pkexec
  trash       the user's own deleted files: gone for good

Deleting is limited to two roots: the cache directory (XDG_CACHE_HOME) and ~/.gradle.
A target is re-checked right before it goes: its real path must equal its spelled path (no
symlink anywhere on the way), sit strictly inside an allowed root, and not be a root itself.
Symlinks met while emptying a directory are unlinked, never followed.
"""
import glob
import os
import re
import shutil
import stat
import threading
import time

from . import _paths
from ._run import run as _run_cmd
from .apps import storage

TIERS = [
    ("safe", "Safe to clear: rebuilt automatically"),
    ("redownload", "Downloaded or rebuilt again when needed"),
    ("password", "System files: needs your password"),
    ("trash", "Your deleted files"),
]

# (name shown, match kind, pattern). "exe": prefix of a process's real executable path.
# "cmd": substring of its command line (for Java programs, whose exe is just java).
B_FLOORP = ("Floorp", "exe", "/usr/lib/floorp/")
B_FIREFOX = ("Firefox", "exe", "/usr/lib/firefox/")
B_CHROME = ("Chrome", "exe", "/opt/google/chrome/")
B_STUDIO = ("Android Studio", "exe", "/opt/android-studio/")
B_GRADLE = ("a Gradle daemon", "cmd", "org.gradle.launcher.daemon")
B_YAY = ("yay", "exe", "/usr/bin/yay")
B_PARU = ("paru", "exe", "/usr/bin/paru")
B_PACMAN = ("pacman", "exe", "/usr/bin/pacman")

PKG_CACHE = "/var/cache/pacman/pkg"
COREDUMPS = "/var/lib/systemd/coredump"
JOURNAL_KEEP = 200 * 2**20

# kind:
#   contents  delete everything inside each of `dirs` (relative to the cache dir), keep the dir
#   subdirs   delete the named sub-folders of every dir matching `glob` (relative to the cache dir)
#   gradle_unused / gradle_build   computed from ~/.gradle (see _gradle_targets)
#   cmd       a fixed argv; `measure` says how the size is known
ITEMS = [
    dict(id="yay", tier="safe", kind="contents", dirs=["yay"], busy=[B_YAY],
         title="yay build files",
         what="Source and build folders yay keeps after installing AUR packages.",
         after="yay fetches them again the next time it updates or reinstalls an AUR package."),
    dict(id="paru", tier="safe", kind="contents", dirs=["paru"], busy=[B_PARU],
         title="paru build files",
         what="Source and build folders paru keeps after installing AUR packages.",
         after="paru fetches them again when it next needs them."),
    dict(id="floorp", tier="safe", kind="contents", dirs=["floorp"], busy=[B_FLOORP],
         title="Floorp web cache",
         what="Copies of web pages and images Floorp saved to load sites faster. "
              "Logins, history, bookmarks and tabs live elsewhere and are not touched.",
         after="Sites load a little slower the first time while Floorp rebuilds it."),
    dict(id="mozilla", tier="safe", kind="contents", dirs=["mozilla"], busy=[B_FLOORP, B_FIREFOX],
         title="Firefox/Mozilla web cache",
         what="The Mozilla web cache (~/.cache/mozilla). Logins, history and bookmarks are not touched.",
         after="Rebuilt as you browse."),
    dict(id="chrome", tier="safe", kind="contents", dirs=["google-chrome"], busy=[B_CHROME],
         title="Chrome web cache",
         what="Pages and images Chrome saved to load sites faster. Logins and history are not touched.",
         after="Rebuilt as you browse.",
         busy_hint="The AI bridge keeps a Chrome open: run `systemctl --user stop ai-bridge` first, "
                   "and `systemctl --user start ai-bridge` after."),
    dict(id="studio", tier="safe", kind="subdirs", glob="Google/AndroidStudio*",
         subdirs=["index", "caches", "log"], busy=[B_STUDIO],
         title="Android Studio indexes, caches and logs",
         what="The same folders Studio's own “Invalidate Caches” removes, plus old logs. "
              "Projects, settings and plugins are not touched.",
         after="Studio re-indexes your projects on its next start, so that first start is slower."),
    dict(id="shaders", tier="safe", kind="contents", dirs=["mesa_shader_cache", "nvidia"], busy=[],
         title="Graphics shader caches",
         what="Compiled shaders kept by the Intel (Mesa) and NVIDIA drivers.",
         after="Games and 3D apps compile them again, so the first run of each may stutter briefly."),
    dict(id="thumbnails", tier="safe", kind="contents", dirs=["thumbnails"], busy=[],
         title="Image thumbnails",
         what="Small preview images file pickers and viewers made.",
         after="Made again when a folder with images is opened."),
    dict(id="gradle_unused", tier="redownload", kind="gradle_unused", busy=[B_STUDIO, B_GRADLE],
         title="Gradle versions no project uses",
         what="Gradle distributions and their caches that no project's gradle-wrapper.properties "
              "asks for (projects searched in ~/development, ~/AndroidStudioProjects, ~/StudioProjects).",
         after="A project switched to one of these versions downloads it again on its next build."),
    dict(id="gradle_build", tier="redownload", kind="gradle_build", busy=[B_STUDIO, B_GRADLE],
         title="Gradle build caches (every version)",
         what="Generated files Gradle keeps per version (~/.gradle/caches/<version>). Downloaded "
              "libraries (modules-2), the Gradle distributions and JDKs are kept.",
         after="The next build of each project regenerates them, so it takes noticeably longer once."),
    dict(id="electron", tier="redownload", kind="contents", dirs=["electron"], busy=[],
         title="Electron downloads",
         what="Electron runtimes downloaded by npm builds.",
         after="Downloaded again by the next build that needs them."),
    dict(id="node_gyp", tier="redownload", kind="contents", dirs=["node-gyp"], busy=[],
         title="node-gyp headers",
         what="Node.js headers downloaded to build native npm modules.",
         after="Downloaded again by the next native module build."),
    dict(id="uv", tier="redownload", kind="contents", dirs=["uv"], busy=[],
         title="uv Python package cache",
         what="Python packages uv downloaded. Existing virtual environments keep working.",
         after="uv downloads packages again the next time it installs them."),
    dict(id="wine", tier="redownload", kind="contents", dirs=["wine"], busy=[],
         title="Wine installers",
         what="Wine Mono and Gecko installers Wine downloaded.",
         after="Downloaded again when Wine creates a new prefix."),
    dict(id="pacman_k2", tier="password", kind="cmd",
         dry=["paccache", "-dk2"], argv=["pkexec", "paccache", "-rk2"], busy=[B_PACMAN, B_YAY, B_PARU],
         title="Old package versions (keep the 2 newest)",
         what="pacman keeps every version it ever downloaded in /var/cache/pacman/pkg. This keeps "
              "the two newest of each package.",
         after="Installed packages are not touched. The removed versions can no longer be used to "
               "downgrade without downloading them."),
    dict(id="pacman_k1", tier="password", kind="cmd",
         dry=["paccache", "-dk1"], argv=["pkexec", "paccache", "-rk1"], busy=[B_PACMAN, B_YAY, B_PARU],
         title="Old package versions (keep only the newest)",
         what="Same as above, but keeps only the version installed now. Includes what the line "
              "above would clear.",
         after="If an update breaks something, the previous version has to be downloaded again to "
               "go back (the Arch Linux Archive has it)."),
    dict(id="pacman_un", tier="password", kind="cmd",
         dry=["paccache", "-duk0"], argv=["pkexec", "paccache", "-ruk0"], busy=[B_PACMAN, B_YAY, B_PARU],
         title="Cached packages that are no longer installed",
         what="Package files for software you have since removed.",
         after="Reinstalling one of them downloads it again."),
    dict(id="journal", tier="password", kind="cmd",
         argv=["pkexec", "journalctl", f"--vacuum-size={JOURNAL_KEEP // 2**20}M"], busy=[],
         title="System logs older than the newest 200 MB",
         what="The systemd journal. The newest 200 MB stay, so recent problems can still be "
              "looked up.",
         after="Older log entries are gone for good."),
    dict(id="coredumps", tier="password", kind="cmd",
         argv=["pkexec", "find", COREDUMPS, "-maxdepth", "1", "-type", "f", "-name", "core.*", "-delete"],
         busy=[],
         title="Crash dumps",
         what="Memory images systemd saved when programs crashed (here mostly Chrome). Only useful "
              "for debugging those crashes.",
         after="systemd also removes them by itself after two weeks."),
    dict(id="trash", tier="trash", kind="cmd", argv=["gio", "trash", "--empty"], busy=[],
         title="Empty the Trash",
         what="Files you deleted, including leftovers an uninstall moved there.",
         after="They cannot be restored afterwards."),
]

# Shown with the reason, never offered.
NOT_OFFERED = [
    ("~/.cache/ms-playwright", "the AI bridge's browsers; clearing it breaks ask-chatgpt/gemini/grok until "
                               "they are installed again"),
    ("~/.local/share/Steam, Bottles", "the gaming stack is kept on purpose; remove games from Steam itself"),
    ("~/.local/share/claude/versions", "Claude Code manages its own versions"),
    ("~/.gradle/caches/modules-2, ~/.gradle/jdks", "libraries and JDKs every Gradle build needs; "
                                                   "downloading them again takes a long time"),
    ("~/.pub-cache", "Flutter projects need it, also offline"),
    ("Docker", "nothing reclaimable (docker system df)"),
]

BY_ID = {i["id"]: i for i in ITEMS}
PROJECT_ROOTS = ["development", "AndroidStudioProjects", "StudioProjects"]
_VER = re.compile(r"^(\d+(?:\.\d+)+)$")
_DIST = re.compile(r"^gradle-(\d+(?:\.\d+)+)-(bin|all)$")
_URL = re.compile(r"gradle-(\d+(?:\.\d+)+)-(?:bin|all)\.zip")


# ------------------------------------------------------------------ roots and path safety
def cache_root():
    return os.path.normpath(_paths.cache_home())


def gradle_root():
    return os.path.join(_paths.home(), ".gradle")


def _roots():
    return [cache_root(), gradle_root()]


def safe_target(path):
    """(True, "") when `path` may be deleted, else (False, reason)."""
    if not os.path.isabs(path):
        return False, "not an absolute path"
    norm = os.path.normpath(path)
    if not os.path.lexists(norm):
        return False, "no longer exists"
    if os.path.realpath(norm) != norm:
        return False, "a symbolic link is on the way; not followed"
    for root in _roots():
        rroot = os.path.realpath(root)
        if norm.startswith(rroot + os.sep):
            rel = os.path.relpath(norm, rroot)
            if root == gradle_root() and rel.split(os.sep)[0] not in ("caches", "wrapper"):
                return False, "only Gradle caches and wrapper downloads are cleared"
            parts = rel.split(os.sep)
            if root == gradle_root() and len(parts) > 1 and parts[0] == "caches" and \
                    (parts[1] == "modules-2" or parts[1].startswith("jars-")):
                return False, "shared Gradle libraries are kept"
            if rel.split(os.sep)[0] in ("controlpanel", "ms-playwright"):
                return False, "kept on purpose"
            return True, ""
    return False, "outside the cache folders"


# ------------------------------------------------------------------ what is running
def _running():
    """[(exe, cmdline)] for processes this user can see."""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            exe = os.readlink(f"/proc/{d}/exe")
        except OSError:
            exe = ""
        try:
            with open(f"/proc/{d}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            cmd = ""
        if exe or cmd:
            out.append((exe, cmd))
    return out


def busy(item, running=None):
    """Name of the program that must be closed first, or ""."""
    if not item.get("busy"):
        return ""
    procs = _running() if running is None else running
    for name, kind, pat in item["busy"]:
        for exe, cmd in procs:
            if (kind == "exe" and exe.startswith(pat)) or (kind == "cmd" and pat in cmd):
                return name
    if item["id"].startswith("pacman") and os.path.exists("/var/lib/pacman/db.lck"):
        return "pacman (its database is locked)"
    return ""


# ------------------------------------------------------------------ Gradle
def _vkey(v):
    return tuple(int(x) for x in v.split("."))


def gradle_versions_in_use():
    """Gradle versions named by a gradle-wrapper.properties under the project roots."""
    home, found = _paths.home(), set()
    for r in PROJECT_ROOTS:
        base = os.path.join(home, r)
        for dirpath, dirnames, filenames in os.walk(base):
            depth = dirpath[len(base):].count(os.sep)
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in
                           ("build", "node_modules", ".dart_tool", "Pods")] if depth < 6 else []
            if "gradle-wrapper.properties" in filenames:
                try:
                    with open(os.path.join(dirpath, "gradle-wrapper.properties"), encoding="utf-8") as f:
                        m = _URL.search(f.read())
                except OSError:
                    m = None
                if m:
                    found.add(m.group(1))
    return found


def _gradle_targets(kind):
    g = gradle_root()
    caches = os.path.join(g, "caches")
    vers = [d for d in _listdir(caches) if _VER.match(d)]
    if kind == "gradle_build":
        return [os.path.join(caches, v) for v in sorted(vers, key=_vkey)]
    used = gradle_versions_in_use()
    dists = os.path.join(g, "wrapper", "dists")
    out = [os.path.join(dists, d) for d in sorted(_listdir(dists))
           if _DIST.match(d) and _DIST.match(d).group(1) not in used]
    out += [os.path.join(caches, v) for v in sorted(vers, key=_vkey) if v not in used]
    return out


def _listdir(d):
    try:
        return os.listdir(d)
    except OSError:
        return []


# ------------------------------------------------------------------ targets and sizes
def targets(item):
    """The paths this item deletes (for `contents`: the dirs whose contents go)."""
    k = item["kind"]
    if k == "contents":
        return [p for p in (os.path.join(cache_root(), d) for d in item["dirs"]) if os.path.isdir(p)]
    if k == "subdirs":
        out = []
        for base in sorted(glob.glob(os.path.join(cache_root(), item["glob"]))):
            out += [p for p in (os.path.join(base, s) for s in item["subdirs"]) if os.path.isdir(p)]
        return out
    if k in ("gradle_unused", "gradle_build"):
        return _gradle_targets(k)
    return []


_UNIT = {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "TiB": 2**40}


def _paccache_bytes(text):
    m = re.search(r"disk space saved: ([\d.]+) (B|KiB|MiB|GiB|TiB)", text)
    return int(float(m.group(1)) * _UNIT[m.group(2)]) if m else 0


def _journal_bytes():
    rc, out, err = _run_cmd(["journalctl", "--disk-usage"], 30)
    m = re.search(r"take up ([\d.]+)([BKMGT])", out + err)
    if not m:
        return None
    mult = {"B": 1, "K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}[m.group(2)]
    return int(float(m.group(1)) * mult)


_dry_lock = threading.Lock()
_dry_mem = {}                                # argv tuple -> (cache-dir mtime, time, bytes)
DRY_TTL = 60


def _dry_run(argv, fresh):
    """paccache's own dry run, remembered for a minute while the package cache is unchanged:
    three of them take ~3 s, and they used to run on every switch to the tab."""
    key = tuple(argv)
    try:
        mt = os.stat(PKG_CACHE).st_mtime_ns
    except OSError:
        mt = None
    with _dry_lock:
        hit = _dry_mem.get(key)
    if not fresh and hit and hit[0] == mt and time.time() - hit[1] < DRY_TTL:
        return hit[2]
    rc, out, err = _run_cmd(argv, 120)
    n = _paccache_bytes(out + err) if rc == 0 or "no candidate" in (out + err) else None
    with _dry_lock:
        _dry_mem[key] = (mt, time.time(), n)
    return n


def measure(item, fresh=False, running=None):
    """dict(id, bytes, how, busy, targets, available). `bytes` is what clearing frees (None: unknown)."""
    k, iid = item["kind"], item["id"]
    res = {"id": iid, "bytes": None, "how": "measured", "targets": [], "available": True,
           "busy": busy(item, running)}
    if k == "cmd":
        if "dry" in item:
            res["bytes"] = _dry_run(item["dry"], fresh)
            res["how"] = "pacman's own dry run"
            res["targets"] = [PKG_CACHE]
        elif iid == "journal":
            used = _journal_bytes()
            res["bytes"] = None if used is None else max(0, used - JOURNAL_KEEP)
            res["how"] = "journalctl --disk-usage, minus the 200 MB kept"
            res["targets"] = ["/var/log/journal"]
        elif iid == "coredumps":
            res["bytes"] = storage.du(COREDUMPS, fresh)["bytes"] if os.path.isdir(COREDUMPS) else 0
            res["targets"] = [COREDUMPS]
        elif iid == "trash":
            t = os.path.join(_paths.data_home(), "Trash")
            res["bytes"] = storage.du(t, fresh)["bytes"] if os.path.isdir(t) else 0
            res["targets"] = [t]
        return res
    ts = targets(item)
    res["targets"] = ts
    if not ts:
        res["available"] = k in ("gradle_unused",) and os.path.isdir(gradle_root())
        res["bytes"] = 0
        return res
    total = 0
    for p in ts:
        n = storage.du(p, fresh)["bytes"]
        if n is None:
            return dict(res, bytes=None)
        total += n
    if k == "contents":                     # the emptied dir itself stays (one 4 KiB block each)
        total = max(0, total - 4096 * len(ts))
    res["bytes"] = total
    return res


def measure_all(fresh=False):
    running = _running()
    return [measure(i, fresh, running) for i in ITEMS]


# ------------------------------------------------------------------ clearing
class Runner:
    """Replaceable in tests: commands never run for real there."""

    def run(self, argv, timeout=900):
        return _run_cmd(argv, timeout)


def _remove(path, errors):
    """Delete one entry without following symlinks."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as e:
        errors.append(f"{path}: {e.strerror}")
        return
    try:
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(path, onexc=lambda _f, p, e: errors.append(f"{p}: {getattr(e, 'strerror', e)}"))
        else:
            os.unlink(path)                 # files and symlinks (the link, never its target)
    except OSError as e:
        errors.append(f"{path}: {e.strerror}")


def clear(item_id, runner=None):
    """Clear one item. Returns dict(ok, freed, errors, cancelled). Re-checks everything first."""
    item = BY_ID.get(item_id)
    if item is None:
        return {"ok": False, "freed": 0, "errors": [f"unknown item {item_id}"], "cancelled": False}
    who = busy(item)
    if who:
        return {"ok": False, "freed": 0, "errors": [f"close {who} first"], "cancelled": False}
    runner = runner or Runner()
    before = measure(item, fresh=True)
    errors = []
    if item["kind"] == "cmd":
        rc, out, err = runner.run(item["argv"])
        if rc in (126, 127) and item["argv"][0] == "pkexec":
            return {"ok": False, "freed": 0, "errors": [], "cancelled": True}
        if rc != 0:
            errors.append(((err or out).strip().splitlines() or [f"exit {rc}"])[-1])
    else:
        for t in targets(item):
            ok, why = safe_target(t)
            if not ok:
                errors.append(f"{t}: {why}")
                continue
            if item["kind"] == "contents":
                for name in _listdir(t):
                    p = os.path.join(t, name)
                    ok, why = safe_target(p) if not os.path.islink(p) else (True, "")
                    if ok:
                        _remove(p, errors)
                    else:
                        errors.append(f"{p}: {why}")
            else:
                _remove(t, errors)
    after = measure(item, fresh=True)
    freed = None
    if before["bytes"] is not None and after["bytes"] is not None:
        freed = max(0, before["bytes"] - after["bytes"])
    return {"ok": not errors, "freed": freed, "errors": errors[:20], "cancelled": False}
