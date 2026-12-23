"""Home — the screen Settings opens on: a user card, then the pages as tiles in groups.

The card (2026-12-13, round 2): on the left who you are (avatar, name, user@host; click → Profile)
with three quick actions under it; on the right an info box made of the same lines, icons and
colours as the terminal's fastfetch box (Settings › Terminal edits those lines), plus the current
look. Values are read in Python, never by running fastfetch; uptime and memory refresh every 5 s
in a worker thread while Home is on screen (map / unmap). Nothing comes from the password vault:
the card only opens Profile, which keeps its own lock.

Below the card, schema.SECTIONS as cards, three per row, no group headings (2026-12-13, round 4).
A card fills a third of the width and its share of the window's height: a header button (glyph +
section name; opens the section's first page) and one button per page of the section, so every
page is one click from Home. The grid is row- and column-homogeneous and vexpands, so the cards
use the space under the user card instead of leaving it empty; on a short window the page
scrolls."""

import os
import platform
import pwd
import socket
import subprocess
import threading
from html import escape

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

import schema as S  # noqa: E402

POLL_MS = 5000
COLUMNS = 3
AVATAR = 96                          # px, the round picture on the card
LIVE = ("uptime", "mem")             # info lines re-read while Home is shown


# ---------------------------------------------------------------------- facts (no GTK)
def _name():
    pw = pwd.getpwuid(os.getuid())
    full = (pw.pw_gecos or "").split(",")[0].strip()
    return full or pw.pw_name, pw.pw_name


def _os_name():
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return "Linux"


def _plural(n, word):
    return f"{n} {word}{'s' if n > 1 else ''}"          # procps: "0 minute", "1 hour", "2 hours"


def _uptime():
    """Worded exactly like `uptime -p` (procps, what the terminal box shows): weeks / days /
    hours when not 0, minutes always: '3 hours, 54 minutes', '4 hours, 0 minute'."""
    try:
        with open("/proc/uptime", encoding="utf-8") as fh:
            mins = int(float(fh.read().split()[0])) // 60
    except (OSError, ValueError, IndexError):
        return "?"
    w, rest = divmod(mins, 7 * 1440)
    d, rest = divmod(rest, 1440)
    h, m = divmod(rest, 60)
    parts = [_plural(n, u) for n, u in ((w, "week"), (d, "day"), (h, "hour")) if n]
    return ", ".join(parts + [_plural(m, "minute")])


def _mem():
    """Used / total like the terminal box (`free -m`: used = total - available)."""
    kb = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                k, _, v = line.partition(":")
                kb[k] = int(v.split()[0])
        total, avail = kb["MemTotal"], kb["MemAvailable"]
    except (OSError, KeyError, ValueError, IndexError):
        return "?"
    g = 1024 * 1024
    return f"{(total - avail) / g:.2f} GiB / {total / g:.2f} GiB"


def _flatpaks():
    """Installed Flatpak refs as `flatpak list` counts them (fastfetch adds these to pkgs):
    <base>/{app,runtime}/<name>/<arch>/<branch>, without the `current` links and .Locale/.Debug."""
    n = 0
    for base in ("/var/lib/flatpak", os.path.expanduser("~/.local/share/flatpak")):
        for kind in ("app", "runtime"):
            try:
                names = list(os.scandir(os.path.join(base, kind)))
            except OSError:
                continue
            for name in names:
                if name.name.endswith((".Locale", ".Debug")) or not name.is_dir():
                    continue
                try:
                    for arch in os.scandir(name.path):
                        if arch.name != "current" and arch.is_dir():
                            n += sum(1 for b in os.scandir(arch.path) if b.is_dir())
                except OSError:
                    pass
    return n


def _pkgs():
    try:
        pac = sum(1 for e in os.scandir("/var/lib/pacman/local") if e.is_dir())
    except OSError:
        return "?"
    return str(pac + _flatpaks())


def _look():
    try:
        import themes
        return themes.theme_meta(themes.current()).get("name", "")
    except Exception:          # themes broken or missing: the row says so
        return "?"


