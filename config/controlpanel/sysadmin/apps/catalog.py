"""One record per installed application, across every source.

Ownership, not name, is the identity of an application:

    pacman package      -> pacman:<name>     (all of a package's launchers land on one record)
    Flatpak application -> flatpak:<id>      (exports and portal launchers land on one record)
    AppImage file       -> appimage:<realpath>
    user .desktop file  -> user:<desktop id>, only when nothing above owns what it starts

Two installs of the same program (a pacman and a Flatpak Firefox, say) stay two records:
they really are two installations. Similar names are never merged.

`kind` answers "what is this?": graphical / tool / system. It says nothing about whether a
package can be removed. That comes only from the package manager's dry run (removal.py).
"""
import os
import re
import shlex
import shutil
import threading

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from .. import _paths, packages
from . import flatpak as FP
from . import others

SOURCE_LABELS = {"pacman": "pacman", "foreign": "Foreign (AUR or local)", "aur": "AUR",
                 "flatpak": "Flatpak", "appimage": "AppImage", "user": "User entry",
                 "npm": "npm", "uv": "uv", "pipx": "pipx", "pip": "pip", "cargo": "cargo",
                 "unity": "Unity Hub", "manual": "Manual install"}
KIND_LABELS = {"graphical": "Graphical applications", "tool": "Developer tools & CLI",
               "system": "Libraries & system"}

_CATEGORY = (("Game", "Games"), ("Development", "Development"), ("AudioVideo", "Multimedia"),
             ("Audio", "Multimedia"), ("Video", "Multimedia"), ("Graphics", "Graphics"),
             ("Office", "Office"), ("Network", "Internet"), ("WebBrowser", "Internet"),
             ("Education", "Education"), ("Science", "Education"), ("Settings", "Settings"),
             ("System", "System"), ("Utility", "Utilities"))

# Which class a package falls in when the launcher/command evidence misleads. A package that
# ships a service is usually infrastructure, but these are things you run as tools. These
# tables only affect grouping in the list, never what may be removed.
_TOOL_SERVICES = {"docker", "docker-compose", "ollama", "git", "nvme-cli", "pacman-contrib",
                  "arch-audit"}
_KIND_OVERRIDE = {"uwsm": "system", "rofi": "tool", "jdk-openjdk": "tool"}
_SYSTEM_NAMES = re.compile(
    r"^(base(-devel)?|linux.*|nvidia.*|.*-ucode|.*-firmware|xorg-server.*|xf86-.*|lib32-.*|"
    r"ttf-.*|otf-.*|noto-fonts.*|.*-theme|.*-icon-theme|.*-sound-theme|sudo|polkit.*|mailcap|"
    r"xdg-desktop-portal.*|pipewire.*|wireplumber|grub|efibootmgr|uwsm|networkmanager|"
    r"xorg-font.*|xorg-fonts-.*|xorg-mkfontscale|xorg-bdftopcf|xorg-docs|kpipewire|kwayland|"
    r"layer-shell-qt|libkscreen|knighttime|poxml|kwrited)$")
_WINE_RUNNERS = {"wine", "wine64", "wine-stable", "wine-staging"}
_STRIP = re.compile(r"-(bin|git|fresh|still|nightly|appimage|dkms|stable|beta)$")


def entry_dirs():
    """Highest priority first: a user file with the same id shadows a system one (XDG)."""
    fixed = os.environ.get("SYSADMIN_APP_DIRS")
    if fixed:
        return fixed.split(":")
    return [os.path.join(_paths.data_home(), "applications"),
            os.path.join(_paths.data_home(), "flatpak", "exports", "share", "applications"),
            "/var/lib/flatpak/exports/share/applications",
            "/usr/local/share/applications", "/usr/share/applications"]


def _argv(cmd):
    """The real command of an Exec line: quoting parsed, `env` and VAR=value removed."""
    try:
        argv = shlex.split(cmd or "")
    except ValueError:
        argv = (cmd or "").split()
    if argv and os.path.basename(argv[0]) == "env":
        argv = argv[1:]
    while argv and re.match(r"^\w+=", argv[0]):
        argv = argv[1:]
    return argv


def _flatpak_of(entry):
    if entry["x_flatpak"]:
        return entry["x_flatpak"]
    a = entry["argv"]
    if a and os.path.basename(a[0]) == "flatpak" and "run" in a:
        for x in a[a.index("run") + 1:]:
            if not x.startswith("-"):
                return x
    return None


