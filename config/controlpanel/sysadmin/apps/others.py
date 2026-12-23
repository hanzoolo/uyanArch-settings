"""Installations outside any package manager: AppImages, language-level tools, loose binaries.

Only AppImages get a removal path (one file, verified by its header). Everything else is
listed with where it lives and what manages it, and `removable_via` stays None: a guessed
`rm` is not a management mechanism.
"""
import glob
import json
import os
import re
import shutil
import stat

from .. import _paths, packages
from .._run import run

APPIMAGE_DIRS = ("Applications", "AppImages", "Apps", ".local/bin", "bin", "Downloads", "Desktop")


def appimage_type(path):
    """2 or 1 for a real AppImage, else None. The AppImage spec puts 'AI' + type at offset 8
    of an ELF header. The file name is not evidence, and neither is the execute bit."""
    try:
        with open(path, "rb") as f:
            head = f.read(11)
    except OSError:
        return None
    if len(head) == 11 and head[:4] == b"\x7fELF" and head[8:10] == b"AI" and head[10] in (1, 2):
        return head[10]
    return None


def appimage_name(path):
    """'Foo_App-1.2.3-x86_64.AppImage' -> ('Foo App', '1.2.3'); best effort, from the name."""
    stem = re.sub(r"\.appimage$", "", os.path.basename(path), flags=re.I)
    stem = re.sub(r"[-_.]?(x86[-_]64|amd64|aarch64|arm64|i386)$", "", stem, flags=re.I)
    m = re.match(r"^(.*?)[-_ ]v?(\d+(?:\.\d+)+[\w.+-]*)$", stem)
    name, ver = (m.group(1), m.group(2)) if m else (stem, None)
    return name.replace("_", " ").replace("-", " ").strip() or stem, ver


def find_appimages(extra=()):
    """Real AppImages in the usual places (one level deep) plus any `extra` paths."""
    home = _paths.home()
    found, cand = {}, list(extra)
    for d in APPIMAGE_DIRS:
        try:
            with os.scandir(os.path.join(home, d)) as it:
                cand += [e.path for e in it if e.is_file(follow_symlinks=True)]
        except OSError:
            pass
    for p in cand:
        rp = os.path.realpath(p)
        t = appimage_type(rp)
        if t and rp not in found:
            try:
                sz = os.stat(rp).st_size
            except OSError:
                continue
            name, ver = appimage_name(rp)
            found[rp] = {"path": rp, "type": t, "size": sz, "name": name, "version": ver}
    return list(found.values())


def _rec(key, name, source, label, path, managed_by, guidance, version=None, desc="", kind="tool",
         roots=None):
    return {"key": key, "name": name, "source": source, "source_label": label, "path": path,
            "managed_by": managed_by, "guidance": guidance, "version": version, "desc": desc,
            "kind": kind, "roots": roots or [path]}


def npm_globals():
    if not shutil.which("npm"):
        return []
    rc, out, _ = run(["npm", "ls", "-g", "--depth=0", "--json"], 20)
    rc2, root, _ = run(["npm", "root", "-g"], 20)
    try:
        deps = json.loads(out).get("dependencies", {})
    except ValueError:
        return []
    root = root.strip()
    return [_rec(f"npm:{n}", n, "npm", "npm global", os.path.join(root, n), "npm",
                 f"npm uninstall -g {n}", d.get("version")) for n, d in sorted(deps.items())]


def uv_pythons():
    d = os.path.join(_paths.data_home(), "uv", "python")
    uv = shutil.which("uv")
    res = []
    for p in sorted(glob.glob(os.path.join(d, "cpython-*"))):
        if os.path.isdir(p) and not os.path.islink(p):
            n = os.path.basename(p)
            m = re.match(r"cpython-([\d.]+)", n)
            how = f"uv python uninstall {m.group(1) if m else n}" if uv else \
                "Installed by uv, which is not on PATH here. Reinstall uv to remove it cleanly."
            res.append(_rec(f"uv-python:{n}", f"Python {m.group(1) if m else n} (uv)", "uv", "uv",
                            p, "uv", how, m.group(1) if m else None, kind="tool"))
    return res


def uv_tools():
    d = os.path.join(_paths.data_home(), "uv", "tools")
    return [_rec(f"uv-tool:{n}", n, "uv", "uv tool", os.path.join(d, n), "uv",
                 f"uv tool uninstall {n}") for n in sorted(_ls(d))]


def pipx_venvs():
    dirs = [os.path.join(_paths.data_home(), "pipx", "venvs"),
            os.path.join(_paths.home(), ".local", "pipx", "venvs")]
    return [_rec(f"pipx:{n}", n, "pipx", "pipx", os.path.join(d, n), "pipx", f"pipx uninstall {n}")
            for d in dirs for n in sorted(_ls(d))]


