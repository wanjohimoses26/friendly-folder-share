# Changelog

All notable changes to Friendly Folder Share are documented here. Notes for the
next release go under **Unreleased**; `release.sh` moves them under the new version.
A line `min_version: X.Y.Z` or `critical: true` inside a release's notes makes the
app show a stronger "please update" message (those lines are hidden from the notes people see).

## [Unreleased]

## [2.7.3] - 2026-12-07

### Fixed
- Phone & cross-network `sharer.local` discovery: `MdnsResponder` now handles RFC 6762 Legacy Unicast queries (`txid` + Question section + direct unicast reply when queried from ephemeral ports), joins multicast across all active LAN/hotspot interfaces, sets `IP_MULTICAST_IF` per interface, responds cleanly to IPv6/HTTPS queries with NODATA and `_http._tcp.local` DNS-SD service discovery, and cooperates with Avahi (`avahi-publish`) on Linux and Bonjour (`dns-sd`) on macOS.
- Offline QR reliability: offline QR codes now encode the direct Wi-Fi IP (`http://192.168.x.x/...`) while displaying `http://sharer.local` beside it so phones with Private DNS or AP isolation still connect when scanning.
- Connected devices window & action bars: fixed buttons getting clipped or hidden when resizing shorter/narrower by pinning the action bar in a responsive grid, adding horizontal scrolling and dynamic column widths/text wrapping, and auto-wrapping action button bars cleanly across narrow windows.