def _stale_entry(n, path):
    """GIO refuses an entry whose program no longer exists. That is exactly the launcher a
    manager should show, so read it plainly. None when it really is not a launcher."""
    kf = GLib.KeyFile()
    try:
        kf.load_from_file(path, GLib.KeyFileFlags.NONE)

        def text(key):
            try:
                return kf.get_locale_string("Desktop Entry", key, None)
            except GLib.Error:
                return None

        def flag(key):
            try:
                return kf.get_boolean("Desktop Entry", key)
            except GLib.Error:
                return False
        if text("Type") != "Application" or not text("Exec"):
            return None
    except GLib.Error:
        return None
    cmd = text("Exec")
    return {"id": n, "path": path, "name": text("Name") or n[:-8], "comment": text("Comment") or "",
            "icon": text("Icon"), "exec": cmd, "argv": _argv(cmd),
            "visible": not (flag("NoDisplay") or flag("Hidden")), "terminal": flag("Terminal"),
            "wm_class": text("StartupWMClass"),
            "categories": [c for c in (text("Categories") or "").split(";") if c],
            "x_flatpak": text("X-Flatpak"), "stale": True,
            "portal": os.path.islink(path) and "xdg-desktop-portal" in os.readlink(path)}


def read_entries():
    """desktop id -> entry. Returns (entries, skipped_paths)."""
    entries, skipped = {}, []
    for d in entry_dirs():
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if not n.endswith(".desktop") or n in entries:
                continue
            path = os.path.join(d, n)
            try:
                info = Gio.DesktopAppInfo.new_from_filename(path)
            except TypeError:                    # NULL: unparsable, or its Exec program is gone
                info = None
            if info is None:
                e = _stale_entry(n, path)
                if e is None:
                    skipped.append(path)
                else:
                    entries[n] = e
                continue
            icon = info.get_icon()
            cmd = info.get_commandline() or ""
            entries[n] = {
                "id": n, "path": path, "name": info.get_display_name() or n[:-8],
                "comment": info.get_description() or "", "icon": icon.to_string() if icon else None,
                "exec": cmd, "argv": _argv(cmd), "visible": bool(info.should_show()),
                "terminal": info.get_boolean("Terminal"),
                "wm_class": info.get_startup_wm_class(),
                "categories": [c for c in (info.get_categories() or "").split(";") if c],
                "x_flatpak": info.get_string("X-Flatpak"),
                "portal": os.path.islink(path) and "xdg-desktop-portal" in os.readlink(path),
            }
    return entries, skipped


def _category(cats):
    for key, label in _CATEGORY:
        if key in cats:
            return label
    return None


def _launcher(e):
    return {k: e[k] for k in ("id", "path", "name", "exec", "terminal", "visible", "icon", "portal")}


def _blank(rid, name, source):
    return {"id": rid, "name": name, "desc": "", "icon": None, "source": source,
            "source_label": SOURCE_LABELS.get(source, source), "pkg": None, "app_id": None,
            "version": None, "installed_ts": None, "install_reason": None, "kind": "system",
            "kind_reason": "", "category": None, "launchers": [], "exec": None,
            "size": {"value": None, "kind": "unknown", "note": ""}, "managed_by": None,
            "removable_via": None, "guidance": None, "notes": [], "wm_classes": [], "roots": [],
            "path": None, "running": False, "explicit": None, "license": None, "url": None,
            "depends": [], "required_by": [], "optional_for": [], "optdeps": [], "scope": None,
            "ref": None, "runtime": None, "aur_verified": None}


def _pkg_rec(p):
    source = "foreign" if p["source"] == "aur/foreign" else "pacman"
    r = _blank(f"pacman:{p['name']}", p["name"], source)
    r.update(pkg=p["name"], desc=p["desc"], version=p["version"], installed_ts=p["installed_ts"],
             explicit=p["explicit"], install_reason="Explicitly installed" if p["explicit"]
             else "Installed as a dependency", managed_by="pacman", removable_via="pacman",
             license=p["license"], url=p["url"], depends=p["depends"], required_by=p["required_by"],
             optional_for=p["optional_for"], optdeps=p["optdeps"])
    r["size"] = {"value": p["size_bytes"], "kind": "exact" if p["size_bytes"] is not None else "unknown",
                 "note": "pacman Installed Size"}
    return r


