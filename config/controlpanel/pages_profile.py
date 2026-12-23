"""Profile page: who you are on this machine — account identity, password, Git/SSH
identity for connecting elsewhere, quick links to the network/Bluetooth panels, and
the Arch system identity. Nothing here keeps state of its own; it re-reads the system
each time the page is shown, same as Network/Audio. The lock-screen picture is a
regular Setting in schema.py (same file, same apply="next-lock" as the wallpaper) —
LockAvatarRow below just points a second control at it (schema.find("avatar")) since
Profile is where you'd expect to change how you're pictured, without redefining the
Setting here."""

import os
import platform
import pwd
import secrets
import shutil
import socket
import subprocess
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

import backends as B  # noqa: E402
import schema as S  # noqa: E402
import vault as V  # noqa: E402
from pages_extra import _page_box, _section, _title  # noqa: E402
from pages_more import (LAUNCH, card, clear, confirm, in_terminal, in_thread,  # noqa: E402
                        kv, label, run, say, status_label)

SSH_DIR = os.path.expanduser("~/.ssh")
SSH_KEY_CANDIDATES = ("id_ed25519", "id_ecdsa", "id_rsa")


def _pwent():
    return pwd.getpwuid(os.getuid())


def _groups():
    return run(["id", "-Gn"])[1].split()


def _os_release():
    info = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            for line in fh:
                if "=" in line:
                    k, _, v = line.strip().partition("=")
                    info[k] = v.strip('"')
    except OSError:
        pass
    return info


def _existing_key():
    for name in SSH_KEY_CANDIDATES:
        pub = os.path.join(SSH_DIR, name + ".pub")
        if os.path.isfile(pub):
            return pub
    return None