### Added
- One-click port-free `http://sharer.local` (no `:8080` port): added **Remove :8080 port (enable http://sharer.local)** button in Share details (and `--enable-port80` CLI flag) using safe OS-level permission (`sysctl net.ipv4.ip_unprivileged_port_start=80` + active `ufw`/`firewalld` rules on Linux; `pfctl` port-80 redirect on macOS) and live port-80 server rebinding without disconnecting active users.

min_version: 2.7.3

## [2.7.2] - 2026-12-07

### Fixed
- Update notifications: fixed the update banner packing at the bottom of the window instead of at the top above the folder controls, and added a popup update notification dialog with release notes and Update / Remind later / Skip buttons.

min_version: 2.7.2

## [2.7.1] - 2026-12-07

### Fixed
- File transfers for huge files (2 GB+): selecting or dropping files now starts uploading immediately instead of sitting idle as `queued`, uses persistent HTTP/1.1 keep-alive connections, adapts chunk size dynamically (256 KB on slow/mobile links up to 16 MB on fast Wi-Fi/LAN), uses a rolling speed/ETA window, resyncs mid-chunk progress on transient drops without restarting from zero, and supports files up to 16 GB.
- Cloudflare tunnel link & QR reliability: waits for Cloudflare edge registration (`Registered tunnel connection`) and non-caching `1.1.1.1` DNS propagation before marking the tunnel/QR ready, avoiding initial `NXDOMAIN` errors when scanned immediately.
- Permission handling (`Operation not permitted` / `EPERM`): safely handles `chmod`/`copystat` restrictions on FAT/exFAT/SMB/FUSE filesystems, deletes read-only files cleanly, retries transient file-replacement locks on uploads, falls back to a temporary data directory if `~/.friendly_folder_share` is unwritable, and checks folder read permissions upfront with clear OS guidance.

### Added
- Same-Wi-Fi `.local` domain (`http://sharer.local` / `http://sharer.local:8080`): zero-dependency mDNS responder with zero speed penalty (tries port 80 first, falling back cleanly to 8080/ephemeral port, alongside the LAN IP URL).
- One-line install commands in `README.md` for Debian/Ubuntu, Fedora/RHEL, Arch/Manjaro, openSUSE, macOS, and Windows PowerShell.

## [2.7.0] - 2026-12-07

### Fixed
- Cross-platform setup & OS support: automatic Tkinter setup now supports Arch/Manjaro (`pacman -S tk`), Fedora/RHEL (`dnf`/`yum`), Debian/Ubuntu (`apt-get update` + `python3-tk`), openSUSE (`zypper`), Alpine (`apk`), Void (`xbps-install`), and Homebrew macOS (`python-tk`), with graphical `pkexec` elevation when launched outside a terminal.
- Windows reliability: safe handling when launched via `pythonw.exe` without a console, Per-Monitor DPI sharpness, `WM_SETTINGCHANGE` PATH broadcast for the `sharer` command, UTF-8 decoding for `cloudflared` output, and ARM64/32-bit `cloudflared` asset mapping.
- macOS reliability: SSL certificate fallback for python.org builds, Homebrew/local `cloudflared` path discovery, and cleaner shell startup updates without creating unused config files.
- Setup & updater reliability: system-installed `cloudflared` no longer triggers setup on every launch; setup offers an **Offline (same Wi-Fi / hotspot)** option that stays skipped across launches; `pending-update.json` is confirmed even when setup runs; offline `local_ips()` / `local_ip()` discovery finds Wi-Fi, hotspot, and LAN addresses even with no internet or gateway; QR codes now work in offline/LAN mode too.
- Desktop launcher: removed automatic creation of Linux `.desktop` / dummy icon files that broke or looked broken across desktop environments, and `uninstall_sharer_command` / `install_sharer_command` cleans up any leftover `.desktop` entry.
- Tunnel resilience: if a tunnel fails to start or disconnects mid-session, the sharing server stays online, clearly notifies the owner, and immediately creates a new tunnel (up to 5 automatic attempts plus a manual "New link" button).
- Uploads: brief disconnections no longer restart uploads from zero — clients query `/upload_status` to auto-resume partial files, retry automatically when back online, re-enable controls and refresh the file list on completion, and support 0-byte files and drag-and-drop.
- Desktop window chrome & sizing: single native OS window frame, screen-clamped adaptive sizing, scrollable main layout with dynamic text wrapping, and Linux `clam` ttk theme.

### Added
- Built-in zero-dependency pure-Python QR code generator (works on every OS with no `pip install` needed), with "Copy link" and "Save PNG…" buttons.
- Live password change while sharing: edit or generate a new password and apply it immediately without restarting the server (existing visitor sessions are signed out cleanly).
- Modern adaptive web UI with automatic light/dark mode, clickable breadcrumbs, sorting (Name/Size/Modified), drag-and-drop uploads, in-page file preview modal, and a clean `☰` dropdown menu beside each file/folder instead of cluttered row buttons.
- Desktop conveniences: clear Internet vs. Offline/Same-Wi-Fi sharing mode switch, "Open in browser", "New link", "View log", and CLI flags (`--install`, `--uninstall`, `--foreground`, `--version`, `--help`).

## [2.6.5] - 2026-11-19

### Fixed
- Connected devices panel: a selected device no longer deselects itself. The list now updates in place every 2 seconds instead of being rebuilt, rows keep a steady order, and you can select several devices (Ctrl/Shift) and disconnect them together.
- Connected devices panel: pressing Refresh or reopening the panel no longer starts extra background refresh loops, and the "Connected devices (N)" count on the main window now stays current even when the panel is closed.
- Connected devices panel: closing it with the window's X button is handled cleanly; a scrollbar was added for long lists.
- A failed one-time setup or failed internet-link preparation now shows its error message and re-enables the buttons instead of leaving the app stuck on "Starting setup…" or a spinning progress bar.
- If the sharing server cannot start (for example the port is blocked), the window is reset so you can try again.

### Changed
- Removed unused code and updated the release notes in the README to match the tests that actually run (Python 3.10 and 3.12).

## [2.6.4] - 2026-11-19

### Fixed
- Added comfortable spacing between the QR and copy buttons.

## [2.6.3] - 2026-11-19

### Fixed
- Keep the Include password in QR code option visible in the default window.
- Keep Show QR code for a friend visible beside the copy buttons.

## [2.6.2] - 2026-11-19

### Fixed
- Kept Connected devices beside Start secure sharing so the QR and copy controls remain visible.
- Moved Copy link and Copy message above the QR controls so they remain visible on shorter screens.
- Kept the Include password in QR code option above the other sharing controls.

## [2.6.1] - 2026-11-19

### Fixed
- Moved the Connected devices button into the visible sharing controls so it is not hidden below the window.

## [2.6.0] - 2026-11-19

### Security
- File names can no longer inject script into the web page.
- Wrong-password limits now work behind the internet link (they used to share one bucket for everyone) and slow down with each failure.
- Passwords are stored as a salted PBKDF2 hash instead of plain SHA-256.
- The server only listens on this computer unless "same Wi-Fi access" is ticked, so the plain-HTTP login is not exposed on the network.
- The QR code contains only the link unless you tick "Include the password".
- Cross-site requests are rejected; extra browser security headers added; error messages no longer reveal the owner's folder paths.

### Fixed
- Downloads stream straight to disk instead of filling the phone's memory.
- Uploads: name clashes are handled before upload starts ("name (1).ext"); free disk space is checked first; bigger chunks with automatic retries; correct speed after resume.
- Rename / new folder can no longer overwrite anything or use reserved or invalid names.
- The listing no longer crashes on broken links or unreadable files; links leaving the shared folder are hidden.
- Non-English file names download with the right name.
- The internet link no longer stalls on long sessions, is restored automatically (up to 3 tries) if it drops, and fails clearly after 30 seconds instead of spinning forever.
- Update check: an update you had not installed yet was never shown again after the first check.
- HEAD requests work; unsupported methods get a proper 405.
- Window updates from background threads are now thread-safe.

### Changed
- Updater: release notes, "Remind me later" / "Skip this version", re-check every 6 hours, step-by-step progress, and automatic rollback if a new version fails to start.
- The `sharer` command is only added after you say yes, and can be removed again.
- Password Show/Hide, Generate and Copy; "Copy link" and "Copy message for a friend".
- Removed dead code (old upload route, unused transfer logic).

## [2.5.3] - 2026-11-18
- Version bump used to test the updater.

## [2.5.2] - 2026-11-18
### Fixed
- Accept GitHub's release-assets redirect host during verified updates.

## [2.5.1] - 2026-11-18
### Added
- GitHub Releases update checking with SHA-256, syntax, version, host, backup and atomic-install checks, and a desktop update banner.

## [2.5.0] - 2026-11-18
Never published as a release; copies of this version have no updater and must download the latest `sharer.py` once.
### Added
- Nickname sign-in, owner-only connected-device panel, recursive search, release workflow.