def pip_user():
    res = []
    for sp in glob.glob(os.path.join(_paths.home(), ".local/lib/python*/site-packages")):
        for di in sorted(glob.glob(os.path.join(sp, "*.dist-info"))):
            m = re.match(r"^(.+)-([^-]+)\.dist-info$", os.path.basename(di))
            if m:
                res.append(_rec(f"pip:{m.group(1)}", m.group(1), "pip", "pip --user", di, "pip",
                                f"python -m pip uninstall {m.group(1)}", m.group(2),
                                roots=[di]))
    return res


def cargo_bins():
    d = os.path.join(_paths.home(), ".cargo", "bin")
    skip = {"cargo", "rustc", "rustup", "rustfmt", "rustdoc", "rust-gdb", "rust-lldb", "cargo-fmt",
            "cargo-clippy", "clippy-driver", "rust-analyzer", "rls"}
    return [_rec(f"cargo:{n}", n, "cargo", "cargo install", os.path.join(d, n), "cargo",
                 f"cargo uninstall {n}") for n in sorted(_ls(d, dirs=False)) if n not in skip]


def unity_editors():
    res = []
    hub_paths = [os.path.join(_paths.home(), "Unity", "Hub", "Editor")]
    try:
        with open(os.path.join(_paths.config_home(), "unityhub", "secondaryInstallPath.json")) as f:
            extra = json.load(f)
        if isinstance(extra, str) and extra:
            hub_paths.append(extra)
    except (OSError, ValueError):
        pass
    for d in hub_paths:
        for v in sorted(_ls(d)):
            res.append(_rec(f"unity:{v}", f"Unity Editor {v}", "unity", "Unity Hub",
                            os.path.join(d, v), "Unity Hub",
                            "Remove it from Unity Hub > Installs, so the Hub's own list stays right.",
                            v, kind="graphical"))
    return res


def _ls(d, dirs=True):
    try:
        with os.scandir(d) as it:
            return [e.name for e in it if (e.is_dir() if dirs else True)]
    except OSError:
        return []


# Loose installs recognised by where they live. Only the location is claimed, not a remover.
_KNOWN_DIRS = (
    ("claude", "Claude Code", ".local/share/claude", "Claude Code's own installer",
     "Installed and updated by Claude Code's native installer, not a package manager."),
)


def loose_binaries(skip_roots):
    """Executables in ~/.local/bin and /usr/local/bin that no package owns. Symlinks into a
    known tree are that tree's business. Listed with their location, never with a remover."""
    res, seen = [], set()
    home = _paths.home()
    for key, name, rel, by, why in _KNOWN_DIRS:
        root = os.path.join(home, rel)
        if os.path.isdir(root):
            res.append(_rec(f"manual:{key}", name, "manual", "Manual install", root, by, why))
            seen.add(root)
    skip = tuple(r.rstrip("/") + "/" for r in list(skip_roots) + list(seen))
    cand = []
    for d in (os.path.join(home, ".local", "bin"), "/usr/local/bin"):
        for n in _ls(d, dirs=False):
            cand.append(os.path.join(d, n))
    real = {}
    for p in cand:
        rp = os.path.realpath(p)
        try:
            st = os.stat(rp)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_mode & 0o111 and not rp.startswith(skip) \
                and rp + "/" not in skip and not appimage_type(rp):
            real.setdefault(rp, p)
    owned = packages.owners(list(real))
    for rp, p in sorted(real.items()):
        if rp not in owned:
            res.append(_rec(f"manual:{rp}", os.path.basename(p), "manual", "Manual install", rp,
                            "nothing (unowned file)",
                            "No package owns this file, so nothing here can verify what removing "
                            "it would break. Remove it by hand if you recognise it."))
    return res


def opt_dirs():
    res = []
    dirs = [os.path.join("/opt", n) for n in _ls("/opt")]
    owned = packages.owners(dirs)
    for d in sorted(dirs):
        if d not in owned:
            res.append(_rec(f"manual:{d}", os.path.basename(d), "manual", "Manual install", d,
                            "nothing (unowned directory)",
                            "No package owns this directory. Check what uses it before touching it."))
    return res


def discover():
    """All non-package installs except AppImages. Each scanner is independent: one failing
    (npm missing, say) only leaves that source out."""
    res = []
    for scan in (npm_globals, uv_pythons, uv_tools, pipx_venvs, pip_user, cargo_bins, unity_editors,
                 opt_dirs):
        try:
            res += scan()
        except OSError:
            pass
    try:
        res += loose_binaries([r for x in res for r in x["roots"]])
    except OSError:
        pass
    return res
