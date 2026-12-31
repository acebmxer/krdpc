# krdpc

[![CI](https://github.com/acebmxer/krdpc/actions/workflows/ci.yml/badge.svg)](https://github.com/acebmxer/krdpc/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Version](https://img.shields.io/github/v/release/acebmxer/krdpc?label=version&color=brightgreen)](https://github.com/acebmxer/krdpc/releases/latest)
[![Last commit](https://img.shields.io/github/last-commit/acebmxer/krdpc)](https://github.com/acebmxer/krdpc/commits)
[![Issues](https://img.shields.io/github/issues/acebmxer/krdpc)](https://github.com/acebmxer/krdpc/issues)
[![Stars](https://img.shields.io/github/stars/acebmxer/krdpc)](https://github.com/acebmxer/krdpc/stargazers)
[![Forks](https://img.shields.io/github/forks/acebmxer/krdpc)](https://github.com/acebmxer/krdpc/forks)
[![Unique cloners](https://img.shields.io/badge/unique%20cloners-29-brightgreen)](https://github.com/acebmxer/krdpc/graphs/traffic)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Qt for Python](https://img.shields.io/badge/PySide6-Qt%206-41CD52?logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![KDE Plasma](https://img.shields.io/badge/KDE-Plasma-1D99F3?logo=kde&logoColor=white)](https://kde.org/plasma-desktop/)
[![FreeRDP](https://img.shields.io/badge/FreeRDP-xfreerdp-informational)](https://www.freerdp.com/)
[![Platform: Linux](https://img.shields.io/badge/platform-linux-333333?logo=linux&logoColor=white)](#requirements)
[![Tests](https://img.shields.io/badge/tests-425%20unit-informational)](https://github.com/acebmxer/krdpc/actions/workflows/ci.yml)
[![Lint: Ruff](https://img.shields.io/badge/lint-ruff-D7FF64?logo=ruff&logoColor=black)](ruff.toml)

**Website:** [krdpc.pozzatech.com](https://krdpc.pozzatech.com/)

The client that krdp lacks: a native KDE desktop app that keeps a list of your
remote computers and opens each one with FreeRDP's `xfreerdp`. It is laid out
and behaves like Remmina's main window, but it is built with Qt and follows your
KDE theme.

![The main window in the dark theme: eight saved computers with their group, labels, server and when each was last used](docs/images/main-dark.png)

**Status:** version 0.1.2 is the latest release. Install it from a package for your
distribution (below), or from a clone of this repository.

## Why

KDE's krdp shares a Plasma desktop over RDP, and FreeRDP's `xfreerdp` connects to
it and resizes correctly. But FreeRDP has no screen for saving connections: you
type the address and options every time. krdpc adds that screen and nothing else.

## What it does

- Show your saved computers in a sortable table: name, group, labels, server,
  protocol and last used.
- Search the list as you type.
- Add, edit, duplicate and delete entries in a tabbed dialog (basic, advanced,
  behaviour, notes) covering the usual RDP options: user and domain, resolution
  (a list of common sizes, or your own), colour depth, sound, clipboard, shared
  folders, gateway, security and more.
- Connect with a double-click or the Connect button: krdpc starts `xfreerdp` with
  the saved options. The remote desktop keeps the resolution you chose, scaled to
  the window at any size, or follows the window when you resize or maximize it.
- Reopen each session window at the size you left it, or maximized (under WSL, where
  FreeRDP's SDL client is used, maximizing again needs an x86_64 package of krdpc).
- Ask for the password when you connect, or remember it in KDE Wallet if you tick
  the box. The password is never written into the profile file or put on the
  `xfreerdp` command line.
- Ask before trusting a certificate `xfreerdp` cannot verify, and remember your
  answer for that computer.
- Keep each profile as a plain-text file in `~/.config/krdpc/`.
- Set a few preferences: colours (follow the desktop, light or dark), icon size,
  whether to confirm deleting, remembering the window sizes and columns, where `xfreerdp` is,
  a system tray icon (with closing to the tray and starting hidden), starting
  at login, checking for a new version at start, and including beta versions.
- Show a plain error if `xfreerdp` is missing or exits with an error.
- Update itself: when a newer release is out, krdpc offers to download and install
  it, with an option to include beta versions.

## Screenshots

Taken with made-up computers.

| | |
| --- | --- |
| ![The Basic tab of the edit window in the dark theme, with the resolution set to 1920 × 1080](docs/images/edit-basic-dark.png) | ![The Advanced tab of the edit window in the light theme](docs/images/edit-advanced-light.png) |
| Editing a computer: the Basic tab | The Advanced tab: security, gateway, network and more (light theme) |
| ![The main window in the light theme](docs/images/main-light.png) | ![The Preferences window in the dark theme](docs/images/preferences-dark.png) |
| The main window in the light theme | Preferences |

## What it does not do

- It is not an RDP engine. It does not speak RDP itself.
- It is not a server. It does not replace krdp or xrdp.
- It does not copy code from Remmina. Remmina is only the model for the layout
  and behaviour.

## Requirements

- Linux with KDE Plasma (Fedora 45 is the first target).
- FreeRDP 3, which provides `xfreerdp` (Fedora and Arch: package `freerdp`; Debian and Ubuntu:
  package `freerdp3-x11`, which provides `xfreerdp3`). FreeRDP 2 is not supported. Where there
  is no X11 display, krdpc uses FreeRDP's SDL client instead (`sdl-freerdp`; Fedora and Arch:
  in `freerdp`; Debian and Ubuntu: package `freerdp3-sdl`).
- Python 3, PySide6 (Qt 6) and `keyring` (Fedora: `python3-pyside6`, `python3-keyring`).
- KDE Wallet, if you want passwords remembered.

## Install

### From a package

Download the file for your distribution from the
[Releases page](https://github.com/acebmxer/krdpc/releases) (a beta is published
there as a pre-release). Each package pulls in FreeRDP 3, PySide6 and `keyring`
from your distribution, so krdpc follows your Plasma theme, and recommends the
Breeze icons for systems without KDE.

| Distribution | Install | Remove |
| --- | --- | --- |
| Fedora | `sudo dnf install ./krdpc-*.rpm` | `sudo dnf remove krdpc` |
| Debian 13, Ubuntu 26.04 and newer | `sudo apt install ./krdpc_*.deb` | `sudo apt remove krdpc` |
| Arch Linux | `sudo pacman -U krdpc-*.pkg.tar.zst` | `sudo pacman -R krdpc` |

Ubuntu 24.04 and older have no PySide6 package, so the `.deb` cannot be installed
there; use the steps below with a virtual environment instead.

krdpc then appears in the application menu under Network.

Releases after 0.1.2 are signed by GitHub. To check that a file you downloaded was built
from this repository, with the [GitHub CLI](https://cli.github.com/):

```bash
gh attestation verify ./krdpc-*.rpm --repo acebmxer/krdpc
```

### Updating

krdpc checks for a new version a few seconds after it starts, and **Check for
updates…** in the main menu checks now. When one is out, **Update now** downloads
the package for your distribution, checks it against the release's `SHA256SUMS`,
and installs it with `dnf`, `apt-get` or `pacman` after your desktop asks for your
password (the check is made again on the copy that is installed). Then it offers to restart krdpc. The version running is shown at the
bottom right of the main window, e.g. `krdpc 0.1.0-beta.2`.

In Preferences, **Include beta versions** offers betas (pre-releases) too; with it
off, only stable releases are offered. **Check for a new version when krdpc
starts** turns the check at start off. A copy installed from a clone (below) says
when a new version is out but cannot install it: update the clone instead.

### From a clone of this repository

On Fedora KDE. Use Fedora's own PySide6 package, not the one from PyPI: it is built
against the Qt that Plasma uses, so krdpc follows your theme and icons.

```bash
sudo dnf install freerdp python3-pyside6 python3-keyring
pip install --user --no-deps .
install -Dm644 data/krdpc.desktop ~/.local/share/applications/krdpc.desktop
install -Dm644 src/krdpc/krdpc.svg ~/.local/share/icons/hicolor/scalable/apps/krdpc.svg
```

Or run `krdpc` in a terminal. After `git pull`, run
`pip install --user --no-deps --force-reinstall .` again: the application menu starts
the installed copy, not the files in the clone. To remove it:

```bash
pip uninstall krdpc
rm ~/.local/share/applications/krdpc.desktop
rm ~/.local/share/icons/hicolor/scalable/apps/krdpc.svg
```

### What it leaves behind

Either way, krdpc keeps your computers in `~/.config/krdpc/`, your settings in
`~/.config/krdpc/krdpc.conf`, and (if you turn on "start at login")
`~/.config/autostart/krdpc.desktop`, plus any update it downloaded but did not
install in `~/.cache/krdpc/updates/`. Delete those to remove everything. Remembered
passwords stay in KDE Wallet under the name `krdpc`; remove them there.

## Using it

1. Click **+** to add a computer. Only a name and a server are needed.
2. Double-click it (or right-click and choose Connect). krdpc asks for the
   password; tick **Remember in KDE Wallet** to be asked only once.
3. The first time a computer shows a certificate `xfreerdp` cannot verify, krdpc
   shows it and asks whether to trust it. (Without an X11 display, FreeRDP's SDL
   client asks in its own window instead.)
4. Right-click a computer to edit, duplicate or delete it. **Ctrl+F** searches.
5. **Preferences** is in the menu at the top right.

## If something goes wrong

- **"xfreerdp was not found."** Install the `freerdp` package, or point
  Preferences at the program.
- **"There is no X11 display for xfreerdp".** xfreerdp needs X11 (on Wayland,
  through Xwayland). Under WSL, WSL's X11 display can stop, and restarting WSL
  does not always bring it back. krdpc then uses FreeRDP's SDL client, which
  works on Wayland: install `freerdp` (Fedora, Arch) or `freerdp3-sdl` (Debian,
  Ubuntu). Under WSL krdpc asks for the picture in FreeRDP's progressive format
  instead of H.264, which goes black at some window sizes.
- **The password is asked every time.** The wallet may be locked or missing.
  krdpc says so in the status bar and asks instead. A refused sign-in also makes
  krdpc forget the saved password.
- **"No wallet is running."** krdpc found no wallet to keep passwords in. Without
  a desktop session (for example Fedora under WSL) krdpc starts KDE Wallet itself
  if it is installed, and KDE Wallet asks you to create a wallet the first time.
  Install `kf6-kwallet` (Fedora), `kwallet6` (Debian, Ubuntu) or `kwallet`
  (Arch), or another wallet that offers the Secret Service, and try again.
- **The window looks plain, not like Plasma.** The PySide6 from PyPI was
  installed. Remove it and use the Fedora package. Without a KDE desktop (for
  example Fedora under WSL) Qt has no theme to follow: choose **Light** or
  **Dark** under **Colours** in Preferences.
- **The toolbar has no icons, or the menu button says "Menu".** Your desktop gives
  Qt no icon theme (for example Fedora under WSL) and krdpc found no Breeze or
  Adwaita icons to use instead. Install `breeze-icon-theme` (Fedora, Debian,
  Ubuntu) or `breeze-icons` (Arch) and start krdpc again.
- **"Update not installed".** krdpc could not get permission to install (no
  password box appeared, or it was refused). The box shows the command to run in a
  terminal instead; **Copy command** copies it. The downloaded package stays in
  `~/.cache/krdpc/updates/` until it is installed.
- **Closing the window does not end krdpc.** With "closing keeps krdpc in the tray"
  on, the window is only hidden. Choose Quit in the tray menu, or in the main
  menu, to end it.

## Not built

- Grouping the list by group or label (Remmina's tree view).
- An SSH tunnel tab.
- Default values for new computers.
- Other protocols; krdpc is for RDP only.

## Roadmap

1. Repository setup: licence, changelog, issue templates, CI. (done)
2. Profile list and tabbed edit dialog. (done)
3. Connect: build the `xfreerdp` command from a profile and start it. (done)
4. Password box and KDE Wallet. (done)
5. Application menu entry (`.desktop` file). (done)
6. Preferences page in the main menu. (done)
7. Tests and install documentation. (done)

The first release, 0.1.0, is out. What is still to do is on the
[issues page](https://github.com/acebmxer/krdpc/issues).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md). Pull requests target `dev`. Bugs and
ideas go in the [issues](https://github.com/acebmxer/krdpc/issues); to
report a security problem, see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
