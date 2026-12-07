# Friendly Folder Share

Share one folder from your computer with friends — online over HTTPS or completely offline on the same Wi-Fi / hotspot (`sharer.local`). Visitors open a link, enter a password, and can upload (with automatic resume), download, preview, rename, and organize files in that folder only.

**One single file (`sharer.py`), zero pip dependencies** (even QR codes work built-in).

## One-Line Install & Run

Pick your operating system and paste one command into your terminal:

- **Debian / Ubuntu / Linux Mint / Pop!_OS:**
  ```bash
  sudo apt-get update && sudo apt-get install -y python3 python3-tk curl && curl -fsSL https://github.com/wanjohimoses26/friendly-folder-share/releases/latest/download/sharer.py -o ~/sharer.py && python3 ~/sharer.py --install && sharer
  ```
- **Fedora / RHEL / Rocky / Alma:**
  ```bash
  sudo dnf install -y python3 python3-tkinter curl && curl -fsSL https://github.com/wanjohimoses26/friendly-folder-share/releases/latest/download/sharer.py -o ~/sharer.py && python3 ~/sharer.py --install && sharer
  ```
- **Arch Linux / Manjaro / EndeavourOS:**
  ```bash
  sudo pacman -S --noconfirm --needed python tk curl && curl -fsSL https://github.com/wanjohimoses26/friendly-folder-share/releases/latest/download/sharer.py -o ~/sharer.py && python3 ~/sharer.py --install && sharer
  ```
- **openSUSE:**
  ```bash
  sudo zypper install -y python3 python3-tk curl && curl -fsSL https://github.com/wanjohimoses26/friendly-folder-share/releases/latest/download/sharer.py -o ~/sharer.py && python3 ~/sharer.py --install && sharer
  ```
- **macOS (with [Homebrew](https://brew.sh/)):**
  ```zsh
  brew install python-tk && curl -fsSL https://github.com/wanjohimoses26/friendly-folder-share/releases/latest/download/sharer.py -o ~/sharer.py && python3 ~/sharer.py --install && sharer
  ```
- **Windows (PowerShell — requires Python 3.9+ with "Add Python to PATH"):**
  ```powershell
  irm https://github.com/wanjohimoses26/friendly-folder-share/releases/latest/download/sharer.py -OutFile "$env:USERPROFILE\sharer.py"; python "$env:USERPROFILE\sharer.py" --install; python "$env:USERPROFILE\sharer.py"
  ```

<details>
<summary>Manual install (if you prefer downloading directly)</summary>

1. Install **Python 3.9 or newer** from [python.org](https://www.python.org/downloads/) (Windows: tick "Add Python to PATH").
2. Download [`sharer.py`](https://github.com/wanjohimoses26/friendly-folder-share/releases/latest/download/sharer.py).
3. Run it: **Windows** `python sharer.py` · **macOS/Linux** `python3 sharer.py`.
   - Optional quick-launch terminal command: `python3 sharer.py --install` (remove with `--uninstall`).
   - Run attached to terminal for debugging: `python3 sharer.py --foreground`.

</details>

## Sharing (Online or Offline)

1. Choose a folder, then type a password (12+ characters) or press **Generate**. (You can even update the password live while sharing.)
2. Pick your mode:
   - **Internet link (HTTPS via Cloudflare):** share anywhere in the world.
   - **Offline / Same Wi-Fi or Hotspot only:** no internet needed; devices on the same Wi-Fi/hotspot can visit `http://sharer.local` (or `http://sharer.local:8080` / the displayed LAN IP) or scan the QR code.
3. Press **Start secure sharing**. Keep the window open; closing it stops sharing.
4. Press **Show QR code** or **Copy message** and send it to someone you trust.

## FAQ

- **Is it safe?** Only the chosen folder is reachable, behind a PBKDF2-protected password. Internet links are encrypted with HTTPS. Share only folders you are happy to expose.
- **Does it cost anything or send data to the author?** No. There is no telemetry.
- **Does `sharer.local` slow down transfers?** No. `.local` (mDNS) only resolves the IP address once; file transfers go directly over your Wi-Fi or LAN at full speed.
- **Why does `sharer.local` sometimes show `:8080` on Linux/macOS?** Browsers default to port `80`, which Linux and macOS block non-admin apps from using directly (Windows allows it out of the box). Click **Remove :8080 port (enable http://sharer.local)** inside the app once (or run `python3 sharer.py --enable-port80`) to enable `http://sharer.local` with no port number and open your Wi-Fi firewall automatically.
- **Can it handle huge files (2 GB+) or slow connections?** Yes. Transfers use persistent HTTP/1.1 connections, automatically adapt chunk sizes (256 KB on slow connections up to 16 MB on fast Wi-Fi), and resume automatically from saved bytes if a connection drops.
- **Why does the internet link change?** It uses a free Cloudflare Quick Tunnel: fine for casual sharing, no uptime guarantee. If a tunnel drops, Folder Share notifies you and spins up a fresh one automatically.

## How updates work

Updates come from GitHub Releases only. The app checks at start and every 6 hours, downloads `sharer.py` and its `.sha256`, verifies the checksum, that it is valid Python and the right version, backs up the old file (last 3 kept in `~/.friendly_folder_share/backups`), and installs it atomically. If a new version fails to start, the previous one is restored automatically. Updates are never installed while you are sharing. Copies older than 2.5.1 have no updater: download the latest `sharer.py` once, and updates are automatic after that.

## Troubleshooting

- **`sharer` command not found:** open a new terminal, or run `python3 ~/sharer.py` directly.
- **`sharer.local` says "site can't be reached" on a phone:** click **Remove :8080 port (enable http://sharer.local)** if shown (so typing `sharer.local` without `:8080` connects), ensure both devices are on the same Wi-Fi/hotspot without client isolation, or scan the QR code / type the direct Wi-Fi IP (`http://192.168.x.x`).
- **Internet link will not start:** antivirus or a firewall may block `cloudflared` in `~/.friendly_folder_share`; allow it, or switch to **Offline / Same Wi-Fi** mode.
- **Log file:** `~/.friendly_folder_share/folder_share.log` (or click **View log** in the app).

## For the owner: releasing

Write notes under `## [Unreleased]` in `CHANGELOG.md`, then run `./release.sh 2.7.1` (Windows: `release.bat 2.7.1`). It bumps `APP_VERSION`, runs the tests, commits, tags and pushes; GitHub Actions tests on Python 3.10 and 3.12 and publishes the release. Put `min_version: X.Y.Z` or `critical: true` on its own line in the notes to force a stronger update prompt.

**Anyone who controls this repository controls what runs on every user's computer.** Turn on 2FA, protect `main` (no force-push or deletion), sign tags if you can, review workflow changes, and never commit passwords or tokens.

## License

MIT, see [LICENSE](LICENSE).