VALUES = {
    "kernel": platform.release,
    "uptime": _uptime,
    "shell": lambda: os.path.basename(pwd.getpwuid(os.getuid()).pw_shell or "") or "?",
    "mem": _mem,
    "pkgs": _pkgs,
    "user": lambda: pwd.getpwuid(os.getuid()).pw_name,
    "hname": socket.gethostname,
    "distro": _os_name,
    "look": _look,
}


def info_lines():
    """The terminal box's lines, in its order: [{id, icon, label, colours{icon,label,value} as
    'rrggbb' or None}]. Custom lines keep their own text (id None, 'text'); hand-written raw
    modules are skipped. If config.jsonc can't be read: the shipped catalog. 'look' is added."""
    import terminal_design as T
    try:
        state = T.read_fetch()
        lines = state["lines"]
    except Exception:
        lines = [{"kind": "builtin", "id": i, "on": True, "colours": T.original_colours(i)}
                 for i in T.CATALOG_IDS]
    try:
        pal, consts = T.foot_palette(), T.read_constants()
    except Exception:
        pal, consts = {}, []

    def hx(c):
        try:
            return T.colour_hex(c, pal, consts) if c else None
        except Exception:
            return None

    out = []
    for ln in lines:
        cols = ln.get("colours") or {}
        if ln.get("kind") == "builtin" and ln.get("on"):
            part = T.CATALOG_PARTS.get(ln["id"])
            if not part:
                continue
            out.append({"id": ln["id"], "icon": part["icon"].strip(), "label": part["label"].strip()})
        elif ln.get("kind") == "custom":
            out.append({"id": None, "icon": ln["icon"], "label": ln["label"], "text": ln["text"]})
        else:
            continue
        # a colour the terminal sets is used as is; an unset one (the terminal's key colour, or
        # plain text) is the window's own text colour here: the key colour is foot's near-white,
        # which vanished on a light look (seen under Daylight, 2026-12-13)
        out[-1]["colours"] = {k: hx(cols.get(k)) for k in ("icon", "label", "value")}
    out.append({"id": "look", "icon": "", "label": "look",
                "colours": {"icon": None, "label": None, "value": None}})
    return out


def info_values(ids):
    out = {}
    for i in ids:
        fn = VALUES.get(i)
        try:
            out[i] = fn() if fn else "?"
        except Exception:      # noqa: BLE001  one broken source must not blank the box
            out[i] = "?"
    return out


def avatar_path():
    """The lock-screen picture (hyprlock's image path), the same one Profile edits."""
    try:
        p = S.find("avatar").backend.get()
    except Exception:
        return None
    p = os.path.expanduser(os.path.expandvars(str(p).strip()))
    return p if p and os.path.isfile(p) else None