def _best_launcher(rec):
    vis = [x for x in rec["launchers"] if x["visible"] and not x["portal"]] or \
        [x for x in rec["launchers"] if x["visible"]]
    if not vis:
        return None
    base = _STRIP.sub("", (rec["pkg"] or rec["app_id"] or "").lower())

    def score(x):
        stem = x["id"][:-8].lower()
        tail = stem.rsplit(".", 1)[-1]
        return (0 if base and (stem == base or tail == base) else 1, len(x["name"]), x["name"])
    return min(vis, key=score)


def _apply_launchers(rec, entries):
    best = _best_launcher(rec)
    if not best:
        return
    e = entries[best["id"]]
    rec["name"], rec["icon"], rec["exec"] = best["name"], best["icon"], best["exec"]
    rec["desktop_id"] = best["id"]
    if e["comment"]:
        rec["desc"] = e["comment"]
    rec["category"] = _category(e["categories"])
    for x in rec["launchers"]:
        wm = entries[x["id"]]["wm_class"]
        if wm and wm not in rec["wm_classes"]:
            rec["wm_classes"].append(wm)


def _classify_packages(recs, entries):
    """graphical / tool / system for pacman records."""
    explicit_plain = [r for r in recs if r["pkg"] and r["explicit"] and
                      not any(x["visible"] for x in r["launchers"])]
    files = packages.package_files([r["pkg"] for r in explicit_plain])
    for r in recs:
        if not r["pkg"]:
            continue
        vis = [x for x in r["launchers"] if x["visible"]]
        gui = [x for x in vis if not x["terminal"]]
        if r["pkg"] in _KIND_OVERRIDE:
            r["kind"], r["kind_reason"] = _KIND_OVERRIDE[r["pkg"]], "launcher is incidental to this package"
        elif gui:
            if r["explicit"] or not r["required_by"]:
                r["kind"], r["kind_reason"] = "graphical", "has an application launcher"
            else:
                r["kind"] = "system"
                r["kind_reason"] = "has launchers, but was pulled in as a dependency of " \
                    + ", ".join(r["required_by"][:3])
        elif vis:
            r["kind"], r["kind_reason"] = ("tool", "terminal application") if r["explicit"] else \
                ("system", "terminal launcher in a dependency")
        elif r["explicit"]:
            fl = files.get(r["pkg"], [])
            bins = [f for f in fl if f.startswith(("/usr/bin/", "/usr/sbin/")) and not f.endswith("/")]
            unit = any("/systemd/system/" in f and f.endswith(".service") for f in fl)
            if packages.protected_reason(r["pkg"]) or _SYSTEM_NAMES.match(r["pkg"]):
                r["kind"], r["kind_reason"] = "system", "part of the base system or desktop stack"
            elif r["pkg"] in _TOOL_SERVICES:
                r["kind"], r["kind_reason"] = "tool", "a service you run as a tool"
            elif unit:
                r["kind"], r["kind_reason"] = "system", "ships a system service"
            elif bins:
                r["kind"], r["kind_reason"] = "tool", "explicitly installed, ships commands"
            else:
                r["kind"], r["kind_reason"] = "system", "explicitly installed, ships no commands"
        else:
            r["kind"], r["kind_reason"] = "system", "installed as a dependency"


class Catalog:
    """records plus the lookup tables procs.py needs to attribute processes."""

    def __init__(self, records, skipped=(), errors=()):
        self.records, self.skipped, self.errors = records, list(skipped), list(errors)
        self.by_id = {r["id"]: r for r in records}
        self.by_class, self.by_stem, self.prefixes = {}, {}, []
        for r in records:
            for c in r["wm_classes"]:
                self.by_class.setdefault(c.lower(), r["id"])
            for x in r["launchers"]:
                stem = x["id"][:-8].lower()
                self.by_stem.setdefault(stem, r["id"])
            if r["app_id"]:
                self.by_stem.setdefault(r["app_id"].lower(), r["id"])
            if r["pkg"]:
                self.by_stem.setdefault(r["pkg"].lower(), r["id"])
            if r["source"] not in ("pacman", "foreign", "aur", "flatpak"):
                self.prefixes += [(p.rstrip("/"), r["id"]) for p in r["roots"]]
        self.prefixes.sort(key=lambda x: -len(x[0]))

    def stats(self):
        by_source, by_kind = {}, {}
        for r in self.records:
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
            if r["kind"] != "system":
                by_source[r["source"]] = by_source.get(r["source"], 0) + 1
        return {"total": len(self.records), "by_kind": by_kind, "apps_by_source": by_source}

    def find(self, name):
        """By id, package name, Flatpak id, launcher stem or (case-insensitive) display name."""
        if name in self.by_id:
            return self.by_id[name]
        low = name.lower()
        rid = self.by_stem.get(low)
        if rid:
            return self.by_id[rid]
        return next((r for r in self.records if r["name"].lower() == low), None)