class ProfilePage(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = _page_box()
        box.append(_title("Profile"))

        # -- Account ---------------------------------------------------------
        box.append(_section("Account"))
        pw = _pwent()
        c = card()
        kv(c, "User", pw.pw_name)
        kv(c, "Full name", pw.pw_gecos.split(",")[0] or pw.pw_name)
        kv(c, "UID", str(pw.pw_uid))
        kv(c, "Shell", pw.pw_shell)
        kv(c, "Home", pw.pw_dir)
        kv(c, "Groups", " ".join(_groups()))
        box.append(c)

        # -- Password ----------------------------------------------------------
        box.append(_section("Password"))
        c = card()
        row = Gtk.Box(spacing=10)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(label("Login password", "setting-label"))
        text.append(label("Opens a terminal running passwd — it asks for your current "
                          "password, then the new one twice.", "hint", wrap=True))
        row.append(text)
        btn = Gtk.Button(label="Change password…", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda _b: in_terminal("passwd"))
        row.append(btn)
        c.append(row)
        box.append(c)

        # -- Passwords (vault) ---------------------------------------------------
        box.append(_section("Passwords"))
        box.append(label("Site and app passwords you want to be able to look back up — "
                         "locked behind its own passphrase, separate from your login "
                         "password.", "hint", wrap=True))
        box.append(VaultSection())

        # -- Lock screen picture -------------------------------------------------
        box.append(_section("Profile picture (shown on the lock screen)"))
        box.append(LockAvatarRow())

        # -- Git identity ------------------------------------------------------
        box.append(_section("Git identity"))
        c = card()
        c.append(label("What your commits are signed with (~/.gitconfig).", "hint", wrap=True))
        grow = Gtk.Box(spacing=10)
        grow.append(label("Name", "metric-name", width_chars=9))
        self.git_name = Gtk.Entry(hexpand=True)
        grow.append(self.git_name)
        c.append(grow)
        grow = Gtk.Box(spacing=10)
        grow.append(label("Email", "metric-name", width_chars=9))
        self.git_email = Gtk.Entry(hexpand=True)
        grow.append(self.git_email)
        c.append(grow)
        row = Gtk.Box(spacing=10)
        save = Gtk.Button(label="Save")
        save.connect("clicked", lambda _b: self._save_git())
        row.append(save)
        self.git_status = status_label()
        row.append(self.git_status)
        c.append(row)
        box.append(c)
        self._load_git()

        # -- SSH key -----------------------------------------------------------
        box.append(_section("SSH key"))
        self.ssh_card = card()
        box.append(self.ssh_card)
        self._refresh_ssh()

        # -- Connections ---------------------------------------------------------
        box.append(_section("Connections"))
        c = card()
        c.append(label("Wi-Fi, Bluetooth and wired connections live on the Network page; "
                       "these open the same panels directly.", "hint", wrap=True))
        row = Gtk.Box(spacing=10)
        for text_, cmd in (("Wi-Fi panel", [LAUNCH, "wifi"]), ("Bluetooth panel", [LAUNCH, "bt"]),
                          ("Connection editor", ["nm-connection-editor"])):
            if cmd[0] != LAUNCH and not shutil.which(cmd[0]):
                continue
            b = Gtk.Button(label=text_)
            b.connect("clicked", lambda _b, cc=cmd: subprocess.Popen(
                cc, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            row.append(b)
        c.append(row)
        box.append(c)

        # -- Arch identity -------------------------------------------------------
        box.append(_section("Arch identity"))
        c = card()
        osr = _os_release()
        kv(c, "Hostname", socket.gethostname())
        kv(c, "OS", osr.get("PRETTY_NAME", "Arch Linux"))
        kv(c, "Kernel", platform.release())
        kv(c, "Architecture", platform.machine())
        box.append(c)

        self.set_child(box)

    # -- git -------------------------------------------------------------------
    def _load_git(self):
        self.git_name.set_text(run(["git", "config", "--global", "user.name"])[1].strip())
        self.git_email.set_text(run(["git", "config", "--global", "user.email"])[1].strip())

    def _save_git(self):
        name, email = self.git_name.get_text().strip(), self.git_email.get_text().strip()
        say(self.git_status, "saving…")
        in_thread(lambda: self._write_git(name, email), lambda _r: say(self.git_status, "✓ saved", "ok"))

    def _write_git(self, name, email):
        for key, val in (("user.name", name), ("user.email", email)):
            if val:
                run(["git", "config", "--global", key, val])
        return True

    # -- ssh ---------------------------------------------------------------------
    def _refresh_ssh(self):
        clear(self.ssh_card)
        pub = _existing_key()
        if not pub:
            self.ssh_card.append(label("No SSH key found in ~/.ssh.", "hint"))
            row = Gtk.Box(spacing=10)
            gen = Gtk.Button(label="Generate key…")
            gen.connect("clicked", lambda _b: self._gen_ssh())
            row.append(gen)
            self.ssh_card.append(row)
            return
        try:
            with open(pub, encoding="utf-8") as fh:
                key_text = fh.read().strip()
        except OSError as e:
            key_text = f"could not read {pub}: {e}"
        kv(self.ssh_card, "Key", os.path.basename(pub))
        self.ssh_card.append(label(key_text, "metric-value", wrap=True, selectable=True))
        row = Gtk.Box(spacing=10)
        copy = Gtk.Button(label="Copy public key")
        copy.connect("clicked", lambda _b, t=key_text: self._copy(t))
        row.append(copy)
        self.ssh_status = status_label()
        row.append(self.ssh_status)
        self.ssh_card.append(row)

    def _copy(self, text):
        if shutil.which("wl-copy"):
            subprocess.run(["wl-copy"], input=text, text=True)
            say(self.ssh_status, "✓ copied", "ok")
        else:
            say(self.ssh_status, "wl-copy not found", "err")

    def _gen_ssh(self):
        comment = f"{_pwent().pw_name}@{socket.gethostname()}"
        confirm(self, "Generate a new SSH key?",
                "Opens a terminal running ssh-keygen (ed25519). You'll be asked where to "
                "save it (default is fine) and for an optional passphrase.",
                ["Cancel", "Generate"],
                lambda _i: in_terminal(f"ssh-keygen -t ed25519 -C {comment}", self._refresh_ssh))


class VaultSection(Gtk.Stack):
    """First run: choose a master passphrase and it creates vault.enc empty. Later
    runs: enter that passphrase to decrypt it. The key and decrypted entries live
    only in this widget's memory — "Lock vault" (or leaving/relocking Profile, which
    throws this whole widget away) drops them; nothing decrypted ever touches disk."""

    def __init__(self):
        super().__init__(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.key = self.salt = None
        self.entries = []
        if V.exists():
            self.add_named(self._build_locked(), "locked")
            self.set_visible_child_name("locked")
        else:
            self.add_named(self._build_setup(), "setup")
            self.set_visible_child_name("setup")

    # -- first run: create -----------------------------------------------------
    def _build_setup(self):
        c = card()
        c.append(label("No vault yet here. Pick a passphrase for it — this is not your "
                       "login password, it only encrypts this file.", "hint", wrap=True))
        self.setup_pw = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="New passphrase")
        c.append(self.setup_pw)
        self.setup_pw2 = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Confirm")
        self.setup_pw2.connect("activate", lambda _e: self._do_create())
        c.append(self.setup_pw2)
        btn = Gtk.Button(label="Create vault")
        btn.add_css_class("primary")
        btn.connect("clicked", lambda _b: self._do_create())
        c.append(btn)
        self.setup_status = status_label()
        c.append(self.setup_status)
        return c

    def _do_create(self):
        p1, p2 = self.setup_pw.get_text(), self.setup_pw2.get_text()
        if len(p1) < 8:
            say(self.setup_status, "at least 8 characters", "err")
            return
        if p1 != p2:
            say(self.setup_status, "passphrases don't match", "err")
            return
        say(self.setup_status, "creating…")
        in_thread(lambda: V.create(p1), self._created)

    def _created(self, res):
        self.key, self.salt, self.entries = res
        self.add_named(self._build_content(), "content")
        self.set_visible_child_name("content")

    # -- returning: unlock -------------------------------------------------------
    def _build_locked(self):
        c = card()
        c.append(label("Passwords vault is locked.", "setting-label"))
        self.unlock_pw = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Vault passphrase")
        self.unlock_pw.connect("activate", lambda _e: self._do_unlock())
        c.append(self.unlock_pw)
        btn = Gtk.Button(label="Unlock vault")
        btn.connect("clicked", lambda _b: self._do_unlock())
        c.append(btn)
        self.lock_status = status_label()
        c.append(self.lock_status)
        return c

    def _do_unlock(self):
        p = self.unlock_pw.get_text()
        say(self.lock_status, "checking…")
        in_thread(lambda: self._try_unlock(p), self._unlocked)

    def _try_unlock(self, p):
        try:
            return V.unlock(p)
        except V.VaultError as e:
            return e

    def _unlocked(self, res):
        if isinstance(res, Exception):
            say(self.lock_status, "✗ wrong passphrase", "err")
            self.unlock_pw.set_text("")
            return
        self.key, self.salt, self.entries = res
        self.unlock_pw.set_text("")
        if self.get_child_by_name("content") is None:
            self.add_named(self._build_content(), "content")
        else:
            self._refresh_list()
        self.set_visible_child_name("content")

    # -- unlocked: the list --------------------------------------------------------
    def _build_content(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        top = Gtk.Box(spacing=10)
        self.count_lbl = label("", "hint", hexpand=True)
        top.append(self.count_lbl)
        add_btn = Gtk.Button(label="Add…")
        add_btn.connect("clicked", lambda _b: self._open_form(None))
        top.append(add_btn)
        pass_btn = Gtk.Button(label="Change passphrase…")
        pass_btn.connect("clicked", lambda _b: self._open_passphrase_form())
        top.append(pass_btn)
        lock_btn = Gtk.Button(label="Lock vault")
        lock_btn.connect("clicked", lambda _b: self._relock())
        top.append(lock_btn)
        del_btn = Gtk.Button(label="Delete vault…")
        del_btn.add_css_class("destructive-action")
        del_btn.connect("clicked", lambda _b: self._delete_vault())
        top.append(del_btn)
        box.append(top)
        self.vault_status = status_label()
        box.append(self.vault_status)
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.list_box)
        self._refresh_list()
        return box

    def _refresh_list(self):
        self.count_lbl.set_text(f"{len(self.entries)} saved")
        clear(self.list_box)
        if not self.entries:
            self.list_box.append(label("Nothing saved yet.", "hint"))
        for e in sorted(self.entries, key=lambda e: e["site"].lower()):
            self.list_box.append(self._entry_row(e))

    def _entry_row(self, e):
        c = card()
        row = Gtk.Box(spacing=10)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        left.append(label(e["site"], "setting-label"))
        left.append(label(e["username"] or "—", "hint"))
        row.append(left)
        reveal = label("••••••••", "metric-value")
        row.append(reveal)
        show_btn = Gtk.ToggleButton(label="Show")

        def toggled(b, ent=e, rv=reveal):
            rv.set_text(ent["password"] if b.get_active() else "••••••••")
            b.set_label("Hide" if b.get_active() else "Show")
        show_btn.connect("toggled", toggled)
        row.append(show_btn)
        copy_btn = Gtk.Button(label="Copy")
        copy_btn.connect("clicked", lambda _b, pw=e["password"]: self._copy(pw))
        row.append(copy_btn)
        edit_btn = Gtk.Button(label="Edit")
        edit_btn.connect("clicked", lambda _b, ent=e: self._open_form(ent))
        row.append(edit_btn)
        del_btn = Gtk.Button(label="Delete")
        del_btn.connect("clicked", lambda _b, ent=e: self._delete(ent))
        row.append(del_btn)
        c.append(row)
        if e.get("notes"):
            c.append(label(e["notes"], "hint", wrap=True))
        return c

    def _copy(self, pw):
        if shutil.which("wl-copy"):
            subprocess.run(["wl-copy"], input=pw, text=True)

    # -- change master passphrase ----------------------------------------------
    def _open_passphrase_form(self):
        win = Gtk.Window(transient_for=self.get_root(), modal=True,
                         title="Change vault passphrase", default_width=340, resizable=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
        box.append(label(f"Re-encrypts all {len(self.entries)} saved entries under a new "
                         "passphrase — the old one stops working immediately.",
                         "hint", wrap=True))
        box.append(label("New passphrase", "metric-name"))
        new_pw = Gtk.PasswordEntry(show_peek_icon=True)
        box.append(new_pw)
        box.append(label("Confirm", "metric-name"))
        new_pw2 = Gtk.PasswordEntry(show_peek_icon=True)
        box.append(new_pw2)
        status = status_label()
        box.append(status)

        btn_row = Gtk.Box(spacing=10, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: win.close())
        save_btn = Gtk.Button(label="Change")
        save_btn.add_css_class("primary")

        def do_save(_b):
            p1, p2 = new_pw.get_text(), new_pw2.get_text()
            if len(p1) < 8:
                say(status, "at least 8 characters", "err")
                return
            if p1 != p2:
                say(status, "passphrases don't match", "err")
                return
            save_btn.set_sensitive(False)
            cancel.set_sensitive(False)
            say(status, "re-encrypting…")
            in_thread(lambda: V.rekey(p1, self.entries), lambda res: self._rekeyed(res, win))
        new_pw2.connect("activate", do_save)
        save_btn.connect("clicked", do_save)
        btn_row.append(cancel)
        btn_row.append(save_btn)
        box.append(btn_row)
        win.set_child(box)
        win.present()

    def _rekeyed(self, res, win):
        self.key, self.salt = res
        win.close()
        say(self.vault_status, "✓ passphrase changed", "ok")

    def _relock(self):
        self.key = self.salt = None
        self.entries = []
        content = self.get_child_by_name("content")
        if content is not None:
            self.remove(content)
        if self.get_child_by_name("locked") is None:
            self.add_named(self._build_locked(), "locked")
        self.set_visible_child_name("locked")

    def _delete_vault(self):
        confirm(self, "Delete the whole vault?",
                f"All {len(self.entries)} saved entries and vault.enc itself will be "
                "removed. This cannot be undone — there is no backup.",
                ["Cancel", "Delete"], lambda _i: self._do_delete_vault())

    def _do_delete_vault(self):
        V.delete()
        self.key = self.salt = None
        self.entries = []
        for name in ("content", "locked"):
            child = self.get_child_by_name(name)
            if child is not None:
                self.remove(child)
        self.add_named(self._build_setup(), "setup")
        self.set_visible_child_name("setup")

    # -- add / edit form ------------------------------------------------------------
    def _open_form(self, entry):
        win = Gtk.Window(transient_for=self.get_root(), modal=True,
                         title="Edit entry" if entry else "Add entry",
                         default_width=380, resizable=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)

        def field(lab, text=""):
            box.append(label(lab, "metric-name"))
            e = Gtk.Entry(text=text)
            box.append(e)
            return e

        site = field("Site / app", entry["site"] if entry else "")
        user = field("Username / email", entry["username"] if entry else "")
        box.append(label("Password", "metric-name"))
        pw_row = Gtk.Box(spacing=6)
        pw = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True,
                               text=entry["password"] if entry else "")
        gen = Gtk.Button(label="Generate")
        gen.connect("clicked", lambda _b: pw.set_text(secrets.token_urlsafe(16)))
        pw_row.append(pw)
        pw_row.append(gen)
        box.append(pw_row)
        notes = field("Notes (optional)", entry.get("notes", "") if entry else "")

        btn_row = Gtk.Box(spacing=10, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: win.close())
        save_btn = Gtk.Button(label="Save")
        save_btn.add_css_class("primary")

        def do_save(_b):
            s = site.get_text().strip()
            if not s:
                return
            if entry:
                entry.update(site=s, username=user.get_text().strip(), password=pw.get_text(),
                             notes=notes.get_text().strip(), updated=time.strftime("%Y-%m-%d"))
            else:
                self.entries.append({"id": secrets.token_hex(6), "site": s,
                                     "username": user.get_text().strip(),
                                     "password": pw.get_text(), "notes": notes.get_text().strip(),
                                     "updated": time.strftime("%Y-%m-%d")})
            self._persist()
            self._refresh_list()
            win.close()
        save_btn.connect("clicked", do_save)
        btn_row.append(cancel)
        btn_row.append(save_btn)
        box.append(btn_row)
        win.set_child(box)
        win.present()

    def _delete(self, entry):
        confirm(self, "Delete this entry?",
                f"{entry['site']} ({entry['username'] or 'no username'}) will be removed "
                "from the vault. This cannot be undone.",
                ["Cancel", "Delete"], lambda _i: self._do_delete(entry))

    def _do_delete(self, entry):
        self.entries = [e for e in self.entries if e["id"] != entry["id"]]
        self._persist()
        self._refresh_list()

    def _persist(self):
        in_thread(lambda: V.save(self.salt, self.key, self.entries), lambda _r: None)


class LockAvatarRow(Gtk.Box):
    """Surfaces the lock screen's avatar picture here on Profile too — it's declared
    once in schema.py (id="avatar", kind="file", apply="next-lock") under Lock and
    idle -> Lock screen appearance; this just points a second control at the same
    Setting rather than redefining it (schema.find()).

    Picking the image is entirely on you: this opens the ordinary GTK file dialog
    and writes only the path you choose into hyprlock.conf's image block — nothing
    here generates, crops, resizes or auto-selects a picture. apply="next-lock"
    means the write only takes effect the *next* time the screen locks, never the
    live hyprlock instance, so a bad or missing file can't crash a lock screen
    that's already on screen."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.st = S.find("avatar")
        c = card()
        c.append(label("Circular photo shown above the password field on the lock "
                       "screen. Takes effect the next time the screen locks.",
                       "hint", wrap=True))
        row = Gtk.Box(spacing=6)
        self.entry = Gtk.Entry(hexpand=True, editable=False)
        btn = Gtk.Button(label="Choose…")
        btn.connect("clicked", self._pick)
        row.append(self.entry)
        row.append(btn)
        c.append(row)
        self.status = status_label()
        c.append(self.status)
        self.append(c)
        self._load()

    def _load(self):
        try:
            self.entry.set_text(self.st.backend.get())
        except Exception as e:  # noqa: BLE001 — surfaced to the row, never raised
            say(self.status, f"unavailable: {e}", "err")

    def _pick(self, _b):
        flt = Gtk.FileFilter()
        flt.set_name("Images")
        flt.add_mime_type("image/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg = Gtk.FileDialog(title="Lock screen picture", filters=filters)

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            if path.startswith(os.path.expanduser("~") + "/"):
                path = "~" + path[len(os.path.expanduser("~")):]
            self.entry.set_text(path)
            self._save(path)

        dlg.open(self.get_root(), None, done)

    def _save(self, path):
        say(self.status, "saving…")
        in_thread(lambda: self._write(path), lambda msg: say(self.status, msg,
                  "err" if msg.startswith("✗") else "ok"))

    def _write(self, path):
        try:
            self.st.backend.set(path)
        except Exception as e:  # noqa: BLE001 — surfaced, never crashes the window
            return f"✗ {e}"
        return "✓ " + B.ACTIONS[self.st.apply]()


class ProfileGate(Gtk.Stack):
    """Locks the Profile page behind your own login password, asked fresh every time,
    with the same inline Gtk.PasswordEntry field the Vault section below uses for its
    own passphrase — not a spawned terminal (the first version used `foot -e ... sudo
    -v`, which meant a whole extra window just to type one password).

    `sudo -k` first drops any cached sudo timestamp, then the password goes to
    `sudo -S -v` over stdin (never as a command-line argument, so it never shows up
    in `ps`) — that only validates it, it runs no command as root. A password held in
    a GTK Entry is the same trust model this app already uses for the vault
    passphrase, and it's the standard way native login/unlock prompts work (hyprlock,
    the polkit agent); the earlier terminal version was chosen to avoid exactly this,
    but pushing a full window open just to check one password was worse UX for a
    marginal difference in exposure. An even earlier attempt used `pkexec true`, which
    was dropped for its own reason: polkit's "keep authorization" cache meant any
    *other* recent privileged action in the app (cache clean, snapshot, CPU toggle)
    silently satisfied it with no prompt at all. Re-locks whenever the page is left,
    so leaving and coming back asks again."""

    def __init__(self):
        super().__init__(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.add_named(self._build_lock(), "locked")
        self.set_visible_child_name("locked")
        self.connect("unmap", lambda *_: self._relock())

    def _build_lock(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, vexpand=True)
        box.append(label("Profile is locked", "page-title"))
        box.append(label("Contains your account, password, stored site passwords, Git "
                         "and SSH identity.", "hint"))
        self.pw_entry = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Password",
                                          halign=Gtk.Align.CENTER, width_chars=22)
        self.pw_entry.connect("activate", lambda _e: self._unlock())
        box.append(self.pw_entry)
        self.btn = Gtk.Button(label="Unlock…")
        self.btn.add_css_class("primary")
        self.btn.set_halign(Gtk.Align.CENTER)
        self.btn.connect("clicked", lambda _b: self._unlock())
        box.append(self.btn)
        self.status = status_label()
        self.status.set_halign(Gtk.Align.CENTER)
        box.append(self.status)
        return box

    def _unlock(self):
        pw = self.pw_entry.get_text()
        if not pw:
            return
        self.btn.set_sensitive(False)
        self.pw_entry.set_sensitive(False)
        say(self.status, "checking…")
        in_thread(lambda: self._check(pw), self._auth_done)

    def _check(self, pw):
        subprocess.run(["sudo", "-k"], capture_output=True)
        r = subprocess.run(["sudo", "-S", "-v"], input=pw + "\n", text=True,
                           capture_output=True, timeout=15)
        return r.returncode == 0

    def _auth_done(self, ok):
        self.btn.set_sensitive(True)
        self.pw_entry.set_sensitive(True)
        self.pw_entry.set_text("")
        if ok:
            say(self.status, "")
            page = ProfilePage()
            self.add_named(page, "content")
            self.set_visible_child_name("content")
        else:
            say(self.status, "wrong password", "err")

    def _relock(self):
        old = self.get_child_by_name("content")
        if old is not None:
            self.remove(old)
        self.set_visible_child_name("locked")
        say(self.status, "")