def _avatar_texture(path, px):
    """The centre square of the picture, scaled to px: a texture, or None (no file / unreadable)."""
    if not path:
        return None
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file(path)
        w, h = pb.get_width(), pb.get_height()
        side = min(w, h)
        sq = pb.new_subpixbuf((w - side) // 2, (h - side) // 2, side, side)
        return Gdk.Texture.new_for_pixbuf(sq.scale_simple(px, px, GdkPixbuf.InterpType.BILINEAR))
    except Exception:  # noqa: BLE001  (a broken picture falls back to initials)
        return None


def _markup(text, colour):
    t = escape(str(text))
    return f'<span foreground="#{colour}">{t}</span>' if colour else t


# ---------------------------------------------------------------------- widgets
class HomePage(Gtk.ScrolledWindow):
    """open_page(name, view=None) switches the window's stack; on_snapshot opens Snapshots with
    its comment box focused (never runs Timeshift itself)."""

    def __init__(self, open_page, on_snapshot, others=()):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.open_page, self.on_snapshot = open_page, on_snapshot
        self._timer, self._busy = 0, False
        self.add_css_class("home")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=16, margin_bottom=20, margin_start=28, margin_end=28)
        box.append(self._card())
        # one card per section, no headings, filling the rest of the window; pages the schema
        # forgot get an "Other" card
        grid = Gtk.Grid(column_homogeneous=True, row_homogeneous=True, column_spacing=16,
                        row_spacing=16, margin_top=4, vexpand=True)
        cards = [(sec, glyph, [(p, g, lab) for p, g, lab in pages])
                 for sec, glyph, _blurb, pages in S.SECTIONS]
        if others:
            cards.append(("Other", "\uf128", [(p, "\uf128", p) for p in others]))
        self.tiles = []
        for i, (sec, glyph, pages) in enumerate(cards):
            card = self._tile(sec, glyph, pages)
            self.tiles.append(card)
            grid.attach(card, i % COLUMNS, i // COLUMNS, 1, 1)
        self.grid = grid
        box.append(grid)
        self.box = box
        self.set_child(box)
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    # -- user card -------------------------------------------------------------
    def _card(self):
        card = Gtk.Box(spacing=24)
        card.add_css_class("setting")
        card.add_css_class("home-card")

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, hexpand=True,
                       valign=Gtk.Align.CENTER)
        self.id_btn = Gtk.Button(halign=Gtk.Align.START)
        self.id_btn.add_css_class("home-id")
        self.id_btn.set_tooltip_text("Profile: account, Git/SSH identity, password vault")
        self.id_btn.connect("clicked", lambda _b: self.open_page(S.PROFILE_PAGE))
        idb = Gtk.Box(spacing=18)
        self.avatar = Gtk.Box(valign=Gtk.Align.CENTER, overflow=Gtk.Overflow.HIDDEN)
        self.avatar.add_css_class("home-avatar")
        self.avatar.set_size_request(AVATAR, AVATAR)
        idb.append(self.avatar)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER)
        full, user = _name()
        self.name_l = Gtk.Label(label=full, xalign=0)
        self.name_l.add_css_class("home-name")
        text.append(self.name_l)
        who = Gtk.Label(label=f"{user}@{socket.gethostname()}", xalign=0)
        who.add_css_class("tag")
        who.add_css_class("home-who")
        text.append(who)
        idb.append(text)
        self.id_btn.set_child(idb)
        left.append(self.id_btn)

        acts = Gtk.Box(spacing=8)
        for glyph, label, tip, fn in (
                ("", "Lock now", "lock the screen (hyprlock)", self._lock_now),
                ("", "Take snapshot", "opens Snapshots with the comment box ready",
                 lambda: self.on_snapshot()),
                ("", "Open Looks", "theme, colours and wallpaper (SUPER+SHIFT+W)",
                 self._open_looks)):
            b = Gtk.Button()
            b.add_css_class("home-action")
            b.set_tooltip_text(tip)
            b.set_child(self._glyph_text(glyph, label))
            b.connect("clicked", lambda _b, f=fn: f())
            acts.append(b)
        left.append(acts)
        card.append(left)

        card.append(self._info_box())
        return card

    def _info_box(self):
        """Rows like the terminal's fastfetch box: icon · label · value, in its colours."""
        box = Gtk.Grid(column_spacing=14, row_spacing=3, valign=Gtk.Align.CENTER)
        box.add_css_class("home-info")
        box.set_tooltip_text("The terminal's info box (Settings › Terminal sets its lines)")
        self.info, self.info_ids = {}, []
        for r, ln in enumerate(info_lines()):
            c = ln["colours"]
            icon = Gtk.Label(xalign=0.5)
            icon.set_markup(_markup(ln["icon"], c["icon"]))
            icon.add_css_class("home-info-icon")
            label = Gtk.Label(xalign=0)
            label.set_markup(_markup(ln["label"], c["label"]))
            label.add_css_class("home-info-label")
            value = Gtk.Label(xalign=1, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                              max_width_chars=28, width_chars=22)
            value.add_css_class("home-info-value")
            for col, w in enumerate((icon, label, value)):
                box.attach(w, col, r, 1, 1)
            if ln["id"]:
                self.info[ln["id"]] = (value, c["value"])
                self.info_ids.append(ln["id"])
                value.set_text("…")
            else:                                   # a custom line: its own fixed text
                value.set_markup(_markup(ln.get("text", ""), c["value"]))
        return box

    @staticmethod
    def _glyph_text(glyph, text):
        row = Gtk.Box(spacing=8)
        g = Gtk.Label(label=glyph)
        g.add_css_class("tag")
        g.add_css_class("home-action-glyph")
        row.append(g)
        row.append(Gtk.Label(label=text, xalign=0))
        return row

    def _set_avatar(self):
        child = self.avatar.get_first_child()
        if child is not None:
            self.avatar.remove(child)
        tex = _avatar_texture(avatar_path(), AVATAR * max(1, self.get_scale_factor()))
        if tex is not None:
            # Gtk.Picture asks for the image's own size (a 400 px photo made the card huge);
            # a square crop shown by Gtk.Image at a fixed pixel size stays at AVATAR px
            img = Gtk.Image.new_from_paintable(tex)
            img.set_pixel_size(AVATAR)
            self.avatar.append(img)
            self.avatar.remove_css_class("initials")
        else:                                     # no picture set: initials in the circle
            words = self.name_l.get_text().split()
            ini = "".join(w[0] for w in words[:2]).upper() or "?"
            lab = Gtk.Label(label=ini, hexpand=True, halign=Gtk.Align.CENTER)
            lab.add_css_class("home-initials")
            self.avatar.append(lab)
            self.avatar.add_css_class("initials")

    def _lock_now(self):
        cmd = S.find("locknow").cmd
        subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)

    @staticmethod
    def _open_looks():
        subprocess.Popen([S.LOOKS], start_new_session=True, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)

    # -- tiles -----------------------------------------------------------------
    def _tile(self, section, glyph, pages):
        """A section card: header button + one button per page. card.page_name = the section,
        card.head = the header button, card.subs = [(page_id, button)]."""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("home-tile")
        card.page_name = section
        head = Gtk.Button(hexpand=True)
        head.add_css_class("home-tile-head")
        head.set_tooltip_text(f"Open {section}")
        row = Gtk.Box(spacing=14)
        g = Gtk.Label(label=glyph, valign=Gtk.Align.CENTER)
        g.add_css_class("tag")                   # the look's accent colour
        g.add_css_class("home-glyph")
        row.append(g)
        t = Gtk.Label(label=section, xalign=0, hexpand=True, valign=Gtk.Align.CENTER)
        t.add_css_class("setting-label")
        t.add_css_class("home-tile-title")
        row.append(t)
        n = Gtk.Label(label=f"{len(pages)} pages" if len(pages) != 1 else "1 page",
                      valign=Gtk.Align.CENTER)
        n.add_css_class("hint")
        row.append(n)
        head.set_child(row)
        head.connect("clicked", lambda _b: self.open_page(section))
        card.append(head)
        card.head = head
        sep = Gtk.Separator()
        sep.add_css_class("home-tile-sep")
        card.append(sep)
        card.subs = []
        for page, pglyph, label in pages:
            b = Gtk.Button()
            b.add_css_class("home-sub")
            b.set_tooltip_text(f"{section} › {label}")
            r = Gtk.Box(spacing=12)
            pg = Gtk.Label(label=pglyph, valign=Gtk.Align.CENTER)
            pg.add_css_class("tag")
            pg.add_css_class("home-sub-glyph")
            r.append(pg)
            r.append(Gtk.Label(label=label, xalign=0, hexpand=True,
                               ellipsize=Pango.EllipsizeMode.END))
            ch = Gtk.Label(label="\uf054", valign=Gtk.Align.CENTER)
            ch.add_css_class("home-sub-chevron")
            r.append(ch)
            b.set_child(r)
            b.connect("clicked", lambda _b, p=page: self.open_page(p))
            card.append(b)
            card.subs.append((page, b))
        return card

    def focus_first_tile(self):
        if self.tiles:
            self.tiles[0].head.grab_focus()

    # -- live parts ------------------------------------------------------------
    def _start(self):
        self._set_avatar()
        self._poll(self.info_ids)                # everything once on show …
        if not self._timer:                      # … then only what changes
            self._timer = GLib.timeout_add(POLL_MS, self._poll)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _poll(self, ids=None):
        if not self._busy:
            self._busy = True
            want = [i for i in (ids or LIVE) if i in self.info]
            threading.Thread(target=self._read, args=(want,), daemon=True).start()
        return True

    def _read(self, ids):
        try:
            data = info_values(ids)
        except Exception:  # noqa: BLE001  (GLib drops a callback that raises)
            data = {}
        GLib.idle_add(self._show, data)

    def _show(self, data):
        self._busy = False
        for i, text in data.items():
            try:
                lab, colour = self.info[i]
                lab.set_markup(_markup(text, colour))
            except Exception:  # noqa: BLE001
                pass
        return False