def build():
    errors = []
    entries, skipped = read_entries()
    pkg_recs = {p["name"]: _pkg_rec(p) for p in packages.index().values()}
    recs = {f"pacman:{n}": r for n, r in pkg_recs.items()}

    # Flatpak records come from libflatpak, so an app with no launcher still appears.
    fp_refs = []
    if FP.AVAILABLE:
        fp_refs = FP.installed()
    else:
        errors.append("libflatpak typelib is missing: Flatpak apps are not listed")
    for f in fp_refs:
        if f["kind"] == "app":
            r = _blank(f"flatpak:{f['id']}", f["name"] or f["id"], "flatpak")
            r.update(app_id=f["id"], desc=f["summary"] or "", version=f["version"], ref=f["ref"],
                     scope=f["scope"], installed_ts=f["deployed_ts"], kind="graphical",
                     kind_reason="Flatpak application", managed_by="flatpak", removable_via="flatpak",
                     runtime=f["runtime"], icon=f["id"], path=f["deploy"],
                     url=None, install_reason=f"Flatpak ({f['scope']}, {f['origin']})")
            r["wm_classes"].append(f["id"])
        else:
            r = _blank(f"flatpak-rt:{f['ref']}", f["id"] + (f" ({f['branch']})" if f["branch"] else ""),
                       "flatpak")
            r.update(app_id=None, ref=f["ref"], scope=f["scope"], version=f["version"] or f["branch"],
                     desc="Flatpak runtime or extension, shared between apps", path=f["deploy"],
                     kind="system", kind_reason="shared Flatpak runtime", managed_by="flatpak",
                     installed_ts=f["deployed_ts"],
                     guidance="Runtimes go when no app needs them: uninstalling an app offers the ones "
                              "it leaves unused.")
            r["notes"].append("Shared runtime: not attributed to any single app.")
        r["size"] = {"value": f["size"], "kind": "exact", "note": "libflatpak installed size"}
        recs[r["id"]] = r

    # AppImages named by a user entry count even outside the usual folders.
    user_root = os.path.join(_paths.data_home(), "applications")
    named = []
    for e in entries.values():
        if e["path"].startswith(user_root) and e["argv"]:
            p = shutil.which(e["argv"][0]) or e["argv"][0]
            if os.path.isabs(p) and others.appimage_type(os.path.realpath(p)):
                named.append(os.path.realpath(p))
    for a in others.find_appimages(named):
        r = _blank(f"appimage:{a['path']}", a["name"], "appimage")
        r.update(path=a["path"], version=a["version"], kind="graphical", managed_by="the file itself",
                 kind_reason="AppImage (self-contained executable)", removable_via="trash",
                 roots=[a["path"]], exec=a["path"], guidance="Self-contained: removing it means "
                 "moving this one file, and any launcher pointing at it, to the Trash.")
        r["size"] = {"value": a["size"], "kind": "exact", "note": "file size"}
        try:
            r["installed_ts"] = int(os.stat(a["path"]).st_mtime)
        except OSError:
            pass
        if a["version"]:
            r["notes"].append("Name and version were read from the file name.")
        recs[r["id"]] = r

    # Attach each launcher to its owner.
    sys_entries = [e for e in entries.values() if not e["path"].startswith(user_root)
                   and not _flatpak_of(e)]
    owner_of = packages.owners([e["path"] for e in sys_entries])
    pending_user = []
    for e in entries.values():
        fid = _flatpak_of(e)
        if fid:
            rec = recs.get(f"flatpak:{fid}")
            if rec:
                rec["launchers"].append(_launcher(e))
                continue
            if not e["visible"]:
                continue
        if e["path"].startswith(user_root) or fid:
            pending_user.append(e)
            continue
        pkg = owner_of.get(e["path"])
        if pkg and f"pacman:{pkg}" in recs:
            recs[f"pacman:{pkg}"]["launchers"].append(_launcher(e))
        elif e["visible"]:
            r = _blank(f"user:{e['id']}", e["name"], "manual")
            r.update(desc=e["comment"], icon=e["icon"], exec=e["exec"], path=e["path"], kind="graphical",
                     kind_reason="launcher no package owns", managed_by="nothing (unowned launcher)",
                     guidance="No package owns this launcher file, so nothing can verify what removing it "
                              "would leave behind.", category=_category(e["categories"]))
            r["launchers"].append(_launcher(e))
            recs[r["id"]] = r

    # User entries: resolve what they start. Bins first, in one pacman call.
    bins = {}
    for e in pending_user:
        if e["argv"]:
            found = shutil.which(e["argv"][0])
            bins[e["id"]] = os.path.realpath(found) if found else None
    bin_owner = packages.owners([b for b in bins.values() if b])
    for e in pending_user:
        b = bins.get(e["id"])
        if b and f"appimage:{b}" in recs:
            recs[f"appimage:{b}"]["launchers"].append(_launcher(e))
            continue
        if not e["visible"]:                     # mime helpers: wine-extension-*, userapp-*, …
            continue
        base = os.path.basename(e["argv"][0]) if e["argv"] else ""
        pkg = bin_owner.get(b) if b else None
        if pkg and base not in _WINE_RUNNERS and f"pacman:{pkg}" in recs:
            recs[f"pacman:{pkg}"]["launchers"].append(_launcher(e))
            continue
        r = _blank(f"user:{e['id']}", e["name"], "user")
        r.update(desc=e["comment"], icon=e["icon"], exec=e["exec"], path=e["path"], kind="graphical",
                 kind_reason="your own launcher", managed_by="your launcher file",
                 category=_category(e["categories"]),
                 guidance="This is only a launcher file. Delete it by hand, or from a menu editor, if you "
                          "no longer want it; whatever it starts is not touched.")
        if not b:
            r["notes"].append("The program this launcher starts was not found.")
        r["launchers"].append(_launcher(e))
        recs[r["id"]] = r

    for r in recs.values():
        if r["launchers"]:
            _apply_launchers(r, entries)
    _classify_packages(list(recs.values()), entries)

    try:
        extra = others.discover()
    except Exception as e:                       # a scanner bug must not hide the whole catalog
        extra, _ = [], errors.append(f"other-source scan failed: {e}")
    for o in extra:
        r = _blank(f"other:{o['key']}", o["name"], o["source"])
        r.update(source_label=o["source_label"], desc=o["desc"], version=o["version"], kind=o["kind"],
                 kind_reason=f"installed through {o['source_label']}", managed_by=o["managed_by"],
                 guidance=o["guidance"], path=o["path"], roots=o["roots"])
        r["size"] = {"value": None, "kind": "pending", "note": "measured from disk on demand"}
        recs[r["id"]] = r

    records = sorted(recs.values(), key=lambda r: r["name"].lower())
    return Catalog(records, skipped, errors)


# ------------------------------------------------------------------ cache
_lock = threading.Lock()
_cached = {"sig": None, "cat": None}


def signature():
    """Cheap fingerprint of everything build() reads. Other-source trees are not walked;
    the Refresh button covers changes inside them."""
    parts = [packages.db_signature()]
    dirs = entry_dirs() + [os.path.join(_paths.home(), d) for d in others.APPIMAGE_DIRS]
    for p in dirs + ["/var/lib/flatpak/.changed", os.path.join(_paths.data_home(), "flatpak", ".changed")]:
        try:
            parts.append(os.stat(p).st_mtime_ns)
        except OSError:
            parts.append(None)
    return str(parts)


def get(refresh=False):
    sig = signature()
    with _lock:
        if not refresh and _cached["cat"] is not None and _cached["sig"] == sig:
            return _cached["cat"]
    if refresh:
        packages.invalidate()
        sig = signature()
    cat = build()
    with _lock:
        _cached.update(sig=sig, cat=cat)
    return cat
