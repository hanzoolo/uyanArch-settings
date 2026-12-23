# uyanArch · Settings

**SUPER+I**: a GTK4 settings app for a Hyprland desktop, plus the **theme engine** that keeps every tool's colours in step. The native config files stay the source of truth: Settings reads them, edits only the line it means to, and backs up the file first.

![Settings home](docs/screenshots/home.jpg)

<p align="center">
  <img src="docs/screenshots/home-cyberpunk.jpg" width="49%" alt="Settings in the Cyberpunk look">
  <img src="docs/screenshots/looks-daylight.jpg" width="49%" alt="Looks window in Daylight">
</p>

*Part of [uyanArch](https://github.com/hanzoolo/uyanArch), a hand-built Arch Linux + Hyprland desktop. Every screenshot uses demo data.*

## Why I made it

I kept wanting to change the same things, such as lock timers, sizes and toggles, and I wanted to do it safely and without hassle, not by asking an AI or hand-editing config files each time. So the values I retune live in one app, and every file it touches is backed up first.

## Pages

| Section | Pages |
|---|---|
| **Display** | Screens (layout profile, refresh rate per monitor) · Night light (with a split-screen preview) · Theme & wallpaper · Lock screen |
| **Desktop** | Waybar (style, size, contrast, what shows, position, auto-hide, with a live bar preview) · Notifications · Quotes · Dashboard |
| **Devices & network** | Mouse, keyboard & cursor · Sound · Network |
| **Apps** | Terminal (startup logo + info box designer with a real preview) · Closing windows · Default apps · Autostart · Apps & Storage |
| **Power** | Sleep & lock · Performance (live meters, power profile, turbo, max CPU speed) · Fan |
| **System** | About this computer · Date & time · Updates · Snapshots (Timeshift) |

A search box in the header bar searches every setting and lands on its row.

<p align="center">
  <img src="docs/screenshots/waybar.jpg" width="49%" alt="Waybar page">
  <img src="docs/screenshots/night-light.jpg" width="49%" alt="Night light page">
</p>
<p align="center">
  <img src="docs/screenshots/display.jpg" width="49%" alt="Screens page">
  <img src="docs/screenshots/terminal.jpg" width="49%" alt="Terminal designer">
</p>

## The theme engine

`themes.py` holds 15 looks (Default, Catppuccin Mocha, Cyberpunk, Cyberpunk Classic, Daylight, Dracula, Gruvbox, Matrix, Nord, Rosé Pine, Synthwave, Tokyo Night, Tron Blue, Tron Red, and **From wallpaper**). Applying one recolours about 20 files in place: Waybar, the Hyprland panels and borders, mako, foot, rofi, GTK, btop and the dashboard. It does this by swapping colour *literals*, so each file stays readable, ordinary config.

- **Looks window** (SUPER+SHIFT+W, `looks.py`): pick a theme and a wallpaper set together.
- **Wallpaper sets per look**, rotation on a timer, and SUPER+ALT+W / SUPER+ALT+SHIFT+W for next and previous.
- **`design.py`**: one small module that gives every GTK4 tool the active look's colours and shape (rounding, accent).
- **Cyberpunk extras**: a screen shader plus glitch and cursor-motion effects, switched with the look.

```sh
python3 ~/.config/controlpanel/themes.py list
python3 ~/.config/controlpanel/themes.py apply nord
```

## Apps & Storage

Every installed app from pacman, the AUR and Flatpak with its real size, plus running apps and their memory. Uninstall follows plan → preview → execute, and runtimes are included. Storage cleanup covers caches, old packages and logs, and shows what each item costs you if removed.

## Install

```sh
git clone https://github.com/hanzoolo/uyanArch-settings
cd uyanArch-settings
./install.sh
```

Packages: `python-gobject python-cairo python-cryptography python-pillow gtk4 flatpak pacman-contrib jq hyprland hyprsunset awww wireplumber networkmanager power-profiles-daemon timeshift ttf-jetbrains-mono-nerd papirus-icon-theme`; `nbfc-linux` (AUR) for the Fan page.

Settings edits the other components' files, so install it with [uyanArch-hyprland](https://github.com/hanzoolo/uyanArch-hyprland), [uyanArch-waybar](https://github.com/hanzoolo/uyanArch-waybar), [uyanArch-dashboard](https://github.com/hanzoolo/uyanArch-dashboard) and [uyanArch-extras](https://github.com/hanzoolo/uyanArch-extras), or all at once with the [hub installer](https://github.com/hanzoolo/uyanArch). Pages whose files are missing say so instead of failing.

Open it with **SUPER+I**, or `~/.config/controlpanel/controlpanel [--page "Night light"]`.

**Root actions** (time zone, CPU turbo, package removal, snapshots) ask for your password through polkit. Settings never stores it.

## Tests

```sh
cd ~/.config/controlpanel && python3 -m unittest discover -s tests -p 'test_*.py'
```
The `tests/gui_*.py` scripts drive the real window under Xvfb, with their own app id and with every file they touch compared before and after.

## Uninstall

```sh
./uninstall.sh
```

## License

MIT, see [LICENSE](LICENSE).
