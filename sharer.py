#!/usr/bin/env python3
"""Secure, user-friendly folder sharing over a local network or the internet.

Run with: python3 sharer.py

The program opens a GUI where you choose a folder, then starts a password-
protected web server. Anyone with the displayed URL and password can manage
files inside that folder only. Internet mode uses a Cloudflare Quick Tunnel
when the `cloudflared` program is installed. The public URL is HTTPS.
"""

from __future__ import annotations

import errno
import hashlib
import html
import http.server
import ipaddress
import json
import os
import platform
import queue
import re
import secrets
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import zlib


def _safe_print(*args, **kwargs) -> None:
    """Print safely even when stdout/stderr is None (e.g. pythonw.exe on Windows)."""
    stream = kwargs.get("file", sys.stdout)
    if stream is None:
        return
    try:
        print(*args, **kwargs)
    except OSError:
        pass


def _read_os_release() -> dict[str, str]:
    info: dict[str, str] = {}
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                info[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return info


def _tkinter_install_plan() -> tuple[list[list[str]], str]:
    """Return (commands_to_run, manual_instructions) for installing Tkinter on this OS."""
    system = platform.system().lower()
    if system == "linux":
        os_info = _read_os_release()
        distro_tokens = f"{os_info.get('ID', '')} {os_info.get('ID_LIKE', '')}".lower().split()
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        has_tty = bool(sys.stdin and getattr(sys.stdin, "isatty", lambda: False)())
        has_gui = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        prefix: list[str] = []
        if not is_root:
            if has_tty and shutil.which("sudo"):
                prefix = ["sudo"]
            elif has_gui and shutil.which("pkexec"):
                prefix = ["pkexec"]

        def cmd(*parts: str) -> list[str]:
            return [*prefix, *parts]

        can_elevate = is_root or bool(prefix)
        if shutil.which("pacman") or any(d in distro_tokens for d in ("arch", "manjaro", "endeavouros", "cachyos", "garuda")):
            if shutil.which("pacman") and can_elevate:
                return [cmd("pacman", "-S", "--noconfirm", "--needed", "tk")], "Run: sudo pacman -S tk"
            return [], "Install Tk with: sudo pacman -S tk"
        if shutil.which("apt-get") or any(d in distro_tokens for d in ("debian", "ubuntu", "linuxmint", "pop", "kali", "zorin")):
            if shutil.which("apt-get") and can_elevate:
                return [cmd("apt-get", "update"), cmd("apt-get", "install", "-y", "python3-tk")], "Run: sudo apt-get update && sudo apt-get install -y python3-tk"
            return [], "Install Tkinter with: sudo apt update && sudo apt install -y python3-tk"
        if shutil.which("dnf") or any(d in distro_tokens for d in ("fedora", "rhel", "centos", "rocky", "almalinux", "nobara")):
            if shutil.which("dnf") and can_elevate:
                return [cmd("dnf", "install", "-y", "python3-tkinter")], "Run: sudo dnf install -y python3-tkinter"
            if shutil.which("yum") and can_elevate:
                return [cmd("yum", "install", "-y", "python3-tkinter")], "Run: sudo yum install -y python3-tkinter"
            return [], "Install Tkinter with: sudo dnf install -y python3-tkinter"
        if shutil.which("zypper") or any(d in distro_tokens for d in ("opensuse", "suse", "opensuse-leap", "opensuse-tumbleweed")):
            if shutil.which("zypper") and can_elevate:
                return [cmd("zypper", "--non-interactive", "install", "python3-tk")], "Run: sudo zypper install -y python3-tk"
            return [], "Install Tkinter with: sudo zypper install -y python3-tk"
        if shutil.which("apk") or "alpine" in distro_tokens:
            if shutil.which("apk") and can_elevate:
                return [cmd("apk", "add", "python3-tkinter")], "Run: sudo apk add python3-tkinter"
            return [], "Install Tkinter with: sudo apk add python3-tkinter"
        if shutil.which("xbps-install") or "void" in distro_tokens:
            if shutil.which("xbps-install") and can_elevate:
                return [cmd("xbps-install", "-Sy", "python3-tkinter")], "Run: sudo xbps-install -Sy python3-tkinter"
            return [], "Install Tkinter with: sudo xbps-install -Sy python3-tkinter"
        return [], "Install your distribution's Python Tkinter / Tk package (for example: python3-tk, python3-tkinter, or tk)."

    if system == "darwin":
        brew = shutil.which("brew") or next((p for p in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if Path(p).exists()), None)
        exe_lower = sys.executable.lower()
        ver = f"{sys.version_info.major}.{sys.version_info.minor}"
        if brew and ("/homebrew" in exe_lower or "/cellar/" in exe_lower or "/usr/local/" in exe_lower):
            return [[brew, "install", f"python-tk@{ver}"]], f"Run: brew install python-tk@{ver} (or download Python from python.org)."
        return [], "Install Python from python.org (which includes Tk/Tcl), or if using Homebrew run: brew install python-tk"

    if system == "windows":
        return [], "Re-run the Python installer from python.org, choose 'Modify', and make sure 'tcl/tk and IDLE' is ticked."
    return [], "Install Python with Tk/Tcl included, then run this file again."


def _show_missing_tk_alert(message: str) -> None:
    """Display a native alert on Windows if launched without a console."""
    if os.name == "nt" and sys.stdout is None:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "Friendly Folder Share — Setup", 0x10)
        except Exception:
            pass


def bootstrap_tkinter():
    """Install the OS-level GUI dependency before importing tkinter."""
    try:
        import tkinter  # noqa: F401
        return
    except (ImportError, ModuleNotFoundError):
        pass
    if any(arg in ("-h", "--help", "-v", "--version", "--install", "--uninstall") for arg in sys.argv[1:]):
        return
    _safe_print("[Folder Share setup] Python's Tkinter GUI library is missing.", flush=True)
    commands, instructions = _tkinter_install_plan()
    if not commands:
        _safe_print("[Folder Share setup] Automatic installation is not available here.", flush=True)
        _safe_print(instructions, flush=True)
        _show_missing_tk_alert(f"Python Tkinter is missing.\n\n{instructions}")
        return
    _safe_print("[Folder Share setup] Installing Tkinter now. Nothing is being shared.", flush=True)
    try:
        for command in commands:
            _safe_print("[Folder Share setup] Running: " + " ".join(command), flush=True)
            subprocess.run(command, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        _safe_print(f"[Folder Share setup] Installation did not finish: {exc}", flush=True)
        _safe_print(instructions, flush=True)
        _show_missing_tk_alert(f"Tkinter installation did not finish.\n\n{instructions}")
        return
    _safe_print("[Folder Share setup] Tkinter installed. Restarting the app…", flush=True)
    if os.name == "nt":
        subprocess.Popen([sys.executable, *sys.argv])
        raise SystemExit(0)
    os.execv(sys.executable, [sys.executable, *sys.argv])


if __name__ == "__main__":
    bootstrap_tkinter()

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ModuleNotFoundError:
    tk = None
    filedialog = messagebox = ttk = None
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

APP_TITLE = "Friendly Folder Share"
APP_VERSION = "2.7.2"
GITHUB_OWNER = "wanjohimoses26"
GITHUB_REPO = "friendly-folder-share"
LAUNCH_COMMAND = "sharer"
MAX_UPLOAD_BYTES = 16 * 1024 * 1024 * 1024  # 16 GB per upload; limited by available disk space
SESSION_SECONDS = 8 * 60 * 60
MIN_PASSWORD_LENGTH = 12
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES = 8
PBKDF2_ITERATIONS = 240_000
MIN_FREE_BYTES = 64 * 1024 * 1024  # keep some disk space free for the owner
RESERVED_NAMES = {".folder_share_uploads", ".folder_share_trash"}
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
UPLOAD_PART_MAX_AGE = 24 * 60 * 60
CLOUDFLARED_DIR = Path.home() / ".friendly_folder_share"
SETUP_MARKER = CLOUDFLARED_DIR / ".setup_complete"
LOG_PATH = CLOUDFLARED_DIR / "folder_share.log"
VERSION_PATH = CLOUDFLARED_DIR / "app-version.txt"
NOTICE_DISMISSED_PATH = CLOUDFLARED_DIR / "update-notice-dismissed.txt"
COMMAND_NOTICE_DISMISSED_PATH = CLOUDFLARED_DIR / "command-notice-dismissed.txt"
UPDATE_API_URL = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
UPDATE_CACHE_PATH = CLOUDFLARED_DIR / "github-release-cache.json"
UPDATE_SKIPPED_PATH = CLOUDFLARED_DIR / "update-skipped.txt"
PENDING_UPDATE_PATH = CLOUDFLARED_DIR / "pending-update.json"
ROLLBACK_NOTICE_PATH = CLOUDFLARED_DIR / "rollback-notice.txt"
BACKUP_DIR = CLOUDFLARED_DIR / "backups"
MAX_UPDATE_BYTES = 2 * 1024 * 1024
APP_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#1769d1"/>'
    '<path d="M12 20a4 4 0 0 1 4-4h11l5 5h16a4 4 0 0 1 4 4v21a4 4 0 0 1-4 4H16a4 4 0 0 1-4-4V20z" fill="#fff"/>'
    '<path d="M32 28l-7 7h4.5v8h5v-8H39l-7-7z" fill="#1769d1"/>'
    '</svg>'
)


def version_tuple(value: str) -> tuple[int, ...]:
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", value.strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def parse_release(release: dict) -> dict | None:
    """Usable newer *stable* release -> what the updater needs, else None."""
    tag = str(release.get("tag_name", ""))
    if release.get("draft") or release.get("prerelease") or version_tuple(tag) <= version_tuple(APP_VERSION):
        return None
    assets = {item.get("name"): item.get("browser_download_url") for item in release.get("assets", [])}
    if not assets.get("sharer.py") or not assets.get("sharer.py.sha256"):
        return None
    notes = str(release.get("body") or "")
    minimum = re.search(r"(?mi)^\s*min_version:\s*v?(\d+(?:\.\d+)*)\s*$", notes)
    critical = bool(re.search(r"(?mi)^\s*critical:\s*true\s*$", notes))
    shown = re.sub(r"(?mi)^\s*(?:min_version|critical):.*$\n?", "", notes).strip()
    return {"tag": tag, "version": tag.lstrip("v"), "notes": shown, "source": assets["sharer.py"], "checksum": assets["sharer.py.sha256"], "min_version": minimum.group(1) if minimum else "", "critical": critical}


def _ssl_context() -> ssl.SSLContext:
    """Return an SSL context, falling back to system/certifi CA bundles (fixes python.org on macOS)."""
    ctx = ssl.create_default_context()
    try:
        stats = ctx.cert_store_stats()
        if stats.get("x509_ca", 0) > 0:
            return ctx
    except Exception:
        pass
    for candidate in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem", "/usr/local/etc/openssl@3/cert.pem"):
        if Path(candidate).is_file():
            try:
                ctx.load_verify_locations(cafile=candidate)
                return ctx
            except OSError:
                pass
    try:
        import certifi  # type: ignore[import-not-found]
        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx


def fetch_latest_release() -> dict | None:
    """Ask GitHub for a newer stable release. Silent on any failure (offline etc.).
    Uses an ETag, and keeps a cached copy of the release so a 304 'not modified'
    still reports an update the person has not installed yet."""
    try:
        cache = json.loads(UPDATE_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    request = urllib.request.Request(UPDATE_API_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": "FriendlyFolderShare"})
    if cache.get("etag") and isinstance(cache.get("release"), dict):
        request.add_header("If-None-Match", cache["etag"])
    release = None
    try:
        with urllib.request.urlopen(request, timeout=10, context=_ssl_context()) as response:
            release = json.loads(response.read().decode("utf-8"))
            etag = response.headers.get("ETag")
            if etag:
                UPDATE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
                UPDATE_CACHE_PATH.write_text(json.dumps({"etag": etag, "release": release}), encoding="utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and isinstance(cache.get("release"), dict):
            release = cache["release"]
        else:
            return None
    except (OSError, urllib.error.URLError, ValueError):
        return None
    return parse_release(release) if isinstance(release, dict) else None


def _download_release_asset(url: str) -> bytes:
    parsed = urlparse(url)
    approved_hosts = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
    if parsed.scheme != "https" or parsed.hostname not in approved_hosts:
        raise ValueError("The update source is not an approved GitHub download host.")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "FriendlyFolderShare"}), timeout=30, context=_ssl_context()) as response:
        final_host = urlparse(response.geturl()).hostname
        if final_host not in approved_hosts:
            raise ValueError("The update download was redirected to an unapproved host.")
        data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise ValueError("The update file is unexpectedly large.")
        return data


def verify_update_payload(source: bytes, checksum_text: str, expected_version: str) -> None:
    """Raise ValueError unless the file is genuine, sane and the expected version.
    The code is compiled to check it is valid Python, but it is never executed."""
    if len(source) > MAX_UPDATE_BYTES:
        raise ValueError("The update file is unexpectedly large.")
    parts = checksum_text.split()
    expected = parts[0].lower() if parts else ""
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or not secrets.compare_digest(hashlib.sha256(source).hexdigest(), expected):
        raise ValueError("The downloaded update failed its SHA-256 integrity check.")
    try:
        compile(source.decode("utf-8"), "sharer.py", "exec")
    except (SyntaxError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError("The downloaded update is not a valid program.") from exc
    match = re.search(rb'^APP_VERSION\s*=\s*["\']([^"\']+)', source, re.M)
    if not match or match.group(1).decode() != expected_version:
        raise ValueError("The downloaded file version does not match the release version.")


def _safe_chmod(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError:
        pass


def _safe_copy_file(src: Path, dst: Path) -> None:
    shutil.copyfile(src, dst)
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


def _safe_replace(src: Path, dst: Path) -> None:
    for delay in (0.05, 0.15, 0.3):
        try:
            src.replace(dst)
            return
        except PermissionError:
            time.sleep(delay)
        except OSError as exc:
            if exc.errno == errno.EXDEV:
                shutil.move(str(src), str(dst))
                return
            raise
    src.replace(dst)


def _safe_rmtree(target: Path) -> None:
    def _on_error(func, path, _exc_info):
        try:
            os.chmod(path, 0o700)
            func(path)
        except OSError:
            raise

    try:
        shutil.rmtree(target, onexc=_on_error)
    except TypeError:
        shutil.rmtree(target, onerror=_on_error)


def _redirect_data_dir(new_dir: Path) -> None:
    global CLOUDFLARED_DIR, SETUP_MARKER, LOG_PATH, VERSION_PATH, NOTICE_DISMISSED_PATH
    global COMMAND_NOTICE_DISMISSED_PATH, UPDATE_CACHE_PATH, UPDATE_SKIPPED_PATH
    global PENDING_UPDATE_PATH, ROLLBACK_NOTICE_PATH, BACKUP_DIR
    CLOUDFLARED_DIR = new_dir
    SETUP_MARKER = CLOUDFLARED_DIR / ".setup_complete"
    LOG_PATH = CLOUDFLARED_DIR / "folder_share.log"
    VERSION_PATH = CLOUDFLARED_DIR / "app-version.txt"
    NOTICE_DISMISSED_PATH = CLOUDFLARED_DIR / "update-notice-dismissed.txt"
    COMMAND_NOTICE_DISMISSED_PATH = CLOUDFLARED_DIR / "command-notice-dismissed.txt"
    UPDATE_CACHE_PATH = CLOUDFLARED_DIR / "github-release-cache.json"
    UPDATE_SKIPPED_PATH = CLOUDFLARED_DIR / "update-skipped.txt"
    PENDING_UPDATE_PATH = CLOUDFLARED_DIR / "pending-update.json"
    ROLLBACK_NOTICE_PATH = CLOUDFLARED_DIR / "rollback-notice.txt"
    BACKUP_DIR = CLOUDFLARED_DIR / "backups"


def _ensure_data_dir() -> Path:
    try:
        CLOUDFLARED_DIR.mkdir(parents=True, exist_ok=True)
        probe = CLOUDFLARED_DIR / ".write_probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return CLOUDFLARED_DIR
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "friendly_folder_share"
        try:
            fallback.mkdir(parents=True, exist_ok=True)
            _redirect_data_dir(fallback)
        except OSError:
            pass
        return CLOUDFLARED_DIR


def install_verified_update(release: dict, target: Path | None = None, progress=None) -> Path:
    def step(text: str) -> None:
        if progress:
            progress(text)
    step("Step 1 of 4: Downloading the update…")
    source = _download_release_asset(release["source"])
    checksum_text = _download_release_asset(release["checksum"]).decode("ascii", "strict")
    step("Step 2 of 4: Checking it is genuine…")
    verify_update_payload(source, checksum_text, release["version"])
    step("Step 3 of 4: Installing…")
    target = (target or Path(__file__)).resolve()
    _ensure_data_dir()
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    if target.exists():
        _safe_copy_file(target, BACKUP_DIR / f"sharer-{APP_VERSION}.py")
    try:
        with tempfile.NamedTemporaryFile("wb", dir=target.parent, prefix=".sharer-update-", delete=False) as output:
            output.write(source)
            temporary = Path(output.name)
    except PermissionError as exc:
        raise PermissionError(f"Cannot write the update to {target.parent}. Move sharer.py to a folder you own (such as your home folder) and try again.") from exc
    try:
        if target.exists():
            _safe_chmod(temporary, target.stat().st_mode)
        _safe_replace(temporary, target)
    except PermissionError as exc:
        raise PermissionError(f"Permission denied updating {target}. Move sharer.py to a writable folder and try again.") from exc
    finally:
        temporary.unlink(missing_ok=True)
    backups = sorted(BACKUP_DIR.glob("sharer-*.py"), key=lambda item: item.stat().st_mtime, reverse=True)
    for old in backups[3:]:
        old.unlink(missing_ok=True)
    return target


def _rollback_update(old_version: str, target: Path | None = None) -> str | None:
    """Put the previous version back. Returns it, or None if that was impossible."""
    target = (target or Path(__file__)).resolve()
    try:
        data = (BACKUP_DIR / f"sharer-{old_version}.py").read_bytes()
        compile(data.decode("utf-8"), "sharer.py", "exec")
        with tempfile.NamedTemporaryFile("wb", dir=target.parent, prefix=".sharer-rollback-", delete=False) as output:
            output.write(data)
            temporary = Path(output.name)
        try:
            _safe_chmod(temporary, target.stat().st_mode)
            _safe_replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        VERSION_PATH.write_text(old_version + "\n", encoding="utf-8")
        ROLLBACK_NOTICE_PATH.write_text(f"{APP_VERSION}\n{old_version}\n", encoding="utf-8")
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} Version {APP_VERSION} did not start properly; restored {old_version}.\n")
        PENDING_UPDATE_PATH.unlink(missing_ok=True)
        return old_version
    except (OSError, ValueError, SyntaxError):
        try:
            PENDING_UPDATE_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def startup_update_guard(target: Path | None = None) -> str | None:
    """Call once at launch (never on import). The first launch after an update
    leaves a marker; the app clears it once its window is up. If the marker is
    still there next time, the new version crashed, so the old one is restored."""
    try:
        previous = VERSION_PATH.read_text(encoding="utf-8").strip() if VERSION_PATH.exists() else ""
        marker = json.loads(PENDING_UPDATE_PATH.read_text(encoding="utf-8")) if PENDING_UPDATE_PATH.exists() else None
    except (OSError, ValueError):
        return None
    if isinstance(marker, dict) and marker.get("to") == APP_VERSION and marker.get("from"):
        return _rollback_update(str(marker["from"]), target)
    if previous and previous != APP_VERSION and version_tuple(APP_VERSION) > version_tuple(previous):
        try:
            PENDING_UPDATE_PATH.write_text(json.dumps({"from": previous, "to": APP_VERSION}), encoding="utf-8")
        except OSError:
            pass
    return None


def confirm_update_started() -> None:
    try:
        PENDING_UPDATE_PATH.unlink(missing_ok=True)
    except OSError:
        pass


def restart_app() -> None:
    command = [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]]
    if os.name == "nt":
        subprocess.Popen(command, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
        os._exit(0)
    os.execv(sys.executable, command)


def launcher_paths() -> list[Path]:
    if os.name == "nt":
        return [Path.home() / "bin" / f"{LAUNCH_COMMAND}.cmd"]
    return [Path.home() / ".local" / "bin" / LAUNCH_COMMAND, Path.home() / "bin" / LAUNCH_COMMAND]


def launcher_installed() -> bool:
    return any(path.exists() for path in launcher_paths())


def _linux_desktop_paths() -> tuple[Path, Path]:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    desktop = data_home / "applications" / "friendly-folder-share.desktop"
    icon = data_home / "icons" / "hicolor" / "scalable" / "apps" / "friendly-folder-share.svg"
    return desktop, icon


def uninstall_sharer_command() -> None:
    """Remove the launcher, desktop shortcut, and PATH lines added by this app."""
    for path in launcher_paths():
        path.unlink(missing_ok=True)
    if os.name != "nt":
        desktop, icon = _linux_desktop_paths()
        desktop.unlink(missing_ok=True)
        icon.unlink(missing_ok=True)
        for startup in (Path.home() / ".profile", Path.home() / ".bashrc", Path.home() / ".zshrc", Path.home() / ".config" / "fish" / "config.fish"):
            try:
                text = startup.read_text(encoding="utf-8")
                cleaned = re.sub(r"\n*# Folder Share launcher\n[^\n]*\n", "\n", text)
                if cleaned != text:
                    startup.write_text(cleaned, encoding="utf-8")
            except OSError:
                pass


def install_sharer_command() -> str:
    """Install the per-user `sharer` terminal launcher without requiring admin rights."""
    if os.name == "nt":
        destinations = [Path.home() / "bin" / f"{LAUNCH_COMMAND}.cmd"]
        content = f'@echo off\n"{sys.executable}" "{Path(__file__).resolve()}" %*\n'
    else:
        destinations = [Path.home() / ".local" / "bin" / LAUNCH_COMMAND]
        if (Path.home() / "bin").exists():
            destinations.append(Path.home() / "bin" / LAUNCH_COMMAND)
        content = f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).resolve()}" "$@"\n'
    for destination in destinations:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists() or destination.read_text(encoding="utf-8", errors="ignore") != content:
            destination.write_text(content, encoding="utf-8")
            if os.name != "nt":
                _safe_chmod(destination, 0o700)
    launcher_dirs = sorted({str(destination.parent) for destination in destinations})
    if os.name == "nt":
        try:
            import ctypes
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                try:
                    current_path, value_type = winreg.QueryValueEx(key, "Path")
                except FileNotFoundError:
                    current_path, value_type = "", winreg.REG_EXPAND_SZ
                entries = [item for item in current_path.split(os.pathsep) if item]
                known = {item.casefold() for item in entries}
                changed = False
                for directory in launcher_dirs:
                    if directory.casefold() not in known:
                        entries.append(directory)
                        known.add(directory.casefold())
                        changed = True
                if changed:
                    winreg.SetValueEx(key, "Path", 0, value_type, os.pathsep.join(entries))
                    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None)
        except (ImportError, OSError, AttributeError):
            pass
    else:
        posix_line = 'export PATH="$HOME/.local/bin:$HOME/bin:$PATH"'
        fish_line = 'set -gx PATH "$HOME/.local/bin" "$HOME/bin" $PATH'
        active_shell = Path(os.environ.get("SHELL", "")).name
        candidates: list[tuple[Path, str]] = [
            (Path.home() / ".profile", posix_line),
            (Path.home() / ".bashrc", posix_line),
            (Path.home() / ".zshrc", posix_line),
            (Path.home() / ".config" / "fish" / "config.fish", fish_line),
        ]
        # Only touch files that already exist or match the active shell.
        for startup_file, line in candidates:
            is_active = (
                (active_shell == "bash" and startup_file.name == ".bashrc")
                or (active_shell == "zsh" and startup_file.name == ".zshrc")
                or (active_shell == "fish" and startup_file.name == "config.fish")
                or startup_file.name == ".profile"
            )
            if not (startup_file.exists() or is_active):
                continue
            try:
                startup_file.parent.mkdir(parents=True, exist_ok=True)
                existing = startup_file.read_text(encoding="utf-8", errors="ignore") if startup_file.exists() else ""
                if line not in existing:
                    prefix = existing.rstrip() + "\n\n" if existing.strip() else ""
                    startup_file.write_text(prefix + "# Folder Share launcher\n" + line + "\n", encoding="utf-8")
            except OSError:
                pass
        # Remove any broken/dummy desktop shortcut left by earlier builds.
        desktop, icon = _linux_desktop_paths()
        desktop.unlink(missing_ok=True)
        icon.unlink(missing_ok=True)
    return str(destinations[0])


def record_and_get_previous_version() -> str | None:
    try:
        _ensure_data_dir()
        previous = VERSION_PATH.read_text(encoding="utf-8").strip() if VERSION_PATH.exists() else None
        VERSION_PATH.parent.mkdir(parents=True, exist_ok=True)
        VERSION_PATH.write_text(APP_VERSION + "\n", encoding="utf-8")
        return previous
    except OSError:
        return None


def should_show_update_notice(previous_version: str | None) -> bool:
    if not previous_version or previous_version == APP_VERSION:
        return False
    return not (NOTICE_DISMISSED_PATH.exists() and NOTICE_DISMISSED_PATH.read_text(encoding="utf-8").strip() == APP_VERSION)


def should_show_command_notice(command_path: str) -> bool:
    token = str(Path(__file__).resolve())
    declined = COMMAND_NOTICE_DISMISSED_PATH.exists() and COMMAND_NOTICE_DISMISSED_PATH.read_text(encoding="utf-8").strip() == token
    return bool(command_path) and not launcher_installed() and not declined


def _trim_log_file() -> None:
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2 * 1024 * 1024:
            tail = LOG_PATH.read_bytes()[-512 * 1024:]
            LOG_PATH.write_bytes(tail)
    except OSError:
        pass


def _ensure_gui_session() -> None:
    if platform.system().lower() == "linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        _safe_print(
            "No graphical desktop session detected (DISPLAY and WAYLAND_DISPLAY are not set).\n"
            "Run Folder Share inside a desktop session, or connect with X11/Wayland forwarding.",
            file=sys.stderr,
        )
        raise SystemExit(1)


def detach_from_terminal() -> None:
    """Relaunch a terminal-launched GUI in the background with file logging."""
    _ensure_data_dir()
    _trim_log_file()
    if os.environ.get("FFS_DETACHED") == "1" or sys.stdout is None or sys.stderr is None:
        try:
            log = LOG_PATH.open("a", encoding="utf-8", buffering=1)
        except OSError:
            log = open(os.devnull, "w", encoding="utf-8")
        if sys.stdin is None or os.environ.get("FFS_DETACHED") == "1":
            sys.stdin = open(os.devnull, "r")
        sys.stdout = log
        sys.stderr = log
        return
    if os.environ.get("FFS_FOREGROUND") == "1" or "--foreground" in sys.argv or "--no-detach" in sys.argv:
        return
    try:
        attached = bool(sys.stdout and sys.stdout.isatty())
    except (OSError, AttributeError):
        attached = False
    if not attached:
        return
    _ensure_gui_session()
    exe = sys.executable
    if os.name == "nt":
        pythonw = Path(exe).with_name("pythonw.exe")
        if pythonw.exists():
            exe = str(pythonw)
    try:
        script_path = str(Path(__file__).resolve())
    except OSError:
        script_path = os.path.abspath(__file__)
    command = [exe, script_path, *sys.argv[1:]]
    environment = os.environ.copy()
    environment["FFS_DETACHED"] = "1"
    try:
        log = LOG_PATH.open("a", encoding="utf-8", buffering=1)
    except OSError:
        return
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT, "close_fds": True, "env": environment}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(command, **kwargs)
    finally:
        log.close()
    _safe_print(f"Folder Share is running in the background. Logs: {LOG_PATH}")
    raise SystemExit(0)


def cloudflared_asset_name() -> tuple[str, str]:
    """Return the official GitHub release asset and local filename."""
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "windows":
        arch = {"x86_64": "amd64", "amd64": "amd64", "arm64": "amd64", "aarch64": "amd64", "x86": "386", "i386": "386", "i686": "386"}.get(machine)
        if not arch:
            raise RuntimeError(f"This computer's processor ({machine}) is not supported automatically.")
        return f"cloudflared-windows-{arch}.exe", "cloudflared.exe"
    if system == "darwin":
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
        if not arch:
            raise RuntimeError(f"This Mac processor ({machine}) is not supported automatically.")
        return f"cloudflared-darwin-{arch}.tgz", "cloudflared"
    if system == "linux":
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64", "armv7l": "arm", "armv6l": "arm", "armhf": "armhf", "i386": "386", "i686": "386", "x86": "386"}.get(machine)
        if not arch:
            raise RuntimeError(f"This computer's processor ({machine}) is not supported automatically.")
        return f"cloudflared-linux-{arch}", "cloudflared"
    raise RuntimeError(f"This operating system ({system}) is not supported automatically.")


def find_cloudflared() -> str | None:
    """Locate an existing cloudflared binary on PATH or common system/user locations."""
    found = shutil.which("cloudflared")
    if found:
        return found
    filename = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    local_bin = CLOUDFLARED_DIR / filename
    if local_bin.is_file() and (os.name == "nt" or os.access(local_bin, os.X_OK)):
        return str(local_bin)
    if os.name != "nt":
        for candidate in (
            Path("/opt/homebrew/bin/cloudflared"),
            Path("/usr/local/bin/cloudflared"),
            Path.home() / ".local" / "bin" / "cloudflared",
            Path("/usr/bin/cloudflared"),
        ):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def ensure_cloudflared(status_callback=None) -> str:
    """Find cloudflared or download the official latest release automatically."""
    def report(text, fraction=None):
        if status_callback:
            status_callback(text, fraction)

    existing = find_cloudflared()
    if existing:
        return existing
    asset, filename = cloudflared_asset_name()
    CLOUDFLARED_DIR.mkdir(parents=True, exist_ok=True)
    destination = CLOUDFLARED_DIR / filename
    report("Checking the secure internet component…", 0.02)
    download_url = None
    try:
        api_request = urllib.request.Request(
            "https://api.github.com/repos/cloudflare/cloudflared/releases/latest",
            headers={"User-Agent": "FriendlyFolderShare/1.0", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(api_request, timeout=20, context=_ssl_context()) as response:
            release = json.loads(response.read().decode("utf-8"))
        download_url = next((item["browser_download_url"] for item in release.get("assets", []) if item.get("name") == asset), None)
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        download_url = None
    if not download_url:
        # Fallback avoids GitHub API rate-limits on shared Wi-Fi/CGNAT networks.
        download_url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{asset}"
    if not download_url.startswith("https://"):
        raise RuntimeError(f"The official download for {asset} was not found.")
    temporary = destination.with_suffix(destination.suffix + ".download")
    try:
        with urllib.request.urlopen(urllib.request.Request(download_url, headers={"User-Agent": "FriendlyFolderShare/1.0"}), timeout=120, context=_ssl_context()) as response, temporary.open("wb") as output:
            total = int(response.headers.get("Content-Length", "0") or 0)
            downloaded = 0
            started = time.monotonic()
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                output.write(chunk)
                downloaded += len(chunk)
                elapsed = max(time.monotonic() - started, 0.01)
                speed = downloaded / elapsed
                remaining = ((total - downloaded) / speed) if total and speed else None
                if remaining is not None:
                    eta = f"about {int(remaining // 60)}m {int(remaining % 60):02d}s left"
                    fraction = min(downloaded / total, 0.99)
                    report(f"Downloading secure component… {format_size(downloaded)} of {format_size(total)} at {format_size(int(speed))}/s • {eta}", fraction)
                else:
                    report(f"Downloading secure component… {format_size(downloaded)} received", None)
        report("Finishing secure component setup…", 0.99)
        if asset.endswith(".tgz"):
            with tarfile.open(temporary, "r:gz") as archive:
                member = next((item for item in archive.getmembers() if item.isfile() and (item.name.endswith("/cloudflared") or item.name == "cloudflared")), None)
                extracted_file = archive.extractfile(member) if member else None
                if not extracted_file:
                    raise RuntimeError("The downloaded package did not contain the expected program.")
                with extracted_file, destination.open("wb") as out:
                    shutil.copyfileobj(extracted_file, out)
        else:
            temporary.replace(destination)
        if os.name != "nt":
            _safe_chmod(destination, 0o700)
        return str(destination)
    finally:
        temporary.unlink(missing_ok=True)


class _QrEncoder:
    """Minimal ISO/IEC 18004 QR Code encoder (Byte mode, ECC Level M, Versions 1-15)."""

    # (data_codewords, ec_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw)
    _EC_M = {
        1: (16, 10, 1, 16, 0, 0),
        2: (28, 16, 1, 28, 0, 0),
        3: (44, 26, 1, 44, 0, 0),
        4: (64, 18, 2, 32, 0, 0),
        5: (86, 24, 2, 43, 0, 0),
        6: (108, 16, 4, 27, 0, 0),
        7: (124, 18, 4, 31, 0, 0),
        8: (154, 22, 2, 38, 2, 39),
        9: (182, 22, 3, 36, 2, 37),
        10: (216, 26, 4, 43, 1, 44),
        11: (254, 30, 1, 50, 4, 51),
        12: (290, 22, 6, 36, 2, 37),
        13: (334, 22, 8, 37, 1, 38),
        14: (365, 24, 4, 40, 5, 41),
        15: (415, 24, 5, 41, 5, 42),
    }
    _ALIGN = {
        1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30),
        6: (6, 34), 7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50),
        11: (6, 30, 54), 12: (6, 32, 58), 13: (6, 34, 62), 14: (6, 26, 46, 66), 15: (6, 26, 48, 70),
    }
    _GF_EXP = [0] * 512
    _GF_LOG = [0] * 256
    _v = 1
    for _i in range(255):
        _GF_EXP[_i] = _v
        _GF_EXP[_i + 255] = _v
        _GF_LOG[_v] = _i
        _v = ((_v << 1) ^ 0x11D) if (_v & 0x80) else (_v << 1)

    @classmethod
    def _gf_mul(cls, a: int, b: int) -> int:
        return 0 if (a == 0 or b == 0) else cls._GF_EXP[cls._GF_LOG[a] + cls._GF_LOG[b]]

    @classmethod
    def _rs_gen_poly(cls, degree: int) -> list[int]:
        poly = [1]
        for i in range(degree):
            nxt = [0] * (len(poly) + 1)
            root = cls._GF_EXP[i]
            for j, coeff in enumerate(poly):
                nxt[j] ^= coeff
                nxt[j + 1] ^= cls._gf_mul(coeff, root)
            poly = nxt
        return poly

    @classmethod
    def _rs_encode(cls, data: bytes, ec_len: int) -> list[int]:
        gen = cls._rs_gen_poly(ec_len)
        rem = list(data) + [0] * ec_len
        for i in range(len(data)):
            factor = rem[i]
            if factor:
                for j in range(1, len(gen)):
                    rem[i + j] ^= cls._gf_mul(gen[j], factor)
        return rem[len(data):]

    @classmethod
    def encode(cls, text: str) -> list[list[bool]]:
        payload = text.encode("utf-8")
        version = 0
        for v in range(1, 16):
            cc_bits = 8 if v <= 9 else 16
            cap_bits = cls._EC_M[v][0] * 8
            if 4 + cc_bits + len(payload) * 8 <= cap_bits:
                version = v
                break
        if not version:
            raise ValueError("QR payload is too long.")
        data_cw, ec_cw, g1_b, g1_d, g2_b, g2_d = cls._EC_M[version]
        bits: list[int] = [0, 1, 0, 0]  # Byte mode
        cc_bits = 8 if version <= 9 else 16
        for shift in range(cc_bits - 1, -1, -1):
            bits.append((len(payload) >> shift) & 1)
        for byte in payload:
            for shift in range(7, -1, -1):
                bits.append((byte >> shift) & 1)
        cap_bits = data_cw * 8
        for _ in range(min(4, cap_bits - len(bits))):
            bits.append(0)
        while len(bits) % 8:
            bits.append(0)
        codewords = [sum(bits[i + b] << (7 - b) for b in range(8)) for i in range(0, len(bits), 8)]
        pad = (0xEC, 0x11)
        while len(codewords) < data_cw:
            codewords.append(pad[(len(codewords) - len(bits) // 8) % 2])

        data_blocks: list[bytes] = []
        ec_blocks: list[list[int]] = []
        pos = 0
        for count, length in ((g1_b, g1_d), (g2_b, g2_d)):
            for _ in range(count):
                blk = bytes(codewords[pos:pos + length])
                pos += length
                data_blocks.append(blk)
                ec_blocks.append(cls._rs_encode(blk, ec_cw))

        stream_bits: list[int] = []
        max_d = max(len(b) for b in data_blocks)
        for i in range(max_d):
            for blk in data_blocks:
                if i < len(blk):
                    for s in range(7, -1, -1):
                        stream_bits.append((blk[i] >> s) & 1)
        for i in range(ec_cw):
            for blk in ec_blocks:
                for s in range(7, -1, -1):
                    stream_bits.append((blk[i] >> s) & 1)

        size = version * 4 + 17
        grid = [[False] * size for _ in range(size)]
        func = [[False] * size for _ in range(size)]

        def set_fn(r: int, c: int, val: bool) -> None:
            grid[r][c] = val
            func[r][c] = True

        # Finder patterns + separators
        for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
            for dr in range(-1, 8):
                for dc in range(-1, 8):
                    r, c = fr + dr, fc + dc
                    if 0 <= r < size and 0 <= c < size:
                        if 0 <= dr <= 6 and 0 <= dc <= 6:
                            val = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                        else:
                            val = False
                        set_fn(r, c, val)
        # Alignment patterns
        centers = cls._ALIGN[version]
        for ar in centers:
            for ac in centers:
                if func[ar][ac]:
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        set_fn(ar + dr, ac + dc, max(abs(dr), abs(dc)) != 1)
        # Timing patterns + dark module
        for i in range(8, size - 8):
            if not func[6][i]:
                set_fn(6, i, i % 2 == 0)
            if not func[i][6]:
                set_fn(i, 6, i % 2 == 0)
        set_fn(4 * version + 9, 8, True)
        # Reserve format info
        for i in range(9):
            if i != 6:
                func[8][i] = True
                func[i][8] = True
        for i in range(8):
            func[8][size - 1 - i] = True
            func[size - 1 - i][8] = True
        # Version info (v >= 7)
        if version >= 7:
            rem = version
            for _ in range(12):
                rem = (rem << 1) ^ (0x1F25 if (rem >> 11) else 0)
            ver_bits = (version << 12) | rem
            for i in range(18):
                bit = bool((ver_bits >> i) & 1)
                a, b = i // 3, size - 11 + (i % 3)
                set_fn(a, b, bit)
                set_fn(b, a, bit)

        # Place data bits
        bit_idx = 0
        up = True
        col = size - 1
        while col > 0:
            if col == 6:
                col -= 1
            rows = range(size - 1, -1, -1) if up else range(size)
            for r in rows:
                for c in (col, col - 1):
                    if not func[r][c]:
                        grid[r][c] = bool(stream_bits[bit_idx]) if bit_idx < len(stream_bits) else False
                        bit_idx += 1
            col -= 2
            up = not up

        def mask_fn(m: int, r: int, c: int) -> bool:
            if m == 0: return (r + c) % 2 == 0
            if m == 1: return r % 2 == 0
            if m == 2: return c % 3 == 0
            if m == 3: return (r + c) % 3 == 0
            if m == 4: return ((r // 2) + (c // 3)) % 2 == 0
            if m == 5: return ((r * c) % 2) + ((r * c) % 3) == 0
            if m == 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
            return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0

        def apply_format(mat: list[list[bool]], mask_id: int) -> None:
            fmt_data = mask_id  # ECC M = 00 -> 00_xxx
            rem = fmt_data
            for _ in range(10):
                rem = (rem << 1) ^ (0x537 if (rem >> 9) else 0)
            fmt = ((fmt_data << 10) | rem) ^ 0x5412
            coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
            coords2 = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8), (size - 5, 8), (size - 6, 8), (size - 7, 8), (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5), (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
            for i in range(15):
                bit = bool((fmt >> (14 - i)) & 1)
                r1, c1 = coords1[i]
                r2, c2 = coords2[i]
                mat[r1][c1] = bit
                mat[r2][c2] = bit

        def penalty(mat: list[list[bool]]) -> int:
            score = 0
            for r in range(size):
                run_c = run_r = 1
                for c in range(1, size):
                    run_c = run_c + 1 if mat[r][c] == mat[r][c - 1] else 1
                    if run_c == 5: score += 3
                    elif run_c > 5: score += 1
                    run_r = run_r + 1 if mat[c][r] == mat[c - 1][r] else 1
                    if run_r == 5: score += 3
                    elif run_r > 5: score += 1
            for r in range(size - 1):
                for c in range(size - 1):
                    v = mat[r][c]
                    if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                        score += 3
            p1, p2 = (True, False, True, True, True, False, True, False, False, False, False), (False, False, False, False, True, False, True, True, True, False, True)
            for r in range(size):
                row = mat[r]
                col_vals = [mat[k][r] for k in range(size)]
                for i in range(size - 10):
                    s1 = tuple(row[i:i + 11])
                    s2 = tuple(col_vals[i:i + 11])
                    if s1 == p1 or s1 == p2: score += 40
                    if s2 == p1 or s2 == p2: score += 40
            dark = sum(1 for r in mat for v in r if v)
            pct = abs(dark * 100 // (size * size) - 50) // 5
            return score + pct * 10

        best_grid = None
        best_score = 10**9
        for m in range(8):
            cand = [[(grid[r][c] ^ mask_fn(m, r, c)) if not func[r][c] else grid[r][c] for c in range(size)] for r in range(size)]
            apply_format(cand, m)
            sc = penalty(cand)
            if sc < best_score:
                best_score = sc
                best_grid = cand
        return best_grid  # type: ignore[return-value]


def _write_qr_png(matrix: list[list[bool]], destination: Path, scale: int = 8, border: int = 4) -> None:
    """Write a crisp black-on-white PNG from a boolean QR matrix using stdlib zlib."""
    n = len(matrix)
    dim = (n + border * 2) * scale
    raw = bytearray()
    white_row = b"\x00" + b"\xff" * dim
    for _ in range(border * scale):
        raw.extend(white_row)
    for row in matrix:
        line = bytearray(b"\x00")
        line.extend(b"\xff" * (border * scale))
        for cell in row:
            line.extend((b"\x00" if cell else b"\xff") * scale)
        line.extend(b"\xff" * (border * scale))
        for _ in range(scale):
            raw.extend(line)
    for _ in range(border * scale):
        raw.extend(white_row)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 0, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
    destination.write_bytes(png)


def _write_qr_ppm(matrix: list[list[bool]], destination: Path, scale: int = 8, border: int = 4) -> None:
    """Write a binary PPM fallback for legacy Tk 8.5 installations."""
    n = len(matrix)
    dim = (n + border * 2) * scale
    out = bytearray(f"P6\n{dim} {dim}\n255\n".encode("ascii"))
    white_row = b"\xff\xff\xff" * dim
    for _ in range(border * scale):
        out.extend(white_row)
    for row in matrix:
        line = bytearray(b"\xff\xff\xff" * (border * scale))
        for cell in row:
            line.extend((b"\x00\x00\x00" if cell else b"\xff\xff\xff") * scale)
        line.extend(b"\xff\xff\xff" * (border * scale))
        for _ in range(scale):
            out.extend(line)
    for _ in range(border * scale):
        out.extend(white_row)
    destination.write_bytes(bytes(out))


def make_qr_image(data: str, destination: Path, status_callback=None) -> Path:
    """Create a QR PNG image using the built-in pure-Python QR encoder (zero dependencies)."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    matrix = _QrEncoder.encode(data)
    scale = 7 if len(matrix) <= 37 else (6 if len(matrix) <= 53 else 5)
    _write_qr_png(matrix, destination, scale=scale, border=4)
    return destination


def local_ips() -> list[str]:
    """Discover all non-loopback LAN/hotspot IPv4 addresses (works offline without internet)."""
    found: list[str] = []

    def add(candidate: str) -> None:
        candidate = candidate.strip()
        try:
            addr = ipaddress.IPv4Address(candidate)
        except ValueError:
            return
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
            return
        if candidate not in found:
            found.append(candidate)

    for target in (("8.8.8.8", 80), ("192.0.2.1", 80), ("10.255.255.255", 1), ("192.168.1.1", 80), ("192.168.43.1", 80), ("172.20.10.1", 80)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(target)
                add(sock.getsockname()[0])
        except OSError:
            pass

    system = platform.system().lower()
    if system == "linux" and shutil.which("ip"):
        try:
            out = subprocess.check_output(["ip", "-4", "-o", "addr", "show", "scope", "global"], text=True, stderr=subprocess.DEVNULL, timeout=3)
            for match in re.finditer(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/", out):
                add(match.group(1))
        except (OSError, subprocess.SubprocessError):
            pass
    elif system == "darwin" and shutil.which("ifconfig"):
        try:
            out = subprocess.check_output(["ifconfig"], text=True, stderr=subprocess.DEVNULL, timeout=3)
            for match in re.finditer(r"\binet\s+(\d+\.\d+\.\d+\.\d+)\b", out):
                add(match.group(1))
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except OSError:
        pass
    return found


def local_ip() -> str:
    """Best-effort primary LAN IP discovery; falls back safely to localhost."""
    ips = local_ips()
    return ips[0] if ips else "127.0.0.1"


def safe_child(root: Path, relative: str) -> Path:
    """Resolve a URL path and ensure it remains inside root."""
    relative = unquote(relative).replace("\\", "/").lstrip("/")
    if ".folder_share_uploads" in Path(relative).parts:
        raise PermissionError("That path is reserved for active uploads")
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        raise PermissionError("That path is outside the shared folder")
    return candidate


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return str(size)


def validate_name(name: str) -> str:
    """Validate a file/folder name typed by a person (rename, new folder)."""
    name = name.strip()
    if not name or name in {".", ".."}:
        raise ValueError("Please enter a name.")
    if "/" in name or "\\" in name:
        raise ValueError("Names cannot contain / or \\.")
    if name.casefold() in RESERVED_NAMES:
        raise ValueError("That name is reserved by Folder Share. Please choose another.")
    if any(ord(char) < 32 for char in name) or any(char in name for char in '<>:"|?*'):
        raise ValueError('Names cannot contain < > : " | ? * or control characters.')
    if name.endswith((" ", ".")):
        raise ValueError("Names cannot end with a space or a dot.")
    if name.split(".")[0].upper() in WINDOWS_RESERVED:
        raise ValueError("That name is reserved by Windows. Please choose another.")
    if len(name.encode("utf-8")) > 255:
        raise ValueError("That name is too long.")
    return name


def clean_upload_name(name: str) -> str:
    """Make an uploaded file name safe on every operating system."""
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    if not name or name in {".", ".."}:
        name = "file"
    if name.casefold() in RESERVED_NAMES or name.split(".")[0].upper() in WINDOWS_RESERVED:
        name = "_" + name
    if len(name.encode("utf-8")) > 240:
        path = Path(name)
        name = path.stem[:150] + path.suffix[:20]
    return name


def unique_path(folder: Path, name: str) -> Path:
    """Return folder/name, or 'name (1).ext', 'name (2).ext' ... if taken."""
    candidate = folder / name
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem, suffix = Path(name).stem, Path(name).suffix
    for number in range(1, 1000):
        candidate = folder / f"{stem} ({number}){suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise ValueError("There are too many files with that name already.")


def friendly_error(exc: BaseException) -> str:
    """Plain-language message that never leaks the owner's disk paths."""
    if isinstance(exc, OSError):
        if exc.errno is None:  # our own PermissionError("...") messages are already friendly
            return str(exc)
        if exc.errno == errno.ENOSPC:
            return "The owner's disk is full."
        if exc.errno == errno.EROFS:
            return "The owner's folder is on a read-only disk."
        if exc.errno in (errno.EACCES, errno.EPERM):
            return "The owner's computer does not allow that change."
        if exc.errno == errno.ENOENT:
            return "That file or folder no longer exists. Refresh the page and try again."
        if exc.errno == errno.EEXIST:
            return "Something with that name already exists."
        if exc.errno == errno.ENAMETOOLONG:
            return "That name is too long."
        return "That action could not be completed on the owner's computer."
    if isinstance(exc, ValueError):
        return str(exc)
    return "Something went wrong. Please try again."


def client_ip_for(peer: str, headers) -> str:
    """Real visitor address. Behind the local Cloudflare tunnel every request
    arrives from loopback, so forwarding headers are trusted only then."""
    if peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        candidate = (headers.get("CF-Connecting-IP") or (headers.get("X-Forwarded-For") or "").split(",")[0]).strip()
        if candidate:
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    return peer


def _entry_info(root: Path, item: Path):
    """(is_dir, size) for entries inside the shared folder, else None.
    Skips broken symlinks, unreadable entries and symlinks leaving the folder."""
    stat_info = _entry_stat(root, item)
    return (stat_info[0], stat_info[1]) if stat_info is not None else None


def _entry_stat(root: Path, item: Path) -> tuple[bool, int, float] | None:
    """(is_dir, size, mtime) for entries inside the shared folder, else None."""
    try:
        item.resolve().relative_to(root.resolve())
        stat = item.stat()
        return item.is_dir(), stat.st_size, stat.st_mtime
    except (OSError, ValueError, RuntimeError):
        return None


def sync_tree_rows(tree, rows) -> None:
    """Bring a ttk.Treeview up to date with rows = [(iid, values), ...] without
    rebuilding it, so the owner's selection, focus and scroll position survive.
    Existing rows keep their place; new rows are added at the end."""
    wanted = {iid for iid, _ in rows}
    for iid in list(tree.get_children()):
        if iid not in wanted:
            tree.delete(iid)
    for iid, values in rows:
        if tree.exists(iid):
            tree.item(iid, values=values)
        else:
            tree.insert("", "end", iid=iid, values=values)


class ShareState:
    def __init__(self, folder: Path, password: str):
        self.folder = folder.resolve()
        self.salt = secrets.token_bytes(16)
        self.password_hash = self._hash(password)
        self.upload_names: dict[str, str] = {}
        self.connection_id = secrets.token_urlsafe(18)
        self.sessions: dict[str, dict] = {}
        self.login_failures: dict[str, list[float]] = {}
        self.upload_locks: dict[str, threading.Lock] = {}
        self.lock = threading.Lock()
        self._cleanup_upload_parts()

    def _hash(self, password: str) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), self.salt, PBKDF2_ITERATIONS)

    def authenticate(self, supplied: str) -> bool:
        with self.lock:
            salt = self.salt
            expected = self.password_hash
        candidate = hashlib.pbkdf2_hmac("sha256", supplied.encode("utf-8"), salt, PBKDF2_ITERATIONS)
        return secrets.compare_digest(candidate, expected)

    def update_password(self, new_password: str) -> int:
        """Rotate password hash and revoke existing visitor sessions. Returns revoked session count."""
        new_salt = secrets.token_bytes(16)
        new_hash = hashlib.pbkdf2_hmac("sha256", new_password.encode("utf-8"), new_salt, PBKDF2_ITERATIONS)
        with self.lock:
            self.salt = new_salt
            self.password_hash = new_hash
            revoked = sum(1 for item in self.sessions.values() if item.get("nickname"))
            self.sessions.clear()
            self.login_failures.clear()
        return revoked

    def login_allowed(self, address: str) -> bool:
        now = time.time()
        with self.lock:
            attempts = [stamp for stamp in self.login_failures.get(address, []) if now - stamp < LOGIN_WINDOW_SECONDS]
            self.login_failures[address] = attempts
            return len(attempts) < LOGIN_MAX_FAILURES

    def record_login_failure(self, address: str) -> float:
        """Record a wrong password. Returns how long to slow the reply down (seconds)."""
        now = time.time()
        with self.lock:
            if len(self.login_failures) > 2000:
                self.login_failures = {key: [t for t in value if now - t < LOGIN_WINDOW_SECONDS] for key, value in self.login_failures.items()}
                self.login_failures = {key: value for key, value in self.login_failures.items() if value}
            attempts = self.login_failures.setdefault(address, [])
            attempts.append(now)
            return min(0.5 * len(attempts), 5.0)

    def clear_login_failures(self, address: str) -> None:
        with self.lock:
            self.login_failures.pop(address, None)

    def _cleanup_upload_parts(self) -> None:
        upload_dir = self.folder / ".folder_share_uploads"
        if not upload_dir.is_dir():
            return
        cutoff = time.time() - UPLOAD_PART_MAX_AGE
        try:
            for part in upload_dir.iterdir():
                try:
                    if part.suffix in {".part", ".json"} and part.stat().st_mtime < cutoff:
                        part.unlink(missing_ok=True)
                except OSError:
                    pass
        except OSError:
            pass

    def new_session(self, address: str, user_agent: str) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            self.sessions[token] = {
                "expires": now + SESSION_SECONDS,
                "nickname": None,
                "address": address,
                "user_agent": user_agent[:180],
                "connected_at": now,
                "last_seen": now,
            }
        return token

    def valid_session(self, token: str | None) -> bool:
        if not token:
            return False
        with self.lock:
            session = self.sessions.get(token)
            if not session or session["expires"] < time.time():
                self.sessions.pop(token, None)
                return False
            return True

    def session(self, token: str | None) -> dict | None:
        if not self.valid_session(token):
            return None
        with self.lock:
            return dict(self.sessions[token])

    def touch(self, token: str | None) -> None:
        if not token:
            return
        with self.lock:
            session = self.sessions.get(token)
            if session:
                session["last_seen"] = time.time()

    def set_nickname(self, token: str | None, nickname: str) -> tuple[bool, str]:
        nickname = " ".join(nickname.strip().split())
        if not 2 <= len(nickname) <= 32:
            return False, "Choose a nickname between 2 and 32 characters."
        if any(ord(char) < 32 for char in nickname):
            return False, "The nickname contains an invalid character."
        if not token:
            return False, "Your session has expired. Please sign in again."
        with self.lock:
            session = self.sessions.get(token)
            if not session or session["expires"] < time.time():
                self.sessions.pop(token, None)
                return False, "Your session has expired. Please sign in again."
            used = {item["nickname"].casefold() for key, item in self.sessions.items() if key != token and item.get("nickname")}
            if nickname.casefold() in used:
                return False, "That nickname is already in use. Please choose another one."
            session["nickname"] = nickname
            session["last_seen"] = time.time()
        return True, ""

    def devices(self) -> list[tuple[str, dict]]:
        now = time.time()
        result = []
        with self.lock:
            expired = [token for token, item in self.sessions.items() if item["expires"] < now]
            for token in expired:
                self.sessions.pop(token, None)
            for token, item in self.sessions.items():
                if item.get("nickname"):
                    record = dict(item)
                    record["online"] = now - item["last_seen"] < 90
                    result.append((token, record))
        return sorted(result, key=lambda pair: pair[1]["connected_at"])

    def revoke_session(self, token: str) -> bool:
        with self.lock:
            return self.sessions.pop(token, None) is not None

    def forget(self, token: str | None) -> None:
        if token:
            with self.lock:
                self.sessions.pop(token, None)


class MdnsResponder:
    """Zero-dependency mDNS + DNS-SD responder so same-Wi-Fi devices can visit sharer.local."""

    MULTICAST_IP = "224.0.0.251"
    PORT = 5353
    SERVICE_TYPE = "_http._tcp.local"
    SERVICE_ENUM = "_services._dns-sd._udp.local"

    def __init__(self, hostname: str = "sharer.local"):
        self.hostname = hostname.rstrip(".").lower()
        self.ip = ""
        self.ips: list[str] = []
        self.http_port = 80
        self.sock: socket.socket | None = None
        self.running = False
        self.thread: threading.Thread | None = None
        self._helper_proc: subprocess.Popen | None = None
        self.service_instance = f"friendly-folder-share.{self.SERVICE_TYPE}"

    @staticmethod
    def _encode_name(name: str) -> bytes:
        out = bytearray()
        for label in name.rstrip(".").split("."):
            if not label:
                continue
            encoded = label.encode("utf-8", "ignore")[:63]
            out.append(len(encoded))
            out.extend(encoded)
        out.append(0)
        return bytes(out)

    @staticmethod
    def _decode_name(packet: bytes, offset: int) -> tuple[str, int] | None:
        labels: list[str] = []
        jumped = False
        end_offset = offset
        seen: set[int] = set()
        while offset < len(packet):
            if offset in seen:
                return None
            seen.add(offset)
            length = packet[offset]
            if length == 0:
                if not jumped:
                    end_offset = offset + 1
                return ".".join(labels).lower(), end_offset
            if (length & 0xC0) == 0xC0:
                if offset + 1 >= len(packet):
                    return None
                if not jumped:
                    end_offset = offset + 2
                offset = ((length & 0x3F) << 8) | packet[offset + 1]
                jumped = True
                continue
            offset += 1
            if offset + length > len(packet):
                return None
            labels.append(packet[offset:offset + length].decode("utf-8", "ignore"))
            offset += length
        return None

    def _parse_query_details(self, packet: bytes) -> tuple[bytes, list[tuple[str, int, int]]]:
        if len(packet) < 12:
            return b"\x00\x00", []
        txid = packet[0:2]
        flags, qdcount = struct.unpack(">HH", packet[2:6])
        if flags & 0x8000:
            return txid, []  # ignore responses
        offset = 12
        queries: list[tuple[str, int, int]] = []
        for _ in range(qdcount):
            decoded = self._decode_name(packet, offset)
            if not decoded or decoded[1] + 4 > len(packet):
                break
            name, offset = decoded
            qtype, qclass = struct.unpack(">HH", packet[offset:offset + 4])
            offset += 4
            queries.append((name, qtype, qclass))
        return txid, queries

    def parse_queries(self, packet: bytes) -> list[tuple[str, int, int]]:
        _, queries = self._parse_query_details(packet)
        return queries

    @staticmethod
    def _rr(name_bytes: bytes, rtype: int, rclass: int, ttl: int, rdata: bytes) -> bytes:
        return name_bytes + struct.pack(">HHIH", rtype, rclass, ttl, len(rdata)) + rdata

    def _srv_rdata(self) -> bytes:
        return struct.pack(">HHH", 0, 0, self.http_port) + self._encode_name(self.hostname)

    @staticmethod
    def _txt_rdata() -> bytes:
        entry = b"path=/"
        return bytes([len(entry)]) + entry

    def build_response(self, ip: str, ttl: int = 120, txid: bytes = b"\x00\x00", question: bytes = b"", cache_flush: bool = True, empty: bool = False) -> bytes:
        qname = self._encode_name(self.hostname)
        qdcount = 1 if question else 0
        ancount = 0 if empty else 1
        header = txid + struct.pack(">HHHHH", 0x8400, qdcount, ancount, 0, 0)
        if empty:
            return header + question
        rr_class = 0x8001 if cache_flush else 0x0001
        answer = self._rr(qname, 1, rr_class, ttl, socket.inet_aton(ip))
        return header + question + answer

    def build_service_response(self, ip: str, ttl: int = 120, txid: bytes = b"\x00\x00", question: bytes = b"", cache_flush: bool = True, enum_only: bool = False) -> bytes:
        rr_flush = 0x8001 if cache_flush else 0x0001
        rr_shared = 0x0001
        qdcount = 1 if question else 0
        if enum_only:
            ptr = self._rr(self._encode_name(self.SERVICE_ENUM), 12, rr_shared, ttl, self._encode_name(self.SERVICE_TYPE))
            return txid + struct.pack(">HHHHH", 0x8400, qdcount, 1, 0, 0) + question + ptr
        ptr = self._rr(self._encode_name(self.SERVICE_TYPE), 12, rr_shared, ttl, self._encode_name(self.service_instance))
        srv = self._rr(self._encode_name(self.service_instance), 33, rr_flush, ttl, self._srv_rdata())
        txt = self._rr(self._encode_name(self.service_instance), 16, rr_flush, ttl, self._txt_rdata())
        a_rec = self._rr(self._encode_name(self.hostname), 1, rr_flush, ttl, socket.inet_aton(ip))
        return txid + struct.pack(">HHHHH", 0x8400, qdcount, 1, 0, 3) + question + ptr + srv + txt + a_rec

    def _select_ip_for(self, peer_ip: str) -> str:
        if len(self.ips) <= 1:
            return self.ip
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect((peer_ip, 9))
                route_ip = probe.getsockname()[0]
                if route_ip in self.ips:
                    return route_ip
        except OSError:
            pass
        peer_prefix = peer_ip.rsplit(".", 1)[0]
        for candidate in self.ips:
            if candidate.rsplit(".", 1)[0] == peer_prefix:
                return candidate
        return self.ip

    def _start_system_daemon_helper(self, ip: str) -> bool:
        try:
            system = platform.system().lower()
            kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if system == "darwin" and shutil.which("dns-sd"):
                self._helper_proc = subprocess.Popen(
                    ["dns-sd", "-P", "Friendly Folder Share", "_http._tcp", "local", str(self.http_port), self.hostname, ip],
                    **kwargs,
                )
            elif system == "linux" and Path("/run/avahi-daemon/socket").exists() and shutil.which("avahi-publish"):
                self._helper_proc = subprocess.Popen(
                    ["avahi-publish", "-a", "-R", self.hostname, ip],
                    **kwargs,
                )
            else:
                return False
            time.sleep(0.15)
            if self._helper_proc.poll() is not None:
                self._helper_proc = None
                return False
            return True
        except OSError:
            self._helper_proc = None
            return False

    def start(self, ip_or_ips: str | list[str] | tuple[str, ...], http_port: int = 80) -> bool:
        candidates = [ip_or_ips] if isinstance(ip_or_ips, str) else list(ip_or_ips)
        clean_ips: list[str] = []
        for candidate in candidates:
            candidate = (candidate or "").strip()
            if not candidate or candidate.startswith("127."):
                continue
            try:
                socket.inet_aton(candidate)
            except OSError:
                continue
            if candidate not in clean_ips:
                clean_ips.append(candidate)
        if not clean_ips:
            return False
        self.ips = clean_ips
        self.ip = clean_ips[0]
        self.http_port = int(http_port) or 80

        helper_ok = self._start_system_daemon_helper(self.ip)
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            sock.bind(("", self.PORT))
            joined = 0
            for iface_ip in self.ips:
                try:
                    mreq = struct.pack("4s4s", socket.inet_aton(self.MULTICAST_IP), socket.inet_aton(iface_ip))
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                    joined += 1
                except OSError:
                    pass
            if joined == 0:
                mreq = struct.pack("4s4s", socket.inet_aton(self.MULTICAST_IP), socket.inet_aton("0.0.0.0"))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
            except OSError:
                pass
            sock.settimeout(0.5)
        except OSError:
            return helper_ok
        self.sock = sock
        self.running = True
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        self._announce(ttl=120)
        return True

    def _send_multicast(self, packet: bytes, iface_ip: str) -> None:
        if not self.sock:
            return
        try:
            self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(iface_ip))
        except OSError:
            pass
        self.sock.sendto(packet, (self.MULTICAST_IP, self.PORT))

    def _announce(self, ttl: int = 120) -> None:
        if not self.sock or not self.ips:
            return
        for iface_ip in self.ips:
            try:
                self._send_multicast(self.build_response(iface_ip, ttl=ttl), iface_ip)
                self._send_multicast(self.build_service_response(iface_ip, ttl=ttl), iface_ip)
            except OSError:
                pass

    def _serve(self) -> None:
        last_announce = time.monotonic()
        burst_delays = [0.25, 1.0]
        while self.running and self.sock:
            now = time.monotonic()
            if burst_delays and now - last_announce >= burst_delays[0]:
                burst_delays.pop(0)
                self._announce(ttl=120)
                last_announce = time.monotonic()
            elif not burst_delays and now - last_announce >= 25.0:
                self._announce(ttl=120)
                last_announce = time.monotonic()
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            txid, queries = self._parse_query_details(data)
            if not queries:
                continue
            legacy_unicast = addr[1] != self.PORT
            reply_ip = self._select_ip_for(addr[0])
            host_queries = [(n, qt, qc) for n, qt, qc in queries if n == self.hostname and (qc & 0x7FFF) in (1, 255)]
            if host_queries:
                a_match = next(((n, qt, qc) for n, qt, qc in host_queries if qt in (1, 255)), None)
                if a_match:
                    n, qt, qc = a_match
                    if legacy_unicast:
                        q_bytes = self._encode_name(n) + struct.pack(">HH", qt, qc & 0x7FFF)
                        pkt = self.build_response(reply_ip, ttl=10, txid=txid, question=q_bytes, cache_flush=False)
                        try:
                            self.sock.sendto(pkt, addr)
                        except OSError:
                            pass
                    else:
                        pkt = self.build_response(reply_ip, ttl=120)
                        try:
                            self._send_multicast(pkt, reply_ip)
                            if qc & 0x8000:
                                self.sock.sendto(pkt, addr)
                        except OSError:
                            pass
                else:
                    # Polite NODATA reply for AAAA/HTTPS so dual-stack phones don't stall waiting for IPv6
                    n, qt, qc = host_queries[0]
                    if qt in (28, 65):
                        q_bytes = self._encode_name(n) + struct.pack(">HH", qt, qc & 0x7FFF) if legacy_unicast else b""
                        pkt = self.build_response(reply_ip, ttl=10, txid=txid if legacy_unicast else b"\x00\x00", question=q_bytes, empty=True)
                        try:
                            if legacy_unicast:
                                self.sock.sendto(pkt, addr)
                            elif qc & 0x8000:
                                self.sock.sendto(pkt, addr)
                        except OSError:
                            pass
            for n, qt, qc in queries:
                if (qc & 0x7FFF) not in (1, 255):
                    continue
                if n in (self.SERVICE_TYPE, self.SERVICE_ENUM, self.service_instance) and qt in (12, 16, 33, 255):
                    enum_only = n == self.SERVICE_ENUM
                    q_bytes = (self._encode_name(n) + struct.pack(">HH", qt, qc & 0x7FFF)) if legacy_unicast else b""
                    pkt = self.build_service_response(
                        reply_ip,
                        ttl=10 if legacy_unicast else 120,
                        txid=txid if legacy_unicast else b"\x00\x00",
                        question=q_bytes,
                        cache_flush=not legacy_unicast,
                        enum_only=enum_only,
                    )
                    try:
                        if legacy_unicast:
                            self.sock.sendto(pkt, addr)
                        else:
                            self._send_multicast(pkt, reply_ip)
                            if qc & 0x8000:
                                self.sock.sendto(pkt, addr)
                    except OSError:
                        pass
                    break

    def stop(self) -> None:
        self.running = False
        if self._helper_proc:
            try:
                self._helper_proc.terminate()
                self._helper_proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self._helper_proc.kill()
                except OSError:
                    pass
            self._helper_proc = None
        if self.sock:
            self._announce(ttl=0)
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


def unprivileged_port_start() -> int | None:
    """Return the lowest TCP port normal users may bind without root, when known."""
    system = platform.system().lower()
    if system == "windows":
        return 0
    if system == "darwin":
        return 1024
    try:
        return int(Path("/proc/sys/net/ipv4/ip_unprivileged_port_start").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def port80_setup_plan(server_port: int = 8080, primary_ip: str = "", gui: bool = True) -> tuple[list[str], str]:
    """Build an elevated OS command and fallback manual instructions to serve on port 80."""
    system = platform.system().lower()
    if system == "linux":
        script = (
            "printf 'net.ipv4.ip_unprivileged_port_start=80\\n' > /etc/sysctl.d/99-friendly-folder-share.conf; "
            "sysctl -w net.ipv4.ip_unprivileged_port_start=80; "
            "if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi 'Status: active'; then "
            "ufw allow 80/tcp >/dev/null 2>&1 || true; ufw allow 5353/udp >/dev/null 2>&1 || true; fi; "
            "if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then "
            "firewall-cmd --add-service=http >/dev/null 2>&1 || firewall-cmd --add-port=80/tcp >/dev/null 2>&1 || true; "
            "firewall-cmd --permanent --add-service=http >/dev/null 2>&1 || firewall-cmd --permanent --add-port=80/tcp >/dev/null 2>&1 || true; "
            "firewall-cmd --add-service=mdns >/dev/null 2>&1 || firewall-cmd --add-port=5353/udp >/dev/null 2>&1 || true; "
            "firewall-cmd --permanent --add-service=mdns >/dev/null 2>&1 || firewall-cmd --permanent --add-port=5353/udp >/dev/null 2>&1 || true; fi"
        )
        manual = (
            "Run these commands in a terminal:\n"
            "  sudo sysctl -w net.ipv4.ip_unprivileged_port_start=80\n"
            "  echo 'net.ipv4.ip_unprivileged_port_start=80' | sudo tee /etc/sysctl.d/99-friendly-folder-share.conf"
        )
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        if is_root:
            return ["sh", "-c", script], manual
        if gui and shutil.which("pkexec"):
            return ["pkexec", "sh", "-c", script], manual
        if shutil.which("sudo"):
            return ["sudo", "sh", "-c", script], manual
        return [], manual
    if system == "darwin":
        safe_port = int(server_port) if 1 <= int(server_port) <= 65535 else 8080
        valid_ip = ""
        try:
            addr = ipaddress.IPv4Address((primary_ip or "").strip())
            if not addr.is_loopback and not addr.is_unspecified:
                valid_ip = str(addr)
        except ValueError:
            valid_ip = ""
        rules = f"rdr pass on lo0 inet proto tcp from any to any port 80 -> 127.0.0.1 port {safe_port}\\n"
        if valid_ip:
            rules += f"rdr pass inet proto tcp from any to {valid_ip} port 80 -> {valid_ip} port {safe_port}\\n"
        else:
            rules += f"rdr pass inet proto tcp from any to any port 80 -> 127.0.0.1 port {safe_port}\\n"
        pf_cmd = f"printf '{rules}' | pfctl -a com.apple/friendlyfoldershare -f - && (pfctl -E >/dev/null 2>&1 || true)"
        manual = (
            "Run this command in Terminal to forward port 80 to your local share:\n"
            f"  printf '{rules}' | sudo pfctl -a com.apple/friendlyfoldershare -f - && sudo pfctl -E"
        )
        if gui and shutil.which("osascript"):
            escaped = pf_cmd.replace("\\", "\\\\").replace('"', '\\"')
            return ["osascript", "-e", f'do shell script "{escaped}" with administrator privileges'], manual
        if shutil.which("sudo"):
            return ["sudo", "sh", "-c", pf_cmd], manual
        return [], manual
    return [], "On Windows, port 80 works automatically unless another web server is already using it."


def _tunnel_dns_ready(host: str) -> bool:
    """Query public DoH resolvers directly (never the local router) so we don't poison
    the local DNS cache with an early NXDOMAIN while trycloudflare.com propagates.
    Requires both Google and Cloudflare DoH to resolve when reachable."""
    results: list[bool] = []
    for url in (
        f"https://dns.google/resolve?name={quote(host)}&type=A",
        f"https://1.1.1.1/dns-query?name={quote(host)}&type=A",
    ):
        try:
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/dns-json", "User-Agent": "FriendlyFolderShare"},
            )
            with urllib.request.urlopen(req, timeout=4, context=_ssl_context()) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
                results.append(bool(payload.get("Status") == 0 and payload.get("Answer")))
        except Exception:
            pass
    if results:
        return all(results)
    try:
        # Lightweight raw UDP DNS A-query to 8.8.8.8:53 fallback
        txid = secrets.randbits(16)
        qname = MdnsResponder._encode_name(host)
        pkt = struct.pack(">HHHHHH", txid, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 1, 1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(2.5)
            s.sendto(pkt, ("8.8.8.8", 53))
            ans, _ = s.recvfrom(512)
            if len(ans) >= 12:
                _, flags, _, ancount = struct.unpack(">HHHH", ans[:8])
                if (flags & 0x000F) == 0 and ancount > 0:
                    return True
    except OSError:
        pass
    return False


class ReusableServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True
    request_queue_size = 64


_PREVIEW_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}
_PREVIEW_MEDIA_TYPES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}
_PREVIEW_TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".css", ".yml", ".yaml", ".ini", ".cfg", ".sh"}
_PREVIEW_TEXT_MAX = 256 * 1024


class FolderHandler(http.server.BaseHTTPRequestHandler):
    server_version = "FriendlyFolderShare/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def state(self) -> ShareState:
        return self.server.share_state  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        # Keep the GUI pleasant; do not print every request to the terminal.
        pass

    def _cookie(self) -> str | None:
        raw = self.headers.get("Cookie", "")
        for item in raw.split(";"):
            key, _, value = item.strip().partition("=")
            if key == "ffs_session":
                return value
        return None

    def _write_safe(self, data: bytes) -> None:
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.close_connection = True

    def _send_html(self, body: str, status=200, headers: dict[str, str] | None = None):
        data = body.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "same-origin")
            if headers:
                for key, value in headers.items():
                    self.send_header(key, value)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.close_connection = True
            return
        self._write_safe(data)

    def _send_json(self, value, status=200):
        data = json.dumps(value).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.close_connection = True
            return
        self._write_safe(data)

    def _redirect(self, location: str, extra_headers=None):
        try:
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            if extra_headers:
                for key, value in extra_headers.items():
                    self.send_header(key, value)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.close_connection = True

    def _origin_ok(self) -> bool:
        """Block cross-site form posts: Origin/Referer, when sent, must match Host."""
        origin = self.headers.get("Origin") or self.headers.get("Referer")
        if not origin:
            return True
        try:
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            origin_parsed = urlparse(origin)
            origin_netloc = origin_parsed.netloc.lower()
            if origin_parsed.scheme == "http" and origin_netloc.endswith(":80"):
                origin_netloc = origin_netloc[:-3]
            if host_hdr.endswith(":80"):
                host_hdr = host_hdr[:-3]
            return origin_netloc == host_hdr
        except ValueError:
            return False

    def _content_length(self, limit: int | None = None) -> int:
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            raise ValueError("The request was not understood.")
        if length < 0 or (limit is not None and length > limit):
            raise ValueError("The request is too large.")
        return length

    def _method_not_allowed(self):
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD, POST, PUT")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_DELETE = do_PATCH = do_OPTIONS = _method_not_allowed

    def do_HEAD(self):
        parsed = urlparse(self.path)
        if parsed.path == "/favicon.ico":
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(APP_ICON_SVG.encode("utf-8"))))
            self.end_headers()
            return
        if not self.state.valid_session(self._cookie()):
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if parsed.path == "/download":
            self._download(parse_qs(parsed.query).get("path", [""])[0], head_only=True)
            return
        self.send_response(200 if parsed.path in {"/", "/browse", "/heartbeat", "/upload_status"} else 404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _require_login(self, json_error: bool = False) -> bool:
        token = self._cookie()
        if self.state.valid_session(token):
            self.state.touch(token)
            session = self.state.session(token)
            if session and session.get("nickname") is None and not (self.command == "POST" and urlparse(self.path).path == "/nickname"):
                if json_error:
                    self._send_json({"error": "Please choose a nickname before continuing."}, 403)
                else:
                    self._send_html(nickname_page(), 403)
                return False
            return True
        parsed = urlparse(self.path)
        if self.command == "POST" and parsed.path == "/login":
            return False
        if json_error:
            self._send_json({"error": "Your sign-in expired. Reload the page and sign in again."}, 401)
        else:
            self._send_html(login_page(), 401)
        return False

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/favicon.ico":
            data = APP_ICON_SVG.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self._write_safe(data)
            return
        if parsed.path == "/":
            token = self._cookie()
            if self.state.valid_session(token):
                session = self.state.session(token) or {}
                if session.get("nickname") is None:
                    self._send_html(nickname_page())
                else:
                    self.state.touch(token)
                    self._send_html(file_page(self.state.folder, "", nickname=session.get("nickname", ""), local_url=self._local_url()))
            else:
                self._send_html(login_page(), 401)
            return
        if parsed.path == "/logout":
            token = self._cookie()
            self.state.forget(token)
            self._redirect("/", {"Set-Cookie": "ffs_session=; Max-Age=0; HttpOnly; SameSite=Strict"})
            return
        json_route = parsed.path in {"/heartbeat", "/upload_status"}
        if not self._require_login(json_error=json_route):
            return
        if parsed.path == "/heartbeat":
            self._send_json({"ok": True})
        elif parsed.path == "/upload_status":
            self._upload_status(parse_qs(parsed.query))
        elif parsed.path == "/download":
            self._download(parse_qs(parsed.query).get("path", [""])[0])
        elif parsed.path == "/preview":
            self._preview(parse_qs(parsed.query).get("path", [""])[0])
        elif parsed.path == "/browse":
            qs = parse_qs(parsed.query)
            rel = qs.get("path", [""])[0]
            query = qs.get("q", [""])[0]
            sort_by = qs.get("sort", ["name"])[0]
            order = qs.get("order", ["asc"])[0]
            session = self.state.session(self._cookie()) or {}
            self._send_html(file_page(self.state.folder, rel, nickname=session.get("nickname", ""), search_query=query, local_url=self._local_url(), sort_by=sort_by, sort_order=order))
        else:
            self.send_error(404, "Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/login":
            if not self._origin_ok():
                self._send_html(login_page("Please reload the page and try again."), 403)
                return
            address = client_ip_for(self.client_address[0], self.headers)
            if not self.state.login_allowed(address):
                self._send_html(login_page("Too many incorrect attempts. Please wait 15 minutes and try again."), 429, {"Retry-After": str(LOGIN_WINDOW_SECONDS)})
                return
            try:
                length = self._content_length(20_000)
            except ValueError:
                self.send_error(413)
                return
            raw = self.rfile.read(length).decode("utf-8", "replace")
            password = parse_qs(raw).get("password", [""])[0]
            if self.state.authenticate(password):
                self.state.clear_login_failures(address)
                token = self.state.new_session(address, self.headers.get("User-Agent", ""))
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
                self._redirect("/", {"Set-Cookie": f"ffs_session={token}; HttpOnly; SameSite=Strict{secure}; Max-Age={SESSION_SECONDS}"})
            else:
                time.sleep(self.state.record_login_failure(address))
                self._send_html(login_page("Incorrect password. Please try again."), 401)
            return
        if not self._origin_ok():
            self._send_json({"error": "This request was blocked for your safety. Reload the page and try again."}, 403)
            return
        if parsed.path == "/nickname":
            token = self._cookie()
            if not self.state.valid_session(token):
                self._send_html(login_page("Your sign-in session expired. Please sign in again."), 401)
                return
            form = self._read_form()
            ok, error = self.state.set_nickname(token, form.get("nickname", [""])[0])
            if ok:
                self._redirect("/")
            else:
                self._send_html(nickname_page(error), 400)
            return
        if not self._require_login(json_error=(parsed.path == "/cancel_upload")):
            return
        if parsed.path == "/cancel_upload":
            upload_id = parse_qs(parsed.query).get("upload_id", [""])[0]
            self._cancel_upload(upload_id)
            return
        form: dict[str, list[str]] = {}
        try:
            form = self._read_form()
            rel = form.get("path", [""])[0]
            if parsed.path == "/mkdir":
                parent = safe_child(self.state.folder, rel)
                name = validate_name(form.get("name", [""])[0])
                if not parent.is_dir():
                    raise ValueError("That folder no longer exists.")
                new_dir = parent / name
                if new_dir.exists() or new_dir.is_symlink():
                    raise ValueError(f"'{name}' already exists here.")
                new_dir.mkdir()
                back = rel
            elif parsed.path == "/delete":
                target = safe_child(self.state.folder, rel)
                if target == self.state.folder:
                    raise ValueError("The shared folder itself cannot be deleted")
                if target.is_dir():
                    _safe_rmtree(target)
                else:
                    try:
                        target.unlink()
                    except PermissionError:
                        _safe_chmod(target, 0o600)
                        target.unlink()
                back = str(Path(rel).parent).replace(os.sep, "/")
            elif parsed.path == "/rename":
                target = safe_child(self.state.folder, rel)
                name = validate_name(form.get("name", [""])[0])
                if target == self.state.folder:
                    raise ValueError("The shared folder itself cannot be renamed.")
                destination = target.parent / name
                if (destination.exists() or destination.is_symlink()) and not (destination.exists() and destination.samefile(target)):
                    raise ValueError(f"'{name}' already exists here. Choose a different name.")
                target.rename(destination)
                back = str(Path(rel).parent).replace(os.sep, "/")
            else:
                self.send_error(404)
                return
            self._redirect("/browse?path=" + quote("" if back == "." else back))
        except (OSError, ValueError) as exc:
            session = self.state.session(self._cookie()) or {}
            back = str(Path(form.get("path", [""])[0]).parent).replace(os.sep, "/") if parsed.path in {"/delete", "/rename"} else form.get("path", [""])[0]
            self._send_html(file_page(self.state.folder, "" if back == "." else back, html.escape(friendly_error(exc)), nickname=session.get("nickname", ""), local_url=self._local_url()), 400)

    def _local_url(self) -> str:
        host = self.server.server_address[0]  # type: ignore[attr-defined]
        if host in ("127.0.0.1", "::1"):
            return ""  # same-Wi-Fi access is switched off
        port = getattr(self.server, "public_port", None) or self.server.server_address[1]  # type: ignore[attr-defined]
        suffix = "" if port == 80 else f":{port}"
        return f"http://{local_ip()}{suffix}/"

    def do_PUT(self):
        if not self._origin_ok():
            self._send_json({"error": "This request was blocked for your safety. Reload the page and try again."}, 403)
            return
        if not self._require_login(json_error=True):
            return
        if urlparse(self.path).path != "/upload_chunk":
            self.send_error(404)
            return
        try:
            self._upload_chunk(parse_qs(urlparse(self.path).query))
        except (OSError, ValueError) as exc:
            self._send_json({"error": friendly_error(exc)}, 400)
        except Exception:
            traceback.print_exc()
            self._send_json({"error": "The server could not process this upload chunk."}, 500)

    def _upload_status(self, query):
        upload_id = query.get("upload_id", [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", upload_id):
            self._send_json({"error": "Invalid upload ID"}, 400)
            return
        try:
            total = int(query.get("total", ["0"])[0])
        except ValueError:
            total = 0
        temp_dir = self.state.folder / ".folder_share_uploads"
        temp = temp_dir / (upload_id + ".part")
        meta = temp_dir / (upload_id + ".json")
        offset = 0
        saved_name = ""
        if temp.is_file():
            try:
                size = temp.stat().st_size
                if 0 < size <= total:
                    offset = size
                else:
                    temp.unlink(missing_ok=True)
                    meta.unlink(missing_ok=True)
            except OSError:
                offset = 0
        if offset and meta.is_file():
            try:
                saved_name = str(json.loads(meta.read_text(encoding="utf-8")).get("name", ""))
            except (OSError, ValueError):
                pass
        with self.state.lock:
            saved_name = saved_name or self.state.upload_names.get(upload_id, "")
            if saved_name:
                self.state.upload_names[upload_id] = saved_name
        self._send_json({"offset": offset, "name": saved_name})

    def _upload_chunk(self, query):
        upload_id = query.get("upload_id", [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", upload_id):
            raise ValueError("Invalid upload ID")
        with self.state.lock:
            lock = self.state.upload_locks.setdefault(upload_id, threading.Lock())
        with lock:
            return self._upload_chunk_locked(query)

    def _upload_chunk_locked(self, query):
        upload_id = query.get("upload_id", [""])[0]
        relative = query.get("path", [""])[0]
        filename = clean_upload_name(query.get("name", [""])[0])
        try:
            offset = int(query.get("offset", ["0"])[0])
            total = int(query.get("total", ["0"])[0])
        except ValueError:
            raise ValueError("Invalid upload progress")
        if total < 0:
            raise ValueError("That file's size is unknown.")
        if total > MAX_UPLOAD_BYTES:
            raise ValueError(f"That file is larger than the {format_size(MAX_UPLOAD_BYTES)} limit.")
        if offset < 0 or offset > total:
            raise ValueError("Invalid upload offset")
        length = self._content_length()
        if total == 0:
            if offset != 0 or length != 0:
                raise ValueError("Invalid upload chunk")
            target_dir = safe_child(self.state.folder, relative)
            if not target_dir.is_dir():
                raise ValueError("That folder no longer exists, so the upload was stopped.")
            destination = unique_path(target_dir, filename)
            destination.write_bytes(b"")
            with self.state.lock:
                self.state.upload_names.pop(upload_id, None)
                self.state.upload_locks.pop(upload_id, None)
            self._send_json({"offset": 0, "complete": True, "name": destination.name})
            return
        if length <= 0 or offset + length > total:
            raise ValueError("Invalid upload chunk")
        target_dir = safe_child(self.state.folder, relative)
        if not target_dir.is_dir():
            raise ValueError("That folder no longer exists, so the upload was stopped.")
        temp_dir = self.state.folder / ".folder_share_uploads"
        temp_dir.mkdir(exist_ok=True)
        temp = temp_dir / (upload_id + ".part")
        meta = temp_dir / (upload_id + ".json")
        current = temp.stat().st_size if temp.exists() else 0
        if current != offset:
            self._send_json({"error": "Upload position updated on the server", "offset": current, "resync": True}, 409)
            return
        if offset == 0:
            # Decide the final name and check disk space BEFORE any data is sent.
            if shutil.disk_usage(self.state.folder).free < total + MIN_FREE_BYTES:
                self._send_json({"error": "There is not enough free space on the owner's computer for this file."}, 507)
                return
            final_name = unique_path(target_dir, filename).name
            with self.state.lock:
                self.state.upload_names[upload_id] = final_name
            try:
                meta.write_text(json.dumps({"name": final_name, "total": total}), encoding="utf-8")
            except OSError:
                pass
        else:
            saved_meta = ""
            if meta.is_file():
                try:
                    saved_meta = str(json.loads(meta.read_text(encoding="utf-8")).get("name", ""))
                except (OSError, ValueError):
                    pass
            with self.state.lock:
                final_name = self.state.upload_names.get(upload_id) or saved_meta or unique_path(target_dir, filename).name
        try:
            with temp.open("ab") as output:
                remaining = length
                while remaining:
                    data = self.rfile.read(min(1024 * 1024, remaining))
                    if not data:
                        raise ValueError("Upload connection ended early")
                    output.write(data)
                    remaining -= len(data)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                temp.unlink(missing_ok=True)
                meta.unlink(missing_ok=True)
                self._send_json({"error": "The owner's disk is full, so the upload was cancelled."}, 507)
                return
            raise
        new_offset = offset + length
        if new_offset == total:
            destination = unique_path(target_dir, final_name)
            _safe_replace(temp, destination)
            meta.unlink(missing_ok=True)
            with self.state.lock:
                self.state.upload_names.pop(upload_id, None)
                self.state.upload_locks.pop(upload_id, None)
            self._send_json({"offset": new_offset, "complete": True, "name": destination.name})
        else:
            self._send_json({"offset": new_offset, "complete": False, "name": final_name})

    def _cancel_upload(self, upload_id: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", upload_id):
            self._send_json({"error": "Invalid upload ID"}, 400)
            return
        temp_dir = self.state.folder / ".folder_share_uploads"
        (temp_dir / (upload_id + ".part")).unlink(missing_ok=True)
        (temp_dir / (upload_id + ".json")).unlink(missing_ok=True)
        with self.state.lock:
            self.state.upload_names.pop(upload_id, None)
            self.state.upload_locks.pop(upload_id, None)
        self._send_json({"cancelled": True})

    def _read_form(self) -> dict[str, list[str]]:
        """Read normal HTML form fields from the POST body, not the URL."""
        length = self._content_length(100_000)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        return parse_qs(raw)

    def _preview(self, relative: str):
        try:
            target = safe_child(self.state.folder, relative)
            if not target.is_file():
                raise FileNotFoundError
            ext = target.suffix.lower()
            size = target.stat().st_size
        except (OSError, PermissionError):
            self.send_error(404, "File not found")
            return
        ctype = _PREVIEW_IMAGE_TYPES.get(ext) or _PREVIEW_MEDIA_TYPES.get(ext)
        if ctype:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
            self.end_headers()
            try:
                with target.open("rb") as f:
                    while True:
                        chunk = f.read(256 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                self.close_connection = True
            return
        if ext in _PREVIEW_TEXT_EXTS and size <= _PREVIEW_TEXT_MAX:
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
            self.end_headers()
            self._write_safe(data)
            return
        self.send_error(415, "Preview unavailable for this file type")

    def _download(self, relative: str, head_only: bool = False):
        try:
            target = safe_child(self.state.folder, relative)
            if not target.is_file():
                raise FileNotFoundError
            size = target.stat().st_size
        except (OSError, PermissionError):
            self.send_error(404, "File not found")
            return
        start, end = 0, size - 1
        range_header = self.headers.get("Range", "")
        if range_header.startswith("bytes="):
            match = re.fullmatch(r"(\d*)-(\d*)", range_header[6:].strip())
            if not match:
                self.send_error(416, "Invalid byte range")
                return
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else size - 1
            elif match.group(2):
                start = max(0, size - int(match.group(2)))
            if start >= size or end < start:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            end = min(end, size - 1)
        partial = start != 0 or end != size - 1
        ascii_name = "".join(char if 32 <= ord(char) < 127 and char not in '"\\;%' else "_" for char in target.name) or "download"
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(target.name, safe='')}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if head_only:
            return
        try:
            with target.open("rb") as file:
                file.seek(start)
                remaining = end - start + 1
                while remaining:
                    block = file.read(min(1024 * 1024, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True  # the visitor closed the page or lost signal
        except OSError:
            self.close_connection = True  # file vanished or unreadable mid-download


_BRAND_SVG = '<svg width="28" height="28" viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" rx="14" fill="#1769d1"/><path d="M12 20a4 4 0 0 1 4-4h11l5 5h16a4 4 0 0 1 4 4v21a4 4 0 0 1-4 4H16a4 4 0 0 1-4-4V20z" fill="#fff"/><path d="M32 28l-7 7h4.5v8h5v-8H39l-7-7z" fill="#1769d1"/></svg>'


def login_page(message="") -> str:
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>
<title>Sign in · Folder Share</title><link rel=icon href=/favicon.ico><style>{CSS}</style>
<main class=card><div class=brand-row>{_BRAND_SVG}<div><h1>Folder Share</h1><p class=muted>Version {APP_VERSION}</p></div></div>
<p class=lead>Enter the password provided by the folder owner.</p>
{('<div class=error>' + message + '</div>') if message else ''}
<form method=post action=/login><label>Password<div class=pw-wrap><input id=login-pw type=password name=password autofocus required autocomplete=current-password><button type=button class='btn-ghost pw-toggle' id=toggle-pw aria-label='Show password'>Show</button></div></label><button class=btn-primary type=submit>Sign in</button></form></main>
<script>const b=document.getElementById('toggle-pw'),i=document.getElementById('login-pw');if(b&&i)b.addEventListener('click',()=>{{const s=i.type==='password';i.type=s?'text':'password';b.textContent=s?'Hide':'Show';}});</script>"""


def nickname_page(message="") -> str:
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>
<title>Choose a nickname · Folder Share</title><link rel=icon href=/favicon.ico><style>{CSS}</style>
<main class=card><div class=brand-row>{_BRAND_SVG}<div><h1>Almost ready</h1><p class=muted>Step 2 of 2</p></div></div>
<p class=lead>Choose a nickname so the owner can tell connected devices apart.</p>
{('<div class=error>' + html.escape(message) + '</div>') if message else ''}
<form method=post action=/nickname><label>Nickname<input name=nickname maxlength=32 minlength=2 autocomplete=nickname autofocus required placeholder='e.g. Wanjohi’s phone'></label><button class=btn-primary type=submit>Continue</button></form>
<p class=muted>Your nickname is only shown to the owner of this Folder Share session.</p></main>"""


def search_files(root: Path, query: str, limit: int = 200) -> list[tuple[Path, str]]:
    query = " ".join(query.strip().split()).casefold()
    if not query:
        return []
    found = []
    try:
        for item in root.rglob("*"):
            if len(found) >= limit:
                break
            if ".folder_share_uploads" in item.parts or ".folder_share_trash" in item.parts or not item.is_file() and not item.is_dir():
                continue
            if _entry_info(root, item) is None:
                continue
            try:
                relative = str(item.relative_to(root)).replace(os.sep, "/")
            except ValueError:
                continue
            if query in item.name.casefold() or query in relative.casefold():
                found.append((item, relative))
    except OSError:
        pass
    return sorted(found, key=lambda pair: (not pair[0].is_dir(), pair[1].casefold()))


def _file_icon(name: str, is_dir: bool) -> str:
    if is_dir:
        return "📁"
    ext = Path(name).suffix.lower()
    if ext in _PREVIEW_IMAGE_TYPES or ext == ".svg":
        return "🖼️"
    if ext in {".mp4", ".mov", ".mkv", ".avi", ".webm"}:
        return "🎬"
    if ext in {".mp3", ".wav", ".ogg", ".flac", ".m4a"}:
        return "🎵"
    if ext in {".zip", ".tar", ".gz", ".7z", ".rar", ".bz2", ".xz"}:
        return "📦"
    if ext in {".pdf", ".doc", ".docx", ".odt", ".rtf"}:
        return "📑"
    if ext in {".py", ".js", ".ts", ".json", ".html", ".css", ".sh", ".md", ".yml", ".yaml"}:
        return "💻"
    return "📄"


def _preview_kind(name: str, size: int) -> str:
    ext = Path(name).suffix.lower()
    if ext in _PREVIEW_IMAGE_TYPES:
        return "image"
    if ext in {".mp3", ".wav", ".ogg", ".m4a"}:
        return "audio"
    if ext in {".mp4", ".webm"}:
        return "video"
    if ext in _PREVIEW_TEXT_EXTS and size <= _PREVIEW_TEXT_MAX:
        return "text"
    return ""


def _breadcrumbs_html(relative: str) -> str:
    parts = [part for part in relative.split("/") if part] if relative else []
    items = ["<a class=crumb href='/browse?path='>🏠 Shared folder</a>"]
    acc = ""
    for index, part in enumerate(parts):
        acc = f"{acc}/{part}" if acc else part
        if index == len(parts) - 1:
            items.append(f"<span class='crumb current'>{html.escape(part)}</span>")
        else:
            items.append(f"<a class=crumb href='/browse?path={quote(acc)}'>{html.escape(part)}</a>")
    return "<span class=crumb-sep>/</span>".join(items)


def file_page(root: Path, relative: str, message="", nickname="", search_query="", local_url="", sort_by="name", sort_order="asc") -> str:
    try:
        current = safe_child(root, relative)
        if not current.is_dir():
            current = current.parent
            rel_candidate = str(current.relative_to(root)).replace(os.sep, "/")
            relative = "" if rel_candidate == "." else rel_candidate
    except (PermissionError, OSError):
        current, relative = root, ""
    sort_by = sort_by if sort_by in {"name", "size", "mtime"} else "name"
    reverse = sort_order == "desc"
    try:
        raw_entries = search_files(root, search_query) if search_query else [(item, "") for item in current.iterdir() if item.name not in RESERVED_NAMES]
    except OSError:
        raw_entries = []
        message = message or "This folder could not be read."
    enriched: list[tuple[Path, str, bool, int, float]] = []
    for entry in raw_entries:
        item, found_rel = entry
        stat_info = _entry_stat(root, item)
        if stat_info is None:
            continue
        is_dir, size, mtime = stat_info
        rel = found_rel if search_query else str(item.relative_to(root)).replace(os.sep, "/")
        enriched.append((item, rel, is_dir, size, mtime))
    if sort_by == "size":
        enriched.sort(key=lambda e: (not e[2], e[3] if not e[2] else 0, e[0].name.casefold()), reverse=reverse)
        enriched.sort(key=lambda e: not e[2])  # folders stay grouped above files
    elif sort_by == "mtime":
        enriched.sort(key=lambda e: (e[4], e[0].name.casefold()), reverse=reverse)
        enriched.sort(key=lambda e: not e[2])
    else:
        enriched.sort(key=lambda e: e[0].name.casefold(), reverse=reverse)
        enriched.sort(key=lambda e: not e[2])

    folder_count = sum(1 for e in enriched if e[2])
    file_count = len(enriched) - folder_count
    total_bytes = sum(e[3] for e in enriched if not e[2])

    rows = []
    for item, rel, is_dir, size, mtime in enriched:
        name = html.escape(item.name)
        safe_rel = html.escape(rel)
        icon = _file_icon(item.name, is_dir)
        mod_text = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))
        size_text = "Folder" if is_dir else format_size(size)
        question = "Delete this folder and everything in it?" if is_dir else "Delete this file?"
        q_rel = quote(rel)
        preview = "" if is_dir else _preview_kind(item.name, size)
        sub_meta = f"<div class=mobile-meta>{size_text} · {mod_text}</div>"
        if search_query and "/" in rel:
            parent_hint = html.escape(str(Path(rel).parent).replace(os.sep, "/"))
            sub_meta = f"<div class=mobile-meta>{parent_hint} · {size_text} · {mod_text}</div>"
        if is_dir:
            name_cell = f"<div class=name-wrap><span class=ficon>{icon}</span><div><a class=item-link href='/browse?path={q_rel}'>{name}</a>{sub_meta}</div></div>"
            primary_item = f"<a class=menu-item href='/browse?path={q_rel}'>📂 Open folder</a>"
        else:
            name_cell = f"<div class=name-wrap><span class=ficon>{icon}</span><div><a class=item-link href='/download?path={q_rel}' download>{name}</a>{sub_meta}</div></div>"
            preview_item = f"<button type=button class=menu-item data-action=preview data-url='/preview?path={q_rel}' data-kind='{preview}' data-name='{name}' data-download='/download?path={q_rel}'>👁 Preview</button>" if preview else ""
            primary_item = f"{preview_item}<a class=menu-item href='/download?path={q_rel}' download>⬇ Download</a>"
        copy_item = "" if is_dir else f"<button type=button class=menu-item data-action=copy-link data-url='/download?path={q_rel}'>🔗 Copy link</button>"
        menu_html = (
            "<div class=row-menu>"
            "<button type=button class=burger-btn aria-label='File actions' aria-expanded=false data-action=toggle-menu>☰</button>"
            "<div class=dropdown hidden>"
            f"{primary_item}{copy_item}"
            f"<button type=button class=menu-item data-action=open-rename data-path='{safe_rel}' data-name='{name}'>✏️ Rename</button>"
            f"<form class=menu-form method=post action=/delete data-confirm='{question}'><input type=hidden name=path value='{safe_rel}'><button type=submit class='menu-item menu-danger'>🗑️ Delete</button></form>"
            "</div></div>"
        )
        rows.append(f"<tr><td>{name_cell}</td><td class=col-size>{size_text}</td><td class=col-date>{mod_text}</td><td class=col-actions>{menu_html}</td></tr>")

    local_note = (
        f"<div id=connection-note class=connection-note data-local-url='{html.escape(local_url)}'>"
        "<div><strong>Checking connection…</strong><div id=connection-detail class=muted>Choosing the fastest safe route for this device.</div></div>"
        f"<a id=local-link class=btn-soft href='{html.escape(local_url)}'>Use direct same-Wi‑Fi</a></div>"
        if local_url else ""
    )
    page_script = UPLOAD_JS.replace("__LOCAL_BASE__", json.dumps(local_url)).replace("__CURRENT_PATH__", json.dumps(relative))
    safe_rel_curr = html.escape(relative)
    search_box = (
        f"<form class=search-form method=get action=/browse>"
        f"<input type=hidden name=path value='{safe_rel_curr}'>"
        f"<input type=hidden name=sort value='{sort_by}'><input type=hidden name=order value='{html.escape(sort_order)}'>"
        f"<input name=q value='{html.escape(search_query)}' placeholder='Search files and folders…' aria-label='Search files and folders'>"
        f"<button type=submit class=btn-soft>Search</button>"
        f"{('<a class=btn-ghost href=/browse?path=' + quote(relative) + '>Clear</a>') if search_query else ''}"
        f"</form>"
    )
    sort_options = "".join(
        f"<option value='{val}'{' selected' if sort_by == val else ''}>{label}</option>"
        for val, label in (("name", "Sort: Name"), ("size", "Sort: Size"), ("mtime", "Sort: Modified"))
    )
    order_options = "".join(
        f"<option value='{val}'{' selected' if sort_order == val else ''}>{label}</option>"
        for val, label in (("asc", "Ascending"), ("desc", "Descending"))
    )
    sort_form = (
        f"<form class=sort-form method=get action=/browse>"
        f"<input type=hidden name=path value='{safe_rel_curr}'>"
        f"{('<input type=hidden name=q value=' + chr(39) + html.escape(search_query) + chr(39) + '>') if search_query else ''}"
        f"<select name=sort aria-label='Sort by' data-autosubmit>{sort_options}</select>"
        f"<select name=order aria-label='Sort order' data-autosubmit>{order_options}</select>"
        f"</form>"
    )
    identity = f"<span class=user-pill>👤 {html.escape(nickname)}</span>" if nickname else ""
    stats = f"{folder_count} folder{'s' if folder_count != 1 else ''}, {file_count} file{'s' if file_count != 1 else ''}" + (f" · {format_size(total_bytes)}" if file_count else "")
    breadcrumbs = _breadcrumbs_html(relative)
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>
<title>Folder Share · {html.escape(relative or 'Shared folder')}</title><link rel=icon href=/favicon.ico><style>{CSS}</style><main>
<header class=topbar><div class=brand-row>{_BRAND_SVG}<div><h1>Folder Share</h1><div class=header-meta><span class=version-pill>v{APP_VERSION}</span>{identity}</div></div></div><div class=top-actions><a class=btn-ghost href='/browse?path={quote(relative)}'>↻ Refresh</a><a class=btn-ghost href=/logout>Sign out</a></div></header>
{('<div class=notice>' + message + '</div>') if message else ''}{local_note}
<nav class=breadcrumbs aria-label='Folder path'>{breadcrumbs}</nav>
<div class=folder-bar><h2>📂 {html.escape(Path(relative).name or 'Shared folder')}</h2><span class=muted>{stats}</span></div>
<section class=toolbar>{search_box}{sort_form}<form class=mkdir-form method=post action=/mkdir><input type=hidden name=path value='{safe_rel_curr}'><input name=name placeholder='New folder name' required><button type=submit class=btn-primary>+ New folder</button></form></section>
<section id=upload-zone class=upload-zone>
<div class=upload-head><div><strong>Upload files</strong><div class=muted>Drag &amp; drop or choose files — uploads start right away, adapt to your speed, and auto-resume if the connection drops.</div></div><div class=upload-pick><label class=btn-primary for=upload-file>+ Choose files</label><input id=upload-file type=file multiple data-path='{safe_rel_curr}' hidden><button id=start-upload type=button class=btn-soft hidden>Start queued</button></div></div>
<div id=upload-status class=muted>Drop files here or click Choose files (supports huge files up to 16 GB).</div>
<progress id=upload-progress max=100 value=0 hidden></progress>
<div id=upload-buttons class=upload-buttons hidden><button id=pause-upload type=button class=btn-soft>Pause</button><button id=resume-upload type=button class=btn-soft disabled>Resume</button><button id=cancel-upload type=button class=danger>Cancel</button></div>
</section>
<details id=transfer-manager class=transfer-manager><summary id=transfer-summary>Transfers: idle</summary><div id=transfer-list class=muted>Nothing is transferring.</div></details>
<div class=table-wrap><table><thead><tr><th>Name</th><th class=col-size>Size</th><th class=col-date>Modified</th><th class=col-actions>Actions</th></tr></thead><tbody id=file-tbody>{''.join(rows) or '<tr><td colspan=4 class=empty-row>This folder is empty.</td></tr>'}</tbody></table></div>
<footer>Folder Share v{APP_VERSION} · Changes appear immediately on the owner’s computer.</footer></main>
<div id=rename-modal class=modal hidden role=dialog aria-modal=true aria-labelledby=rename-title><div class=modal-card><h3 id=rename-title>Rename item</h3><form method=post action=/rename id=rename-modal-form><input type=hidden name=path id=rename-path><label>New name<input name=name id=rename-input required></label><div class=modal-actions><button type=button class=btn-ghost id=rename-cancel>Cancel</button><button type=submit class=btn-primary>Save name</button></div></form></div></div>
<div id=preview-modal class=modal hidden role=dialog aria-modal=true aria-labelledby=preview-title><div class='modal-card preview-card'><div class=preview-head><h3 id=preview-title>Preview</h3><div class=preview-actions><a id=preview-download class=btn-soft download>Download</a><button type=button class=btn-ghost id=preview-close>Close</button></div></div><div id=preview-body class=preview-body></div></div></div>
{page_script}"""


UPLOAD_JS = """<script>
let upload = null;
let uploadQueue = [];
let transferJobs = [];
const MIN_CHUNK = 256 * 1024;
const INIT_CHUNK = 512 * 1024;
const MAX_CHUNK = 16 * 1024 * 1024;
const LOCAL_BASE = __LOCAL_BASE__;
const CURRENT_PATH = __CURRENT_PATH__;
const transferBase = '';
let offlinePaused = false;
let queueStarting = false;

function updateConnectionNotice() {
  const note = document.getElementById('connection-note'); if (!note || !LOCAL_BASE) return;
  const detail = document.getElementById('connection-detail'), link = document.getElementById('local-link');
  try {
    const local = new URL(LOCAL_BASE), onLocal = location.hostname === local.hostname && location.port === local.port;
    if (onLocal) {
      note.className = 'connection-note local';
      note.querySelector('strong').textContent = '✓ Connected directly over local Wi‑Fi';
      detail.textContent = 'Transfers run directly on this network at maximum speed.';
      link.hidden = true;
    } else {
      note.className = 'connection-note internet';
      note.querySelector('strong').textContent = '✓ Connected through the secure internet link';
      detail.textContent = 'On the same Wi‑Fi? Switch to the direct link for much faster large-file transfers.';
      link.hidden = false;
    }
  } catch (_) { note.querySelector('strong').textContent = 'Connection ready'; }
}
updateConnectionNotice();

function fileFingerprint(path, file) {
  const raw = `${path}|${file.name}|${file.size}|${file.lastModified || 0}`;
  let h1 = 0x811c9dc5, h2 = 0x9e3779b9;
  for (let i = 0; i < raw.length; i++) {
    const ch = raw.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ (ch + i), 0x85ebca6b) >>> 0;
  }
  return 'ffs_' + h1.toString(36) + '_' + h2.toString(36) + '_' + file.size.toString(36);
}

function queueFiles(files, path) {
  if (!files || !files.length) return;
  const newJobs = Array.from(files).map(file => ({
    file, name: file.name, size: file.size, path,
    id: fileFingerprint(path, file), offset: 0, chunkSize: INIT_CHUNK,
    paused: false, cancelled: false, xhr: null, samples: [], lastUiUpdate: 0,
    progress: 0, speed: 0, remaining: 0, state: 'queued', error: ''
  }));
  const activeRunning = Boolean(queueStarting || (upload && (upload.state === 'uploading' || upload.state === 'paused')));
  if (activeRunning) {
    uploadQueue.push(...newJobs);
  } else {
    uploadQueue = newJobs;
    upload = null;
  }
  transferJobs = uploadQueue;
  if (fileInput) fileInput.value = '';
  document.getElementById('transfer-manager').open = true;
  renderTransfers();
  if (!queueStarting && (!upload || upload.state !== 'uploading')) {
    beginNextUpload();
  } else {
    document.getElementById('upload-status').textContent = `Added ${newJobs.length} file(s) to the active upload queue.`;
  }
}

const fileInput = document.getElementById('upload-file');
if (fileInput) {
  fileInput.addEventListener('change', () => queueFiles(fileInput.files, fileInput.dataset.path || CURRENT_PATH));
}
const dropZone = document.getElementById('upload-zone');
if (dropZone) {
  ['dragenter', 'dragover'].forEach(evt => dropZone.addEventListener(evt, e => { e.preventDefault(); dropZone.classList.add('dragover'); }));
  ['dragleave', 'drop'].forEach(evt => dropZone.addEventListener(evt, e => { e.preventDefault(); dropZone.classList.remove('dragover'); }));
  dropZone.addEventListener('drop', e => {
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
      queueFiles(e.dataTransfer.files, CURRENT_PATH);
    }
  });
}

document.getElementById('start-upload')?.addEventListener('click', startUpload);
document.getElementById('pause-upload')?.addEventListener('click', pauseUpload);
document.getElementById('resume-upload')?.addEventListener('click', resumeUpload);
document.getElementById('cancel-upload')?.addEventListener('click', cancelUpload);

function startUpload() {
  if (!uploadQueue.some(item => item.state === 'queued' || item.state === 'paused')) {
    fileInput?.click();
    return;
  }
  if (!queueStarting && (!upload || upload.state !== 'uploading')) beginNextUpload();
}

async function syncUploadOffset(u) {
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), 4000) : null;
  try {
    const stQs = new URLSearchParams({upload_id: u.id, path: u.path, name: u.file.name, total: String(u.file.size)});
    const opts = {credentials: 'same-origin', cache: 'no-store'};
    if (ctrl) opts.signal = ctrl.signal;
    const resp = await fetch(transferBase + '/upload_status?' + stQs.toString(), opts);
    if (resp.ok) {
      const st = await resp.json();
      if (typeof st.offset === 'number' && st.offset >= 0 && st.offset <= u.file.size) {
        u.offset = st.offset;
        if (st.name) u.savedAs = st.name;
        return true;
      }
    }
  } catch (_) {}
  finally { if (timer) clearTimeout(timer); }
  return false;
}

async function beginNextUpload() {
  if (queueStarting) return;
  upload = uploadQueue.find(item => item.state === 'queued' || item.state === 'paused');
  if (!upload) {
    const completed = uploadQueue.filter(j => j.state === 'completed').length;
    const failed = uploadQueue.filter(j => j.state === 'error').length;
    document.getElementById('upload-status').textContent = failed
      ? `Finished: ${completed} uploaded, ${failed} failed (see Transfers below).`
      : 'All uploads completed!';
    document.getElementById('upload-buttons').hidden = true;
    document.getElementById('upload-progress').hidden = true;
    document.getElementById('start-upload').hidden = true;
    renderTransfers();
    if (completed > 0) refreshListing();
    return;
  }
  queueStarting = true;
  upload.state = 'uploading';
  upload.paused = false;
  upload.cancelled = false;
  upload.error = '';
  upload.samples = [];
  document.getElementById('start-upload').hidden = true;
  document.getElementById('upload-progress').hidden = false;
  document.getElementById('upload-buttons').hidden = false;
  document.getElementById('pause-upload').disabled = false;
  document.getElementById('resume-upload').disabled = true;
  document.getElementById('transfer-manager').open = true;
  document.getElementById('upload-status').textContent = `Checking ${upload.file.name}…`;
  renderTransfers();

  await syncUploadOffset(upload);
  queueStarting = false;
  if (!upload || upload.paused || upload.cancelled) return;

  if (upload.offset > 0) {
    upload.samples = [{t: Date.now(), b: upload.offset}];
    updateUploadStatus(upload, upload.offset);
    document.getElementById('upload-status').textContent = `Resuming ${upload.file.name} from ${Math.round(upload.offset / upload.file.size * 100)}%…`;
  } else {
    upload.samples = [{t: Date.now(), b: 0}];
    document.getElementById('upload-progress').value = 0;
    document.getElementById('upload-status').textContent = `Starting ${upload.file.name} (${formatBytes(upload.file.size)})…`;
  }
  renderTransfers();
  uploadNext();
}

async function uploadNext() {
  if (!upload || upload.paused || upload.cancelled) return;
  const u = upload;
  const end = u.file.size === 0 ? 0 : Math.min(u.offset + (u.chunkSize || INIT_CHUNK), u.file.size);
  const chunk = u.file.slice(u.offset, end);
  const chunkStarted = Date.now();
  const qs = new URLSearchParams({path: u.path, name: u.file.name, upload_id: u.id, offset: String(u.offset), total: String(u.file.size)});
  try {
    const result = await sendChunk(u, qs, chunk);
    if (result.resync) {
      u.offset = result.offset;
      u.samples = [{t: Date.now(), b: u.offset}];
      if (!u.paused) uploadNext();
      else document.getElementById('upload-status').textContent = `Paused at ${u.file.size ? Math.round(u.offset / u.file.size * 100) : 0}%`;
      return;
    }
    const elapsedSec = Math.max((Date.now() - chunkStarted) / 1000, 0.05);
    const chunkRate = chunk.size / elapsedSec;
    if (chunk.size > 0) {
      const target = Math.round((chunkRate * 3.5) / MIN_CHUNK) * MIN_CHUNK;
      u.chunkSize = Math.max(MIN_CHUNK, Math.min(MAX_CHUNK, target || INIT_CHUNK));
    }
    u.offset = result.offset;
    u.retries = 0;
    if (result.name) u.savedAs = result.name;
    updateUploadStatus(u, u.offset);
    if (result.complete) {
      u.state = 'completed';
      u.progress = 100;
      document.getElementById('upload-status').textContent = u.savedAs && u.savedAs !== u.file.name
        ? `${u.file.name} uploaded as “${u.savedAs}”`
        : `${u.file.name} complete`;
      renderTransfers();
      refreshListing();
      beginNextUpload();
    } else {
      uploadNext();
    }
  } catch (error) {
    if (error.name === 'AbortError') return;
    u.chunkSize = Math.max(MIN_CHUNK, Math.floor((u.chunkSize || INIT_CHUNK) / 2 / MIN_CHUNK) * MIN_CHUNK);
    if (!error.permanent && !u.paused && !u.cancelled && (u.retries = (u.retries || 0) + 1) <= 15) {
      const waitMs = Math.min(12000, 700 * Math.pow(1.45, u.retries - 1));
      document.getElementById('upload-status').textContent = `Connection hiccup — syncing & resuming (${u.retries}/15)…`;
      setTimeout(async () => {
        if (upload !== u || u.paused || u.cancelled) return;
        await syncUploadOffset(u);
        if (upload === u && !u.paused && !u.cancelled) uploadNext();
      }, waitMs);
      return;
    }
    u.error = error.message;
    if (error.permanent) {
      u.state = 'error';
      document.getElementById('upload-status').textContent = 'Upload skipped: ' + error.message;
      renderTransfers();
      beginNextUpload();
      return;
    }
    u.state = 'paused';
    offlinePaused = true;
    document.getElementById('upload-status').textContent = 'Connection lost — will auto-resume when back online (or press Resume).';
    renderTransfers();
    document.getElementById('pause-upload').disabled = true;
    document.getElementById('resume-upload').disabled = false;
  }
}

function sendChunk(u, qs, chunk) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest(); u.xhr = xhr;
    xhr.open('PUT', transferBase + '/upload_chunk?' + qs.toString(), true);
    xhr.timeout = Math.max(60000, Math.round(chunk.size / 4096) * 1000);
    xhr.upload.onprogress = event => {
      if (!event.lengthComputable) return;
      const transferred = u.offset + event.loaded;
      const now = Date.now();
      if (now - u.lastUiUpdate >= 200 || transferred >= u.file.size) { u.lastUiUpdate = now; updateUploadStatus(u, transferred); }
    };
    xhr.onload = () => {
      let result;
      try { result = JSON.parse(xhr.responseText); }
      catch (_) {
        const err = new Error(`Unexpected server response (${xhr.status}). Retrying…`);
        err.permanent = false;
        reject(err);
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(result);
      else if (result.resync) resolve(result);
      else {
        const msg = result.error || `Upload failed (${xhr.status})`;
        const transientMsg = /ended early|timed out/i.test(msg);
        const failure = new Error(msg);
        failure.permanent = !transientMsg && ((xhr.status >= 400 && xhr.status < 500 && xhr.status !== 408 && xhr.status !== 429) || xhr.status === 507);
        reject(failure);
      }
    };
    xhr.onerror = () => reject(new Error('Connection interrupted'));
    xhr.ontimeout = () => reject(new Error('Chunk timed out'));
    xhr.onabort = () => reject(new DOMException('Upload paused or cancelled', 'AbortError'));
    xhr.send(chunk);
  });
}

function formatDuration(sec) {
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60), s = sec % 60;
  if (m < 60) return `${m}m ${s}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

function updateUploadStatus(u, transferred) {
  const now = Date.now();
  u.samples = u.samples || [];
  u.samples.push({t: now, b: transferred});
  while (u.samples.length > 2 && now - u.samples[0].t > 4000) u.samples.shift();
  const base = u.samples[0];
  const dt = Math.max((now - base.t) / 1000, 0.15);
  const speed = Math.max(0, transferred - base.b) / dt;
  const remaining = speed > 100 ? Math.max(0, Math.round((u.file.size - transferred) / speed)) : 0;
  const total = Math.max(u.file.size, 1);
  const percent = u.file.size === 0 ? 100 : Math.min(100, Math.round(transferred / total * 100));
  document.getElementById('upload-progress').value = percent;
  document.getElementById('upload-status').textContent = u.file.size === 0
    ? `Uploading ${u.file.name} (empty file)…`
    : `${u.file.name} · ${percent}% (${formatBytes(transferred)} / ${formatBytes(u.file.size)}) · ${formatBytes(speed)}/s${remaining ? ` · ~${formatDuration(remaining)} left` : ''}`;
  u.progress = percent; u.speed = speed; u.remaining = remaining; renderTransfers();
}

function renderTransfers() {
  const summary = document.getElementById('transfer-summary'), list = document.getElementById('transfer-list'); if (!summary || !list) return;
  const total = transferJobs.length, done = transferJobs.filter(j => j.state === 'completed').length;
  const combined = transferJobs.reduce((sum, j) => sum + (j.state === 'completed' ? j.size : j.size * (j.progress || 0) / 100), 0);
  const bytes = transferJobs.reduce((sum, j) => sum + j.size, 0);
  const active = transferJobs.find(j => j.state === 'uploading');
  summary.textContent = total
    ? `Transfers: ${done}/${total} complete · ${formatBytes(combined)} of ${formatBytes(bytes)}${active && active.speed ? ` · ${formatBytes(active.speed)}/s` : ''}`
    : 'Transfers: idle';
  list.innerHTML = transferJobs.map(j => {
    const pct = j.state === 'completed' ? 100 : (j.progress || 0);
    const label = j.error ? `error: ${escapeHtml(j.error)}` : `${j.state} · ${pct}%${j.speed && j.state === 'uploading' ? ` · ${formatBytes(j.speed)}/s` : ''}`;
    return `<div class=transfer-row><div class=tinfo><strong>${escapeHtml(j.name)}</strong><div class=tbar><div class=tfill style='width:${pct}%'></div></div></div><span class='badge badge-${j.state}'>${label}</span></div>`;
  }).join('') || 'Nothing is transferring.';
}

function escapeHtml(value) { return String(value).replace(/[&<>\"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"'":'&#39;'}[c])); }
function pauseUpload() {
  if (!upload) return;
  offlinePaused = false;
  upload.paused = true; upload.state = 'paused';
  if (upload.xhr) upload.xhr.abort();
  document.getElementById('upload-status').textContent = `Paused ${upload.file.name} at ${upload.file.size ? Math.round(upload.offset / upload.file.size * 100) : 0}%`;
  document.getElementById('pause-upload').disabled = true;
  document.getElementById('resume-upload').disabled = false;
  renderTransfers();
}
async function resumeUpload() {
  if (!upload) return;
  offlinePaused = false;
  upload.paused = false; upload.state = 'uploading'; upload.retries = 0;
  await syncUploadOffset(upload);
  upload.samples = [{t: Date.now(), b: upload.offset}];
  document.getElementById('pause-upload').disabled = false;
  document.getElementById('resume-upload').disabled = true;
  renderTransfers();
  uploadNext();
}
async function cancelUpload() {
  if (!upload) return;
  const active = upload;
  active.cancelled = true; active.state = 'cancelled';
  if (active.xhr) active.xhr.abort();
  try { await fetch(transferBase + '/cancel_upload?upload_id=' + encodeURIComponent(active.id), {method: 'POST', credentials: 'same-origin'}); } catch (_) {}
  for (const job of uploadQueue) { if (job.state === 'queued' || job.state === 'paused') job.state = 'cancelled'; }
  document.getElementById('upload-status').textContent = 'Upload cancelled.';
  document.getElementById('upload-progress').value = 0;
  document.getElementById('upload-progress').hidden = true;
  document.getElementById('upload-buttons').hidden = true;
  if (fileInput) fileInput.value = '';
  upload = null;
  renderTransfers();
}
function formatBytes(n) { if (!n) return '0 B'; const units = ['B', 'KB', 'MB', 'GB']; let i = 0; while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + ' ' + units[i]; }

async function refreshListing() {
  try {
    const resp = await fetch(location.href, {credentials: 'same-origin', cache: 'no-store'});
    if (!resp.ok) return;
    const doc = new DOMParser().parseFromString(await resp.text(), 'text/html');
    const nextBody = doc.getElementById('file-tbody');
    const curBody = document.getElementById('file-tbody');
    if (nextBody && curBody) curBody.innerHTML = nextBody.innerHTML;
    const nextBar = doc.querySelector('.folder-bar .muted');
    const curBar = document.querySelector('.folder-bar .muted');
    if (nextBar && curBar) curBar.textContent = nextBar.textContent;
  } catch (_) {}
}

// Auto-submit sort selectors
document.querySelectorAll('[data-autosubmit]').forEach(el => el.addEventListener('change', () => el.form && el.form.submit()));

// Delegated burger dropdown menus, rename modal, preview modal, and delete confirmation
function closeAllMenus() {
  document.querySelectorAll('.dropdown').forEach(d => { d.hidden = true; });
  document.querySelectorAll('[data-action="toggle-menu"]').forEach(b => b.setAttribute('aria-expanded', 'false'));
}
document.addEventListener('click', e => {
  const btn = e.target.closest('[data-action]');
  if (!btn) {
    if (!e.target.closest('.row-menu')) closeAllMenus();
    return;
  }
  const action = btn.dataset.action;
  if (action === 'toggle-menu') {
    const menu = btn.parentElement.querySelector('.dropdown');
    const wasHidden = menu.hidden;
    closeAllMenus();
    menu.hidden = !wasHidden;
    btn.setAttribute('aria-expanded', String(wasHidden));
    if (wasHidden) {
      menu.classList.remove('open-up');
      const rect = menu.getBoundingClientRect();
      if (rect.bottom > window.innerHeight - 12 && btn.getBoundingClientRect().top > rect.height + 16) {
        menu.classList.add('open-up');
      }
    }
    return;
  }
  if (action === 'open-rename') {
    closeAllMenus();
    const modal = document.getElementById('rename-modal');
    document.getElementById('rename-path').value = btn.dataset.path || '';
    const inp = document.getElementById('rename-input');
    inp.value = btn.dataset.name || '';
    modal.hidden = false;
    inp.focus(); inp.select();
    return;
  }
  if (action === 'copy-link') {
    closeAllMenus();
    const full = new URL(btn.dataset.url, location.origin).href;
    navigator.clipboard?.writeText(full).then(() => {
      document.getElementById('upload-status').textContent = 'Download link copied to clipboard.';
    }).catch(() => {});
    return;
  }
  if (action === 'preview') {
    closeAllMenus();
    openPreview(btn.dataset.url, btn.dataset.kind, btn.dataset.name, btn.dataset.download);
  }
});
document.addEventListener('submit', e => {
  const form = e.target.closest('form[data-confirm]');
  if (form && !confirm(form.dataset.confirm)) e.preventDefault();
});
document.getElementById('rename-cancel')?.addEventListener('click', () => { document.getElementById('rename-modal').hidden = true; });
document.getElementById('rename-modal')?.addEventListener('click', e => { if (e.target.id === 'rename-modal') e.target.hidden = true; });

async function openPreview(url, kind, name, downloadUrl) {
  const modal = document.getElementById('preview-modal');
  const body = document.getElementById('preview-body');
  document.getElementById('preview-title').textContent = name || 'Preview';
  document.getElementById('preview-download').href = downloadUrl || url;
  body.innerHTML = '<div class=muted>Loading preview…</div>';
  modal.hidden = false;
  if (kind === 'image') {
    body.innerHTML = '';
    const img = document.createElement('img'); img.src = url; img.alt = name || '';
    body.appendChild(img);
  } else if (kind === 'audio') {
    body.innerHTML = '';
    const au = document.createElement('audio'); au.src = url; au.controls = true; au.autoplay = true;
    body.appendChild(au);
  } else if (kind === 'video') {
    body.innerHTML = '';
    const vid = document.createElement('video'); vid.src = url; vid.controls = true;
    body.appendChild(vid);
  } else if (kind === 'text') {
    try {
      const resp = await fetch(url, {credentials: 'same-origin'});
      const txt = await resp.text();
      body.innerHTML = '';
      const pre = document.createElement('pre'); pre.textContent = txt;
      body.appendChild(pre);
    } catch (_) {
      body.innerHTML = '<div class=error>Could not load preview.</div>';
    }
  }
}
document.getElementById('preview-close')?.addEventListener('click', () => {
  document.getElementById('preview-modal').hidden = true;
  document.getElementById('preview-body').innerHTML = '';
});
document.getElementById('preview-modal')?.addEventListener('click', e => {
  if (e.target.id === 'preview-modal') {
    e.target.hidden = true;
    document.getElementById('preview-body').innerHTML = '';
  }
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    closeAllMenus();
    document.getElementById('rename-modal').hidden = true;
    const pm = document.getElementById('preview-modal');
    if (pm && !pm.hidden) { pm.hidden = true; document.getElementById('preview-body').innerHTML = ''; }
  }
});

setInterval(() => {
  fetch('/heartbeat', {credentials: 'same-origin', cache: 'no-store'}).then(r => {
    if (r.ok && offlinePaused && upload && upload.state === 'paused') resumeUpload();
  }).catch(() => {});
}, 15000);
window.addEventListener('online', () => {
  if (offlinePaused && upload && upload.state === 'paused') resumeUpload();
});
</script>"""

CSS = """:root{--bg:#f3f6fb;--surface:#ffffff;--surface-alt:#eef3fa;--border:#dce4f0;--text:#172033;--muted:#5c6c82;--accent:#1769d1;--accent-hover:#0f56b3;--accent-soft:#eaf2fc;--danger:#b42318;--danger-soft:#fef1f0;--ok-bg:#e7f6ec;--ok-fg:#146434;--shadow:0 8px 28px rgba(24,52,93,.08)}
@media(prefers-color-scheme:dark){:root{--bg:#0f1724;--surface:#182235;--surface-alt:#212e45;--border:#2d3d5a;--text:#e8eef8;--muted:#9aa9c1;--accent:#4c96ff;--accent-hover:#3582f0;--accent-soft:#1b2d4a;--danger:#f0544c;--danger-soft:#381a1c;--ok-bg:#143322;--ok-fg:#6ee09c;--shadow:0 10px 32px rgba(0,0,0,.35)}}
*{box-sizing:border-box}body{font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--text);margin:0;padding:clamp(12px,3vw,28px)}
main{max-width:1060px;margin:auto}.card{max-width:440px;margin:8vh auto;background:var(--surface);padding:clamp(20px,4vw,34px);border-radius:18px;border:1px solid var(--border);box-shadow:var(--shadow)}
.brand-row{display:flex;align-items:center;gap:12px}.topbar{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;margin-bottom:14px}
.top-actions{display:flex;gap:8px;align-items:center}h1{margin:0;font-size:1.35rem;color:var(--text)}h2{margin:0;font-size:1.2rem}h3{margin:0 0 12px}
.header-meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:2px}
.version-pill,.user-pill{display:inline-flex;align-items:center;gap:4px;font-size:.78rem;padding:2px 9px;border-radius:999px;background:var(--surface-alt);color:var(--muted);border:1px solid var(--border)}
.lead{margin:16px 0}label{display:block;font-weight:600;margin:16px 0}
input,select{font:inherit;padding:9px 12px;border:1px solid var(--border);border-radius:10px;background:var(--surface);color:var(--text);min-height:40px}
label input{display:block;width:100%;margin-top:8px}.pw-wrap{display:flex;gap:8px;align-items:center;margin-top:8px}.pw-wrap input{margin-top:0;flex:1}
button,.button,.btn-primary,.btn-soft,.btn-ghost{display:inline-flex;align-items:center;justify-content:center;gap:6px;border-radius:10px;padding:9px 14px;min-height:40px;text-decoration:none;cursor:pointer;font:inherit;font-weight:600;border:1px solid transparent;transition:background .15s,border-color .15s}
button,.btn-primary,.button{background:var(--accent);color:#fff}button:hover,.btn-primary:hover,.button:hover{background:var(--accent-hover)}
.btn-soft{background:var(--accent-soft);color:var(--accent);border-color:var(--border)}.btn-soft:hover{filter:brightness(.96)}
.btn-ghost{background:transparent;color:var(--text);border-color:var(--border)}.btn-ghost:hover{background:var(--surface-alt)}
button:disabled{opacity:.5;cursor:not-allowed}.danger{background:var(--danger);color:#fff}.danger:hover{filter:brightness(.92)}
.breadcrumbs{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:10px 0;font-size:.92rem}.crumb{color:var(--accent);text-decoration:none;padding:3px 6px;border-radius:6px}.crumb:hover{background:var(--surface-alt)}.crumb.current{color:var(--text);font-weight:600}.crumb-sep{color:var(--muted)}
.folder-bar{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px;margin:8px 0 14px}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.search-form,.sort-form,.mkdir-form{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.search-form{flex:1 1 260px}.search-form input[name=q]{flex:1;min-width:140px}
.upload-zone{background:var(--surface);border:2px dashed var(--border);border-radius:14px;padding:16px;transition:border-color .15s,background .15s}
.upload-zone.dragover{border-color:var(--accent);background:var(--accent-soft)}
.upload-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:8px}
.upload-pick{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.upload-pick label{margin:0}
.upload-buttons{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}[hidden]{display:none!important}
progress{display:block;width:100%;height:12px;margin-top:10px;accent-color:var(--accent)}
.transfer-manager{background:var(--surface);border:1px solid var(--border);border-radius:12px;margin-top:12px;padding:10px 14px}
.transfer-manager summary{cursor:pointer;font-weight:600}.transfer-row{display:flex;justify-content:space-between;gap:12px;align-items:center;border-top:1px solid var(--border);padding:8px 0}.tinfo{flex:1;min-width:0}.tinfo strong{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.tbar{height:6px;background:var(--surface-alt);border-radius:999px;overflow:hidden;margin-top:5px}.tfill{height:100%;background:var(--accent);transition:width .2s}
.badge{font-size:.82rem;padding:2px 8px;border-radius:999px;background:var(--surface-alt);color:var(--muted)}.badge-completed{background:var(--ok-bg);color:var(--ok-fg)}.badge-error{background:var(--danger-soft);color:var(--danger)}
.table-wrap{margin-top:14px;background:var(--surface);border:1px solid var(--border);border-radius:14px;box-shadow:var(--shadow);overflow:visible}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:12px 14px;border-bottom:1px solid var(--border);vertical-align:middle}
th{background:var(--surface-alt);font-size:.85rem;text-transform:uppercase;letter-spacing:.03em;color:var(--muted)}
tr:last-child td{border-bottom:0}.col-actions{width:64px;text-align:right}.col-size{white-space:nowrap;width:110px}.col-date{white-space:nowrap;width:155px;color:var(--muted);font-size:.9rem}
.name-wrap{display:flex;align-items:center;gap:10px;min-width:0}.ficon{font-size:1.25rem;flex:0 0 auto}.item-link{color:var(--text);text-decoration:none;font-weight:600;word-break:break-word}.item-link:hover{color:var(--accent);text-decoration:underline}
.mobile-meta{display:none;font-size:.82rem;color:var(--muted);margin-top:2px}.empty-row{text-align:center;color:var(--muted);padding:28px}
.row-menu{position:relative;display:inline-block}.burger-btn{background:var(--surface-alt);color:var(--text);border:1px solid var(--border);width:38px;height:38px;min-height:38px;padding:0;border-radius:10px;font-size:1.05rem}.burger-btn:hover{background:var(--accent-soft);color:var(--accent)}
.dropdown{position:absolute;right:0;top:calc(100% + 4px);min-width:175px;background:var(--surface);border:1px solid var(--border);border-radius:12px;box-shadow:0 12px 32px rgba(0,0,0,.18);padding:6px;z-index:40;display:flex;flex-direction:column;gap:2px}.dropdown.open-up{top:auto;bottom:calc(100% + 4px)}
.menu-item{display:flex;align-items:center;gap:8px;width:100%;text-align:left;justify-content:flex-start;background:transparent;color:var(--text);border:0;padding:8px 10px;min-height:36px;border-radius:8px;font-size:.92rem;font-weight:500;text-decoration:none}.menu-item:hover{background:var(--surface-alt);color:var(--text)}.menu-danger{color:var(--danger)}.menu-danger:hover{background:var(--danger-soft);color:var(--danger)}.menu-form{margin:0}
.muted{color:var(--muted);font-size:.88rem}footer{color:var(--muted);font-size:.8rem;margin-top:18px;text-align:center}
.notice,.connection-note{background:var(--ok-bg);color:var(--ok-fg);padding:12px 14px;border-radius:12px;margin:10px 0}.connection-note{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
.connection-note.internet{background:var(--accent-soft);color:var(--text)}.error{background:var(--danger-soft);color:var(--danger);padding:10px 12px;border-radius:10px;margin:10px 0}
.modal{position:fixed;inset:0;background:rgba(10,16,28,.58);display:flex;align-items:center;justify-content:center;padding:16px;z-index:100}
.modal-card{width:100%;max-width:440px;background:var(--surface);border:1px solid var(--border);border-radius:16px;padding:22px;box-shadow:0 20px 50px rgba(0,0,0,.3)}
.preview-card{max-width:860px;max-height:88vh;display:flex;flex-direction:column}.preview-head{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px}.preview-actions{display:flex;gap:8px}
.preview-body{overflow:auto;max-height:70vh;text-align:center}.preview-body img,.preview-body video{max-width:100%;max-height:66vh;border-radius:8px}.preview-body pre{text-align:left;background:var(--surface-alt);padding:14px;border-radius:10px;overflow:auto;font-size:.86rem;white-space:pre-wrap;word-break:break-word}
.modal-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:12px}
@media(max-width:720px){.col-size,.col-date,thead{display:none}.mobile-meta{display:block}td{padding:11px 12px}.toolbar{flex-direction:column;align-items:stretch}.search-form,.sort-form,.mkdir-form{flex:none;width:100%}.mkdir-form input{flex:1}.sort-form select{flex:1}.upload-head{flex-direction:column;align-items:stretch}.transfer-row{flex-direction:column;align-items:flex-start}}"""


class App:
    def __init__(self, window: tk.Tk):
        self.window = window
        self.ui_queue: queue.Queue = queue.Queue()
        self._pump_job = self.window.after(100, self._pump_ui)
        self.window.title(APP_TITLE)
        self.window.resizable(True, True)
        self._style, self._text_fg, self._text_bg = self._configure_theme()
        self._apply_window_bounds(760, 720, 480, 460)
        self.server: ReusableServer | None = None
        self.thread: threading.Thread | None = None
        self.tunnel_process: subprocess.Popen | None = None
        self.tunnel_generation = 0
        self.tunnel_retry_count = 0
        self.tunnel_logs: list[str] = []
        self.server_port = 0
        self.cloudflared_path = None
        self.bind_host = "127.0.0.1"
        self.share_state: ShareState | None = None
        self.mdns: MdnsResponder | None = None
        self.device_window = None
        self.device_tree = None
        self.device_poll_job = None
        self.pending_release = None
        self.update_banner = None
        self.update_popup = None
        self._popup_shown_version = ""
        self.main_canvas = None
        self.folder_row = None
        self.main_container = None
        self._wrap_labels: list[tuple[ttk.Label, int]] = []
        self.folder: Path | None = None
        self.password = ""
        self.password_var = tk.StringVar()
        self.password_hint_var = tk.StringVar(value=f"0/{MIN_PASSWORD_LENGTH}+ characters required")
        has_cf = bool(find_cloudflared())
        self.public_var = tk.BooleanVar(value=has_cf)
        self.lan_var = tk.BooleanVar(value=not has_cf)
        self.mode_var = tk.StringVar(value="internet" if has_cf else "offline")
        self.qr_password_var = tk.BooleanVar(value=False)
        self.url_var = tk.StringVar(value="Server is stopped")
        self.local_url_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Choose a folder to begin.")
        self.public_url = ""
        self.lan_url = ""
        self.mdns_url = ""
        self.port80_error = ""
        self.port80_forward_port = 0
        self.local_url_label = None
        self.port80_button = None
        self.setup_frame = None
        self.command_notice_shown = False
        self.command_path = str(Path(__file__).resolve())
        if launcher_installed():  # keep an already-installed launcher pointing at this file
            try:
                install_sharer_command()
            except OSError:
                pass
        self.previous_version = record_and_get_previous_version()
        self.password_var.trace_add("write", lambda *_: self._on_password_edit())
        if not SETUP_MARKER.exists() and not has_cf:
            self._build_setup()
        else:
            if not SETUP_MARKER.exists() and has_cf:
                try:
                    CLOUDFLARED_DIR.mkdir(parents=True, exist_ok=True)
                    SETUP_MARKER.write_text("Folder Share setup complete\n", encoding="utf-8")
                except OSError:
                    pass
            self._build_main()
        self.window.protocol("WM_DELETE_WINDOW", self.close)

    def _configure_theme(self) -> tuple[ttk.Style, str, str]:
        style = ttk.Style(self.window)
        system = platform.system().lower()
        if system == "linux" and "clam" in style.theme_names():
            style.theme_use("clam")
        if system == "linux":
            style.configure(".", padding=2)
            style.configure("TButton", padding=(10, 6))
            style.configure("TLabelframe", padding=10)
        try:
            style.configure("Accent.TButton", padding=(12, 7))
            if style.theme_use() == "clam":
                style.configure("Accent.TButton", background="#1769d1", foreground="#ffffff")
                style.map("Accent.TButton", background=[("active", "#0f56b3"), ("disabled", "#9cb6db")])
        except tk.TclError:
            pass
        fg = style.lookup("TLabel", "foreground") or "#172033"
        bg = style.lookup("TFrame", "background") or "#ffffff"
        return style, str(fg), str(bg)

    def _layout_wrap_bar(self, bar: ttk.Frame, left_widgets: list[ttk.Widget], right_widgets: list[ttk.Widget] | None = None, hgap: int = 6, vgap: int = 6, width: int | None = None) -> None:
        try:
            if not bar.winfo_exists():
                return
            w = width if width is not None else bar.winfo_width()
        except tk.TclError:
            return
        if w < 80:
            return
        state = getattr(bar, "_wrap_state", None)
        if state is None:
            state = {"w": -1, "h": -1}
            bar._wrap_state = state  # type: ignore[attr-defined]
        if abs(w - state["w"]) < 4:
            return
        state["w"] = w
        x, y, row_h = 0, 0, 0
        for btn in left_widgets:
            try:
                bw = max(btn.winfo_reqwidth(), 32)
                bh = max(btn.winfo_reqheight(), 24)
            except tk.TclError:
                continue
            if x > 0 and x + bw > w:
                x = 0
                y += row_h + vgap
                row_h = 0
            btn.place(x=x, y=y, width=bw, height=bh)
            x += bw + hgap
            row_h = max(row_h, bh)
        if right_widgets:
            rw_total = 0
            r_sizes: list[tuple[ttk.Widget, int, int]] = []
            for btn in right_widgets:
                try:
                    bw = max(btn.winfo_reqwidth(), 32)
                    bh = max(btn.winfo_reqheight(), 24)
                    r_sizes.append((btn, bw, bh))
                    rw_total += bw + hgap
                except tk.TclError:
                    pass
            rw_total = max(0, rw_total - hgap)
            if x > 0 and x + rw_total <= w:
                rx = w - rw_total
                for btn, bw, bh in r_sizes:
                    btn.place(x=rx, y=y, width=bw, height=bh)
                    rx += bw + hgap
                    row_h = max(row_h, bh)
            else:
                if x > 0:
                    x = 0
                    y += row_h + vgap
                    row_h = 0
                for btn, bw, bh in r_sizes:
                    if x > 0 and x + bw > w:
                        x = 0
                        y += row_h + vgap
                        row_h = 0
                    btn.place(x=x, y=y, width=bw, height=bh)
                    x += bw + hgap
                    row_h = max(row_h, bh)
        total_h = max(y + row_h, 28)
        if total_h != state["h"]:
            state["h"] = total_h
            bar.configure(height=total_h)

    def _enable_wrap_bar(self, bar: ttk.Frame, left_widgets: list[ttk.Widget], right_widgets: list[ttk.Widget] | None = None, hgap: int = 6, vgap: int = 6) -> None:
        bar.pack_propagate(False)
        bar.grid_propagate(False)
        bar.update_idletasks()
        init_h = max([w.winfo_reqheight() for w in [*left_widgets, *(right_widgets or [])]] + [30])
        bar.configure(height=init_h)
        bar.bind("<Configure>", lambda e: self._layout_wrap_bar(bar, left_widgets, right_widgets, hgap, vgap, e.width))
        self.window.after_idle(lambda: self._layout_wrap_bar(bar, left_widgets, right_widgets, hgap, vgap))

    def _apply_window_bounds(self, desired_w: int, desired_h: int, min_w: int, min_h: int) -> None:
        try:
            sw = max(self.window.winfo_screenwidth(), 640)
            sh = max(self.window.winfo_screenheight(), 480)
        except tk.TclError:
            sw, sh = 1280, 800
        w = min(desired_w, sw - 48)
        h = min(desired_h, sh - 80)
        mw = min(min_w, sw - 60)
        mh = min(min_h, sh - 90)
        self.window.minsize(max(360, mw), max(360, mh))
        self.window.geometry(f"{w}x{h}")

    def _register_wrap(self, label: ttk.Label, margin: int = 80) -> ttk.Label:
        self._wrap_labels.append((label, margin))
        return label

    def _update_wraplengths(self, width: int) -> None:
        if width < 200:
            return
        for label, margin in list(self._wrap_labels):
            try:
                if label.winfo_exists():
                    label.configure(wraplength=max(240, width - margin))
            except tk.TclError:
                pass

    def ui(self, function, *args):
        """Run function(*args) on the Tk thread (safe to call from worker threads)."""
        self.ui_queue.put((function, args))

    def _pump_ui(self):
        try:
            while True:
                function, args = self.ui_queue.get_nowait()
                try:
                    function(*args)
                except Exception:
                    traceback.print_exc()
        except queue.Empty:
            pass
        try:
            self._pump_job = self.window.after(100, self._pump_ui)
        except tk.TclError:
            self._pump_job = None  # window was closed

    def _build_setup(self):
        self.window.title("Welcome · " + APP_TITLE)
        self._apply_window_bounds(680, 520, 460, 400)
        self.setup_frame = ttk.Frame(self.window, padding=28)
        self.setup_frame.pack(fill="both", expand=True)
        ttk.Label(self.setup_frame, text="Welcome to Folder Share", font=("TkDefaultFont", 21, "bold")).pack(anchor="w", pady=(8, 4))
        ttk.Label(self.setup_frame, text="Let’s do a quick one-time setup before you share anything.", wraplength=580).pack(anchor="w")
        info = ttk.LabelFrame(self.setup_frame, text="Choose how you want to start", padding=16)
        info.pack(fill="x", pady=(22, 16))
        ttk.Label(info, text="• Online + Offline: downloads the secure Cloudflare tunnel component once so you can share over the internet OR same Wi-Fi.\n• Offline only: skips the download and opens immediately for same-Wi-Fi, router, or mobile hotspot sharing with zero internet.", justify="left", wraplength=540).pack(anchor="w")
        self.setup_status = tk.StringVar(value="Ready to begin")
        self.setup_percent = tk.StringVar(value="0%")
        ttk.Label(self.setup_frame, textvariable=self.setup_status, wraplength=580).pack(anchor="w", pady=(8, 6))
        progress_row = ttk.Frame(self.setup_frame)
        progress_row.pack(fill="x")
        self.setup_progress = ttk.Progressbar(progress_row, mode="determinate", maximum=100)
        self.setup_progress.pack(side="left", fill="x", expand=True)
        ttk.Label(progress_row, textvariable=self.setup_percent, width=6, anchor="e").pack(side="left", padx=(10, 0))
        btn_row = ttk.Frame(self.setup_frame)
        btn_row.pack(anchor="w", pady=(22, 0))
        self.setup_button = ttk.Button(btn_row, text="Set up internet & offline sharing", style="Accent.TButton", command=self.begin_setup)
        self.setup_button.pack(side="left")
        ttk.Button(btn_row, text="Use offline (same Wi-Fi / hotspot only)", command=self.skip_setup).pack(side="left", padx=(10, 0))
        ttk.Label(self.setup_frame, text="You can switch between offline and internet sharing anytime later.", foreground="#65758b", wraplength=580).pack(anchor="w", pady=(16, 0))
        if should_show_command_notice(self.command_path):
            self.window.after(350, self._show_command_notice)
        self.window.after(1500, confirm_update_started)

    def skip_setup(self):
        CLOUDFLARED_DIR.mkdir(parents=True, exist_ok=True)
        SETUP_MARKER.write_text("Folder Share setup skipped (LAN mode)\n", encoding="utf-8")
        self.mode_var.set("offline")
        self.public_var.set(False)
        self.lan_var.set(True)
        self._show_main()

    def begin_setup(self):
        self.setup_button.config(state="disabled")
        self.setup_status.set("Starting setup…")
        threading.Thread(target=self._setup_worker, daemon=True).start()

    def _setup_worker(self):
        try:
            ensure_cloudflared(lambda text, fraction: self.ui(self._setup_progress_update, text, fraction))
            CLOUDFLARED_DIR.mkdir(parents=True, exist_ok=True)
            SETUP_MARKER.write_text("Folder Share setup complete\n", encoding="utf-8")
            self.ui(self._setup_finished)
        except (OSError, urllib.error.URLError, RuntimeError, json.JSONDecodeError, tarfile.TarError) as exc:
            self.ui(self._setup_error, str(exc))

    def _setup_progress_update(self, text: str, fraction: float | None):
        self.setup_status.set(text)
        if fraction is not None:
            percent = max(0, min(100, int(fraction * 100)))
            self.setup_progress["value"] = percent
            self.setup_percent.set(f"{percent}%")

    def _setup_finished(self):
        self.setup_progress["value"] = 100
        self.setup_percent.set("100%")
        self.setup_status.set("Setup complete. Opening Folder Share…")
        self.mode_var.set("internet")
        self.public_var.set(True)
        self.window.after(450, self._show_main)

    def _setup_error(self, details: str):
        self.setup_button.config(state="normal")
        self.setup_status.set("Setup could not finish. Nothing is being shared.")
        messagebox.showerror("Setup needs attention", "I could not finish the one-time setup.\n\nCheck your internet connection and press Begin one-time setup to try again, or choose 'Skip for now (same Wi-Fi only)'.\n\nDetails: " + details)

    def _show_main(self):
        if self.setup_frame:
            self.setup_frame.destroy()
            self.setup_frame = None
        self._build_main()

    def _build_main(self):
        self.window.title(APP_TITLE)
        self._apply_window_bounds(760, 740, 480, 460)
        self._wrap_labels.clear()

        container = ttk.Frame(self.window)
        container.pack(fill="both", expand=True)
        self.main_container = container
        canvas = tk.Canvas(container, highlightthickness=0, borderwidth=0)
        self.main_canvas = canvas
        vbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        outer = ttk.Frame(canvas, padding=(24, 20))
        win_id = canvas.create_window((0, 0), window=outer, anchor="nw")

        def sync_scroll(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            req_h = outer.winfo_reqheight()
            vis_h = canvas.winfo_height()
            if req_h > vis_h and vis_h > 10:
                if not vbar.winfo_ismapped():
                    vbar.pack(side="right", fill="y")
            else:
                if vbar.winfo_ismapped():
                    vbar.pack_forget()

        def on_canvas_resize(event):
            canvas.itemconfigure(win_id, width=event.width)
            self._update_wraplengths(event.width)
            sync_scroll()

        outer.bind("<Configure>", sync_scroll)
        canvas.bind("<Configure>", on_canvas_resize)

        def on_wheel(event):
            if vbar.winfo_ismapped():
                delta = -1 if getattr(event, "delta", 0) > 0 or getattr(event, "num", 0) == 4 else 1
                canvas.yview_scroll(delta, "units")

        canvas.bind_all("<MouseWheel>", on_wheel)
        canvas.bind_all("<Button-4>", on_wheel)
        canvas.bind_all("<Button-5>", on_wheel)

        header = ttk.Frame(outer)
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text=APP_TITLE, font=("TkDefaultFont", 20, "bold")).pack(anchor="w")
        self._register_wrap(ttk.Label(header, text=f"Share one folder safely over the internet or same Wi-Fi · v{APP_VERSION}")).pack(anchor="w", pady=(2, 0))

        self.update_banner = ttk.Frame(outer, padding=10, relief="groove")

        folder_row = ttk.Frame(outer)
        folder_row.pack(fill="x", pady=(0, 12))
        self.folder_row = folder_row
        self.choose_button = ttk.Button(folder_row, text="Choose folder…", command=self.choose_folder)
        self.choose_button.pack(side="left")
        self.folder_label = self._register_wrap(ttk.Label(folder_row, text="No folder selected"), 220)
        self.folder_label.pack(side="left", padx=(12, 0), fill="x", expand=True)

        password_box = ttk.LabelFrame(outer, text="Access password & sharing mode", padding=12)
        password_box.pack(fill="x", pady=(0, 12))
        self._register_wrap(ttk.Label(password_box, text=f"Use at least {MIN_PASSWORD_LENGTH} characters. You can change the password even while sharing.")).pack(anchor="w")
        password_row = ttk.Frame(password_box)
        password_row.pack(fill="x", pady=(7, 0))
        self.password_entry = ttk.Entry(password_row, textvariable=self.password_var, show="•")
        self.password_entry.pack(fill="x", expand=True)
        self.password_entry.bind("<Return>", lambda _e: self.apply_password() if self.share_state else self.start())
        pw_btn_row = ttk.Frame(password_box)
        pw_btn_row.pack(fill="x", pady=(6, 0))
        self.show_password_button = ttk.Button(pw_btn_row, text="Show", width=6, command=self.toggle_password)
        pw_gen_btn = ttk.Button(pw_btn_row, text="Generate", command=self.generate_password)
        pw_copy_btn = ttk.Button(pw_btn_row, text="Copy", width=6, command=self.copy_password)
        self.apply_pw_button = ttk.Button(pw_btn_row, text="Apply password", command=self.apply_password, state="disabled")
        self._enable_wrap_bar(pw_btn_row, [self.show_password_button, pw_gen_btn, pw_copy_btn, self.apply_pw_button])
        self._register_wrap(ttk.Label(password_box, textvariable=self.password_hint_var, foreground="#5c6c82")).pack(anchor="w", pady=(5, 0))
        ttk.Radiobutton(password_box, text="Internet link (HTTPS via Cloudflare) — share anywhere", value="internet", variable=self.mode_var, command=self._on_mode_change).pack(anchor="w", pady=(9, 0))
        self.lan_check = ttk.Checkbutton(password_box, text="Also allow direct same-Wi-Fi access (faster on local network, unencrypted)", variable=self.lan_var)
        self.lan_check.pack(anchor="w", padx=(22, 0), pady=(2, 0))
        ttk.Radiobutton(password_box, text="Offline / Same Wi-Fi or Hotspot only — no internet required", value="offline", variable=self.mode_var, command=self._on_mode_change).pack(anchor="w", pady=(5, 0))
        self._on_mode_change()

        start_row = ttk.Frame(outer)
        start_row.pack(fill="x", pady=(2, 12))
        self.start_button = ttk.Button(start_row, text="Start secure sharing", style="Accent.TButton", command=self.start, state="disabled")
        self.stop_button = ttk.Button(start_row, text="Stop sharing", command=self.stop, state="disabled")
        self.devices_button = ttk.Button(start_row, text="Connected devices (0)", command=self.show_devices, state="disabled")
        self._enable_wrap_bar(start_row, [self.start_button, self.stop_button], [self.devices_button], hgap=8)

        box = ttk.LabelFrame(outer, text="Share details", padding=14)
        box.pack(fill="x", pady=(0, 12))
        self._register_wrap(ttk.Label(box, textvariable=self.url_var, font=("TkDefaultFont", 11, "bold")), 100).pack(anchor="w")
        self.local_url_label = self._register_wrap(ttk.Label(box, textvariable=self.local_url_var), 100)
        self.local_url_label.pack(anchor="w", pady=(4, 0))
        self.port80_button = ttk.Button(box, text="Enable http://sharer.local (remove port number)", command=self.enable_port80)
        self.password_label = self._register_wrap(ttk.Label(box, text="Your password will not be displayed here."), 100)
        self.password_label.pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(box, text="Include the password in the QR code (anyone who scans it gets in)", variable=self.qr_password_var).pack(anchor="w", pady=(6, 0))
        copy_row = ttk.Frame(box)
        copy_row.pack(fill="x", pady=(10, 0))
        self.qr_button = ttk.Button(copy_row, text="Show QR code", command=self.show_qr, state="disabled")
        copy_link_btn = ttk.Button(copy_row, text="Copy link", command=self.copy_link)
        copy_msg_btn = ttk.Button(copy_row, text="Copy message", command=self.copy_message)
        self.open_browser_button = ttk.Button(copy_row, text="Open in browser", command=self.open_in_browser, state="disabled")
        self.new_link_button = ttk.Button(copy_row, text="New link", command=self.rotate_tunnel, state="disabled")
        self._enable_wrap_bar(copy_row, [self.qr_button, copy_link_btn, copy_msg_btn, self.open_browser_button, self.new_link_button])

        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.pack(fill="x", pady=(4, 6))
        self._register_wrap(ttk.Label(outer, textvariable=self.status_var)).pack(anchor="w")

        footer = ttk.Frame(outer)
        footer.pack(fill="x", pady=(14, 0))
        updates_btn = ttk.Button(footer, text="Check for updates", command=self.check_updates_now)
        self.launcher_btn = ttk.Button(
            footer,
            text=f"Remove '{LAUNCH_COMMAND}' command" if launcher_installed() else f"Add '{LAUNCH_COMMAND}' command",
            command=self.toggle_launcher,
        )
        log_btn = ttk.Button(footer, text="View log", command=self.show_log)
        self._enable_wrap_bar(footer, [updates_btn, self.launcher_btn], [log_btn], hgap=8)

        if should_show_update_notice(self.previous_version):
            self.window.after(350, self._show_version_notice)
        elif should_show_command_notice(self.command_path):
            self.window.after(350, self._show_command_notice)
        self.window.after(1200, self.check_for_updates_async)
        self.window.after(1500, confirm_update_started)
        if ROLLBACK_NOTICE_PATH.exists():
            self.window.after(600, self._show_rollback_notice)

    def _on_mode_change(self):
        offline = self.mode_var.get() == "offline"
        self.public_var.set(not offline)
        if offline:
            self.lan_var.set(True)
        if hasattr(self, "lan_check"):
            self.lan_check.config(state="disabled" if offline else "normal")

    def _on_password_edit(self):
        pw = self.password_var.get()
        if "\n" in pw or "\r" in pw:
            self.password_hint_var.set("Password cannot contain line breaks.")
            if hasattr(self, "apply_pw_button"):
                self.apply_pw_button.config(state="disabled")
            return
        if len(pw) < MIN_PASSWORD_LENGTH:
            self.password_hint_var.set(f"{len(pw)}/{MIN_PASSWORD_LENGTH}+ characters (need {MIN_PASSWORD_LENGTH - len(pw)} more)")
            if hasattr(self, "apply_pw_button"):
                self.apply_pw_button.config(state="disabled")
            return
        if self.share_state:
            if pw != self.password:
                self.password_hint_var.set(f"✓ {len(pw)} chars — press Apply password to update the live share")
                if hasattr(self, "apply_pw_button"):
                    self.apply_pw_button.config(state="normal")
            else:
                self.password_hint_var.set(f"✓ Active password ({len(pw)} chars)")
                if hasattr(self, "apply_pw_button"):
                    self.apply_pw_button.config(state="disabled")
        else:
            self.password_hint_var.set(f"✓ Password ready ({len(pw)} chars)")
            if hasattr(self, "apply_pw_button"):
                self.apply_pw_button.config(state="disabled")

    def apply_password(self):
        if not self.share_state:
            return
        new_pw = self.password_var.get()
        if len(new_pw) < MIN_PASSWORD_LENGTH:
            messagebox.showerror("Password too short", f"Please choose a password with at least {MIN_PASSWORD_LENGTH} characters.")
            return
        if "\n" in new_pw or "\r" in new_pw:
            messagebox.showerror("Invalid password", "The password cannot contain line breaks.")
            return
        if new_pw == self.password:
            return
        revoked = self.share_state.update_password(new_pw)
        self.password = new_pw
        self._on_password_edit()
        self.refresh_devices()
        note = f" ({revoked} connected device{'s' if revoked != 1 else ''} signed out)" if revoked else ""
        self.status_var.set(f"Password updated live{note}. Visitors must use the new password.")

    def check_for_updates_async(self):
        threading.Thread(target=self._update_check_worker, daemon=True).start()
        self.window.after(6 * 60 * 60 * 1000, self.check_for_updates_async)  # and again every 6 hours

    def _update_check_worker(self):
        release = fetch_latest_release()
        if release:
            self.ui(self._show_update_banner, release, True)

    def _skipped_version(self) -> str:
        try:
            return UPDATE_SKIPPED_PATH.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _show_update_banner(self, release, show_popup: bool = False):
        self.pending_release = release
        if release["version"] == self._skipped_version() and not release.get("critical"):
            return
        if self.server:
            self.status_var.set(f"Update {release['version']} is ready. It can be installed after sharing stops.")
            return
        if self.update_banner and not self.update_banner.winfo_ismapped():
            for child in self.update_banner.winfo_children():
                child.destroy()
            urgent = release.get("critical") or (release.get("min_version") and version_tuple(APP_VERSION) < version_tuple(release["min_version"]))
            title = f"Please update to keep sharing safely (version {release['version']})" if urgent else f"A new version ({release['version']}) is available."
            self._register_wrap(ttk.Label(self.update_banner, text=title, font=("TkDefaultFont", 11, "bold")), 120).pack(anchor="w")
            if release.get("notes"):
                notes = tk.Text(self.update_banner, height=5, wrap="word", fg=self._text_fg, bg=self._text_bg, relief="flat")
                notes.insert("1.0", "What's new:\n" + release["notes"][:1500])
                notes.config(state="disabled")
                notes.pack(fill="x", pady=(6, 6))
            buttons = ttk.Frame(self.update_banner)
            buttons.pack(anchor="e")
            ttk.Button(buttons, text="Update now", style="Accent.TButton", command=self.update_now).pack(side="left", padx=(0, 6))
            if not release.get("critical"):
                ttk.Button(buttons, text="Remind me later", command=self.hide_update_banner).pack(side="left", padx=(0, 6))
                ttk.Button(buttons, text="Skip this version", command=self.skip_update).pack(side="left")
            if self.folder_row and self.folder_row.winfo_exists():
                self.update_banner.pack(fill="x", pady=(0, 12), before=self.folder_row)
            else:
                self.update_banner.pack(fill="x", pady=(0, 12))
            if self.main_canvas and self.main_canvas.winfo_exists():
                self.main_canvas.yview_moveto(0)
        if show_popup and release["version"] != self._popup_shown_version:
            self._popup_shown_version = release["version"]
            self._show_update_popup(release)

    def _show_update_popup(self, release):
        if self.update_popup and self.update_popup.winfo_exists():
            self.update_popup.deiconify()
            self.update_popup.lift()
            return
        popup = self.update_popup = tk.Toplevel(self.window)
        popup.title(f"Update available · {APP_TITLE}")
        popup.transient(self.window)
        frame = ttk.Frame(popup, padding=20)
        frame.pack(fill="both", expand=True)
        urgent = release.get("critical") or (release.get("min_version") and version_tuple(APP_VERSION) < version_tuple(release["min_version"]))
        heading = f"Version {release['version']} is ready (please update)" if urgent else f"Friendly Folder Share {release['version']} is available"
        ttk.Label(frame, text=heading, font=("TkDefaultFont", 14, "bold"), wraplength=460).pack(anchor="w")
        ttk.Label(frame, text=f"You are currently running version {APP_VERSION}.", foreground="#5c6c82").pack(anchor="w", pady=(4, 10))
        if release.get("notes"):
            notes = tk.Text(frame, height=8, width=58, wrap="word", fg=self._text_fg, bg=self._text_bg, relief="solid", borderwidth=1)
            notes.insert("1.0", release["notes"][:2000])
            notes.config(state="disabled")
            notes.pack(fill="both", expand=True, pady=(0, 12))
        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x")

        def do_update():
            self._close_update_popup()
            self.update_now()

        def do_later():
            self._close_update_popup()
            self.hide_update_banner()

        def do_skip():
            self._close_update_popup()
            self.skip_update()

        ttk.Button(btn_row, text="Update now", style="Accent.TButton", command=do_update).pack(side="right")
        if not release.get("critical"):
            ttk.Button(btn_row, text="Remind me later", command=do_later).pack(side="right", padx=(0, 8))
            ttk.Button(btn_row, text="Skip this version", command=do_skip).pack(side="left")
        popup.protocol("WM_DELETE_WINDOW", self._close_update_popup)
        popup.lift()

    def _close_update_popup(self):
        if self.update_popup:
            try:
                self.update_popup.destroy()
            except tk.TclError:
                pass
            self.update_popup = None

    def hide_update_banner(self):
        self.update_banner.pack_forget()
        self._close_update_popup()

    def skip_update(self):
        if self.pending_release:
            try:
                UPDATE_SKIPPED_PATH.parent.mkdir(parents=True, exist_ok=True)
                UPDATE_SKIPPED_PATH.write_text(self.pending_release["version"] + "\n", encoding="utf-8")
            except OSError:
                pass
        self.hide_update_banner()
        self.status_var.set("Okay, we will not remind you about that version. 'Check for updates' still finds it.")

    def check_updates_now(self):
        self.status_var.set("Checking for updates…")
        def work():
            self.ui(self._manual_check_done, fetch_latest_release())
        threading.Thread(target=work, daemon=True).start()

    def _manual_check_done(self, release):
        if release:
            if release["version"] == self._skipped_version():
                UPDATE_SKIPPED_PATH.unlink(missing_ok=True)
            self._popup_shown_version = ""
            self.status_var.set(f"Version {release['version']} is available.")
            self._show_update_banner(release, show_popup=True)
        else:
            self.status_var.set(f"Version {APP_VERSION} · Up to date ✓ (or the update server could not be reached)")

    def update_now(self):
        if not self.pending_release:
            return
        if self.server:
            messagebox.showinfo("Sharing is active", "Stop sharing before installing an update. People connected right now will not be interrupted until you stop.")
            return
        if not messagebox.askyesno("Install update", f"Download and install Folder Share {self.pending_release['version']} now?"):
            return
        threading.Thread(target=self._update_install_worker, args=(self.pending_release,), daemon=True).start()

    def _update_install_worker(self, release):
        try:
            install_verified_update(release, progress=lambda text: self.ui(self.status_var.set, text))
        except (OSError, ValueError, UnicodeError, SyntaxError) as exc:
            self.ui(self.status_var.set, "The update was not installed. Your current version is unchanged.")
            self.ui(messagebox.showerror, "Update could not be installed", f"The update was not installed, and your current version still works.\n\nWhat to do: check your internet connection and try again later.\n\nDetails: {exc}")
            return
        self.ui(self.status_var.set, f"Step 4 of 4: Restarting as version {release['version']}…")
        self.ui(restart_app)

    def _show_rollback_notice(self):
        try:
            bad, old = ROLLBACK_NOTICE_PATH.read_text(encoding="utf-8").split()[:2]
            ROLLBACK_NOTICE_PATH.unlink(missing_ok=True)
        except (OSError, ValueError):
            return
        messagebox.showwarning("Update rolled back", f"Version {bad} did not start properly, so Folder Share went back to version {old}.\n\nYour settings are unchanged. Details were saved to the log:\n{LOG_PATH}")

    def toggle_launcher(self):
        if launcher_installed():
            self.remove_launcher()
        else:
            try:
                self.command_path = install_sharer_command()
                self.launcher_btn.config(text=f"Remove '{LAUNCH_COMMAND}' command")
                messagebox.showinfo("Quick launch ready", f"Open a new terminal and type: {LAUNCH_COMMAND}\n\nLauncher: {self.command_path}")
            except OSError as exc:
                messagebox.showerror("Could not add command", f"The command could not be added.\n\nDetails: {exc}")

    def remove_launcher(self):
        if messagebox.askyesno("Remove command", f"Remove the '{LAUNCH_COMMAND}' terminal command?"):
            uninstall_sharer_command()
            if hasattr(self, "launcher_btn"):
                self.launcher_btn.config(text=f"Add '{LAUNCH_COMMAND}' command")
            messagebox.showinfo("Removed", "The command was removed. Folder Share still runs with: python3 sharer.py")

    def show_log(self):
        win = tk.Toplevel(self.window)
        win.title("Folder Share Log")
        win.geometry("680x420")
        win.transient(self.window)
        frame = ttk.Frame(win, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=str(LOG_PATH), foreground="#5c6c82").pack(anchor="w", pady=(0, 6))
        text = tk.Text(frame, wrap="word", fg=self._text_fg, bg=self._text_bg)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        try:
            content = LOG_PATH.read_text(encoding="utf-8", errors="replace")[-20000:] if LOG_PATH.exists() else "No log entries yet."
        except OSError as exc:
            content = f"Could not read log: {exc}"
        text.insert("1.0", content)
        text.see("end")
        text.config(state="disabled")

    def toggle_password(self):
        showing = self.password_entry.cget("show") == ""
        self.password_entry.config(show="•" if showing else "")
        self.show_password_button.config(text="Show" if showing else "Hide")

    def generate_password(self):
        alphabet = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        new_pw = "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))
        self.password_var.set(new_pw)
        self.password_entry.config(show="")
        self.show_password_button.config(text="Hide")
        if self.share_state:
            self.apply_password()

    def _copy(self, text: str, done: str):
        self.window.clipboard_clear()
        self.window.clipboard_append(text)
        self.window.update()
        self.status_var.set(done)

    def copy_password(self):
        if self.password_var.get():
            self._copy(self.password_var.get(), "Password copied.")

    def _share_link(self) -> str:
        if self.public_url:
            return self.public_url
        current = self.url_var.get()
        if current.startswith("http"):
            return current
        return self.lan_url if self.lan_url.startswith("http") else ""

    def copy_link(self):
        if self._share_link():
            self._copy(self._share_link(), "Link copied.")
        else:
            self.status_var.set("Start sharing first; the link will appear here.")

    def copy_message(self):
        if self._share_link() and self.password:
            self._copy(f"Open this link: {self._share_link()} and use this password: {self.password}", "Message copied. Send it only to someone you trust.")
        else:
            self.status_var.set("Start sharing first; then you can copy a ready-to-send message.")

    def open_in_browser(self):
        link = self._share_link()
        if not link:
            self.status_var.set("Start sharing first; the link will appear here.")
            return
        target = link
        if not self.public_url:
            can_resolve_local = False
            try:
                socket.getaddrinfo("sharer.local", None, socket.AF_INET)
                can_resolve_local = True
            except OSError:
                can_resolve_local = False
            if not can_resolve_local:
                target = self.lan_url or f"http://127.0.0.1:{self.server_port}/"
        import webbrowser
        webbrowser.open(target)

    def rotate_tunnel(self):
        if not self.server or not self.public_var.get():
            return
        self.tunnel_retry_count = 0
        self.status_var.set("Creating a fresh encrypted internet link…")
        self.url_var.set("Starting new encrypted internet link…")
        self.progress.start(12)
        if not self.cloudflared_path:
            self.cloudflared_path = find_cloudflared()
        self._start_tunnel(self.server_port, self.cloudflared_path)

    def _show_version_notice(self):
        notice = tk.Toplevel(self.window)
        notice.title("Folder Share updated")
        notice.transient(self.window)
        notice.grab_set()
        frame = ttk.Frame(notice, padding=22)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Folder Share was updated", font=("TkDefaultFont", 15, "bold")).pack(anchor="w")
        ttk.Label(frame, text=f"This installation was updated from version {self.previous_version} to {APP_VERSION}.\n\nPeople using an older copy will not receive this notice until they run the updated file. Please share the new file with them.", wraplength=480, justify="left").pack(anchor="w", pady=(12, 16))
        hide = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="Don’t show this notification again", variable=hide).pack(anchor="w")
        def close_notice():
            if hide.get():
                NOTICE_DISMISSED_PATH.write_text(APP_VERSION + "\n", encoding="utf-8")
            notice.grab_release()
            notice.destroy()
            if should_show_command_notice(self.command_path):
                self.window.after(200, self._show_command_notice)
        ttk.Button(frame, text="OK", command=close_notice).pack(anchor="e", pady=(18, 0))
        notice.protocol("WM_DELETE_WINDOW", close_notice)

    def _show_command_notice(self):
        """Ask first: adding the command edits shell startup files / the Windows PATH."""
        if self.command_notice_shown:
            return
        self.command_notice_shown = True
        agreed = messagebox.askyesno("Add a quick-launch command?", f"Folder Share can add a '{LAUNCH_COMMAND}' command, so you can start it by typing '{LAUNCH_COMMAND}' in a terminal.\n\nYou can remove it later from this window.\n\nAdd the command?", default="no")
        try:
            COMMAND_NOTICE_DISMISSED_PATH.write_text(str(Path(__file__).resolve()) + "\n", encoding="utf-8")
        except OSError:
            pass
        if agreed:
            try:
                self.command_path = install_sharer_command()
                if hasattr(self, "launcher_btn"):
                    self.launcher_btn.config(text=f"Remove '{LAUNCH_COMMAND}' command")
                messagebox.showinfo("Quick launch ready", f"Open a new terminal and type: {LAUNCH_COMMAND}\n\nLauncher: {self.command_path}")
            except OSError as exc:
                messagebox.showerror("Could not add the command", f"The command could not be added.\n\nDetails: {exc}")

    def choose_folder(self):
        chosen = filedialog.askdirectory(title="Choose the folder to share")
        if chosen:
            candidate = Path(chosen).resolve()
            try:
                next(candidate.iterdir(), None)
            except PermissionError:
                messagebox.showerror(
                    "Folder permission needed",
                    f"Folder Share does not have permission to read:\n{candidate}\n\n"
                    "On macOS, grant Terminal/Python access in System Settings → Privacy & Security → Files and Folders, "
                    "or choose another folder.",
                )
                return
            except OSError as exc:
                messagebox.showerror("Cannot open folder", f"Could not open {candidate}.\n\nDetails: {exc}")
                return
            self.folder = candidate
            self.folder_label.config(text=str(self.folder))
            self.start_button.config(state="normal")
            self.status_var.set("Ready. Only this folder and its contents will be accessible.")

    def _devices_panel_open(self) -> bool:
        return bool(self.device_window and self.device_tree and self.device_window.winfo_exists())

    def show_devices(self):
        if not self.share_state:
            return
        if self._devices_panel_open():
            self.device_window.deiconify()
            self.device_window.lift()
            self.refresh_devices()
            return
        window = self.device_window = tk.Toplevel(self.window)
        window.title("Connected devices · Owner controls")
        try:
            sw = max(window.winfo_screenwidth(), 640)
            sh = max(window.winfo_screenheight(), 480)
        except tk.TclError:
            sw, sh = 1280, 800
        w = min(740, sw - 48)
        h = min(410, sh - 80)
        window.minsize(min(400, sw - 60), min(280, sh - 90))
        window.geometry(f"{w}x{h}")
        window.transient(self.window)
        window.protocol("WM_DELETE_WINDOW", self._close_devices)

        container = ttk.Frame(window, padding=(16, 14))
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)

        ttk.Label(container, text="Connected devices", font=("TkDefaultFont", 15, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 3))
        subtitle = ttk.Label(
            container,
            text="This panel is only on the owner’s computer. Select a device, then press Disconnect selected to end its Folder Share session. Hold Ctrl or Shift to select several.",
            wraplength=max(260, w - 40),
        )
        subtitle.grid(row=1, column=0, sticky="ew", pady=(0, 10))

        table = ttk.Frame(container)
        table.grid(row=2, column=0, sticky="nsew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)

        columns = ("nickname", "status", "connected", "last_seen", "address")
        self.device_tree = ttk.Treeview(table, columns=columns, show="headings", height=6, selectmode="extended")
        headings = {"nickname": "Nickname", "status": "Status", "connected": "Connected", "last_seen": "Last seen", "address": "Network address"}
        weights = {"nickname": 0.25, "status": 0.12, "connected": 0.23, "last_seen": 0.20, "address": 0.20}
        minwidths = {"nickname": 100, "status": 65, "connected": 115, "last_seen": 85, "address": 105}
        for column in columns:
            self.device_tree.heading(column, text=headings[column])
            self.device_tree.column(column, width=int(660 * weights[column]), minwidth=minwidths[column], stretch=True, anchor="w")

        vbar = ttk.Scrollbar(table, orient="vertical", command=self.device_tree.yview)
        hbar = ttk.Scrollbar(table, orient="horizontal", command=self.device_tree.xview)
        self.device_tree.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        self.device_tree.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")

        last_table_w = [0]

        def on_container_resize(event):
            try:
                if subtitle.winfo_exists():
                    subtitle.configure(wraplength=max(240, event.width - 36))
            except tk.TclError:
                pass

        def on_tree_resize(event):
            tw = event.width
            if tw < 120 or abs(tw - last_table_w[0]) < 8 or not self.device_tree:
                return
            last_table_w[0] = tw
            avail = max(tw - 4, sum(minwidths.values()))
            for column in columns:
                col_w = max(minwidths[column], int(avail * weights[column]))
                self.device_tree.column(column, width=col_w)

        container.bind("<Configure>", on_container_resize)
        self.device_tree.bind("<Configure>", on_tree_resize)

        actions = ttk.Frame(container)
        actions.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        disconnect_btn = ttk.Button(actions, text="Disconnect selected", command=self.disconnect_selected)
        refresh_btn = ttk.Button(actions, text="Refresh", command=self.refresh_devices)
        close_btn = ttk.Button(actions, text="Close", command=self._close_devices)
        self._enable_wrap_bar(actions, [disconnect_btn, refresh_btn], [close_btn], hgap=8)
        self.refresh_devices()

    def _close_devices(self):
        if self.device_window:
            try:
                self.device_window.destroy()
            except tk.TclError:
                pass
        self.device_window = None
        self.device_tree = None

    def refresh_devices(self):
        """Update the button count and, if open, the panel. Never rebuilds the table,
        so a device the owner has selected stays selected."""
        if not self.share_state:
            return
        devices = self.share_state.devices()
        if hasattr(self, "devices_button"):
            self.devices_button.config(text=f"Connected devices ({len(devices)})")
        if self._devices_panel_open():
            rows = []
            for token, device in devices:
                connected = time.strftime("%Y-%m-%d %H:%M", time.localtime(device["connected_at"]))
                last_seen = time.strftime("%H:%M:%S", time.localtime(device["last_seen"]))
                status = "Online" if device["online"] else "Away"
                rows.append((token, (device["nickname"], status, connected, last_seen, device["address"])))
            sync_tree_rows(self.device_tree, rows)

    def _start_device_polling(self):
        self._stop_device_polling()
        self.device_poll_job = self.window.after(2000, self._device_poll)

    def _stop_device_polling(self):
        if self.device_poll_job is not None:
            try:
                self.window.after_cancel(self.device_poll_job)
            except tk.TclError:
                pass
            self.device_poll_job = None

    def _device_poll(self):
        self.device_poll_job = None
        if not self.share_state:
            return
        self.refresh_devices()
        self.device_poll_job = self.window.after(2000, self._device_poll)

    def disconnect_selected(self):
        if not self.share_state or not self._devices_panel_open():
            return
        selected = self.device_tree.selection()
        if not selected:
            messagebox.showinfo("Choose a device", "Select a connected device first.", parent=self.device_window)
            return
        for token in selected:
            self.share_state.revoke_session(token)
        self.refresh_devices()

    def start(self):
        if not self.folder:
            return
        password = self.password_var.get()
        if len(password) < MIN_PASSWORD_LENGTH:
            messagebox.showerror("Password too short", f"Please choose a password with at least {MIN_PASSWORD_LENGTH} characters.")
            return
        if "\n" in password or "\r" in password:
            messagebox.showerror("Invalid password", "The password cannot contain line breaks.")
            return
        self.password = password
        self._on_password_edit()
        self.choose_button.config(state="disabled")
        self.start_button.config(state="disabled")
        self.stop_button.config(state="disabled")
        self.progress.start(12)
        self.status_var.set("Preparing secure sharing… the window will remain usable.")
        if self.public_var.get():
            threading.Thread(target=self._prepare_public_start, daemon=True).start()
        else:
            self._start_server(None)

    def _prepare_public_start(self):
        try:
            path = ensure_cloudflared(lambda text, fraction: self.ui(self.status_var.set, text))
            self.ui(lambda: self._start_server(path))
        except (OSError, urllib.error.URLError, RuntimeError, json.JSONDecodeError, tarfile.TarError) as exc:
            self.ui(self._setup_failed, str(exc))

    def _setup_failed(self, details: str):
        self.progress.stop()
        self.choose_button.config(state="normal")
        self.start_button.config(state="normal" if self.folder else "disabled")
        self.status_var.set("Internet setup did not finish. Nothing is being shared.")
        switch_offline = messagebox.askyesno(
            "Internet setup could not finish",
            "I could not prepare the internet link (no internet connection or download blocked).\n\n"
            f"Details: {details}\n\n"
            "Would you like to switch to Offline / Same Wi-Fi mode and start sharing locally right now?",
        )
        if switch_offline:
            self.mode_var.set("offline")
            self._on_mode_change()
            self.start()

    def _start_server(self, cloudflared_path: str | None):
        if not self.folder:
            return
        state = ShareState(self.folder, self.password)
        self.share_state = state
        lan_enabled = not self.public_var.get() or self.lan_var.get()
        self.bind_host = "0.0.0.0" if lan_enabled else "127.0.0.1"
        port_candidates = (80, 8080, 0) if lan_enabled else (0,)
        last_exc: OSError | None = None
        self.port80_error = ""
        self.port80_forward_port = 0
        self.server = None
        for candidate_port in port_candidates:
            try:
                self.server = ReusableServer((self.bind_host, candidate_port), FolderHandler)
                break
            except OSError as exc:
                last_exc = exc
                if candidate_port == 80:
                    if isinstance(exc, PermissionError) or exc.errno in (errno.EACCES, errno.EPERM):
                        self.port80_error = "permission"
                    else:
                        self.port80_error = "in_use"
        if self.server is None:
            self.share_state = None
            self.progress.stop()
            self.choose_button.config(state="normal")
            self.start_button.config(state="normal" if self.folder else "disabled")
            self.status_var.set("Sharing could not start. Nothing is being shared.")
            messagebox.showerror("Could not start", f"The server could not start.\n\n{last_exc}")
            return
        self.server.share_state = state  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        port = self.server.server_address[1]
        self.server_port = port
        self.cloudflared_path = cloudflared_path
        self.tunnel_retry_count = 0
        ips = self._update_local_links_ui(lan_enabled)
        self.stop_button.config(state="normal")
        self.devices_button.config(state="normal")
        self.open_browser_button.config(state="normal")
        self.refresh_devices()
        self._start_device_polling()
        if self.public_var.get() and cloudflared_path:
            self.new_link_button.config(state="normal")
            self.qr_button.config(state="normal" if lan_enabled else "disabled")
            self.url_var.set("Starting encrypted internet link…")
            self.password_label.config(text="Password is active and hidden.")
            self.status_var.set("Starting a secure HTTPS tunnel. Keep this window open…")
            self._start_tunnel(port, cloudflared_path)
        else:
            self.progress.stop()
            self.qr_button.config(state="normal")
            self.password_label.config(text="Password is active and hidden.")
            if ips:
                shown = self.mdns_url or self.lan_url
                extra = " (click 'Enable http://sharer.local' above to remove the port number)" if self.port80_error == "permission" and self.server_port != 80 and platform.system().lower() in ("linux", "darwin") else ""
                self.status_var.set(f"Offline / Same Wi-Fi sharing is active ({shown}). Share the link or QR code{extra}.")
            else:
                self.status_var.set("⚠ No Wi-Fi or LAN connection detected (showing 127.0.0.1 only). Connect to Wi-Fi or turn on a hotspot so other devices can reach this folder.")

    def _update_local_links_ui(self, lan_enabled: bool) -> list[str]:
        if self.mdns:
            self.mdns.stop()
            self.mdns = None
        ips = local_ips()
        primary_ip = ips[0] if ips else "127.0.0.1"
        effective_port = 80 if (self.server_port == 80 or (self.port80_forward_port and self.port80_forward_port == self.server_port)) else self.server_port
        port_suffix = "" if effective_port == 80 else f":{effective_port}"
        if self.server:
            self.server.public_port = effective_port  # type: ignore[attr-defined]
        lan_url = f"http://{primary_ip}{port_suffix}/"
        extra_urls = [f"http://{ip}{port_suffix}/" for ip in ips[1:3]]
        self.lan_url = lan_url if lan_enabled else ""
        self.mdns_url = ""
        if lan_enabled and ips:
            mdns = MdnsResponder("sharer.local")
            if mdns.start(ips, http_port=effective_port):
                self.mdns = mdns
                self.mdns_url = f"http://sharer.local{port_suffix}/"
        if lan_enabled:
            ip_list = "  ·  ".join([lan_url] + extra_urls)
            if self.public_var.get() and self.cloudflared_path:
                parts = ([self.mdns_url] if self.mdns_url else []) + [lan_url] + extra_urls
                self.local_url_var.set("Same Wi-Fi / Hotspot: " + "  ·  ".join(parts))
            else:
                self.url_var.set(self.mdns_url or lan_url)
                if self.mdns_url:
                    self.local_url_var.set(f"Direct Wi-Fi IP (works on every phone): {ip_list}")
                else:
                    self.local_url_var.set(f"Direct Wi-Fi IP: {ip_list}")
        else:
            self.local_url_var.set("")
        if self.port80_button is not None:
            show_btn = (
                lan_enabled
                and effective_port != 80
                and self.port80_error == "permission"
                and platform.system().lower() in ("linux", "darwin")
            )
            if show_btn and self.local_url_label is not None:
                self.port80_button.config(
                    state="normal",
                    text=f"Remove :{effective_port} port (enable http://sharer.local)",
                )
                if not self.port80_button.winfo_ismapped():
                    self.port80_button.pack(anchor="w", pady=(6, 0), after=self.local_url_label)
            elif self.port80_button.winfo_ismapped():
                self.port80_button.pack_forget()
        return ips

    def enable_port80(self):
        if not self.server:
            return
        plan, manual = port80_setup_plan(self.server_port or 8080, local_ip(), gui=True)
        if not plan:
            messagebox.showinfo("Manual step needed", manual)
            return
        if self.port80_button is not None:
            self.port80_button.config(state="disabled")
        self.progress.start(12)
        self.status_var.set("Waiting for OS permission to enable http://sharer.local without a port number…")

        def worker():
            try:
                proc = subprocess.run(plan, capture_output=True, text=True, timeout=120)
                self.ui(self._on_port80_setup_done, proc.returncode, (proc.stderr or proc.stdout or "").strip(), manual)
            except (OSError, subprocess.SubprocessError) as exc:
                self.ui(self._on_port80_setup_done, 1, str(exc), manual)

        threading.Thread(target=worker, daemon=True).start()

    def _on_port80_setup_done(self, returncode: int, err_text: str, manual: str):
        if not self.server:
            self.progress.stop()
            return
        self.progress.stop()
        if returncode != 0:
            if self.port80_button is not None:
                self.port80_button.config(state="normal")
            lowered = err_text.lower()
            cancelled = returncode in (126, 127) or "dismissed" in lowered or "canceled" in lowered or "cancelled" in lowered or "user canceled" in lowered
            self.status_var.set(f"Port-free setup cancelled; sharing continues at http://sharer.local:{self.server_port}/")
            if not cancelled:
                messagebox.showerror("Could not enable port 80", f"{err_text or 'The system command did not finish.'}\n\n{manual}")
            return
        if platform.system().lower() == "darwin":
            self.port80_forward_port = self.server_port
            self.port80_error = ""
            self._update_local_links_ui(True)
            self.status_var.set("Port-free sharing enabled! Phones on the same Wi-Fi can open http://sharer.local")
            return
        if self._rebind_local_port(80):
            self.port80_error = ""
            self._update_local_links_ui(True)
            self.status_var.set("Port-free sharing enabled! Phones on the same Wi-Fi can open http://sharer.local")
        else:
            if self.port80_button is not None:
                self.port80_button.config(state="normal")
            messagebox.showerror(
                "Port 80 is busy",
                f"Permission was updated, but port 80 is currently held by another program.\n\nKeep sharing at http://sharer.local:{self.server_port}/ or stop the other web server and restart sharing.",
            )

    def _rebind_local_port(self, new_port: int) -> bool:
        if not self.server or not self.share_state:
            return False
        if self.server_port == new_port:
            return True
        old_server = self.server
        try:
            new_server = ReusableServer((self.bind_host, new_port), FolderHandler)
        except OSError:
            return False
        new_server.share_state = self.share_state  # type: ignore[attr-defined]
        new_server.public_port = new_port  # type: ignore[attr-defined]
        self.server = new_server
        self.server_port = new_port
        self.thread = threading.Thread(target=new_server.serve_forever, daemon=True)
        self.thread.start()
        try:
            old_server.shutdown()
            old_server.server_close()
        except OSError:
            pass
        if self.public_var.get() and self.cloudflared_path:
            self._start_tunnel(new_port, self.cloudflared_path)
        return True

    def stop(self):
        self.tunnel_generation += 1  # cancels pending reconnects and timeouts
        if self.mdns:
            self.mdns.stop()
            self.mdns = None
        if self.tunnel_process:
            try:
                self.tunnel_process.terminate()
                self.tunnel_process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self.tunnel_process.kill()
                except OSError:
                    pass
            self.tunnel_process = None
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        self.share_state = None
        self._stop_device_polling()
        if hasattr(self, "devices_button"):
            self.devices_button.config(state="disabled", text="Connected devices (0)")
        self._close_devices()
        self.url_var.set("Server is stopped")
        self.local_url_var.set("")
        self.public_url = ""
        self.lan_url = ""
        self.mdns_url = ""
        self.port80_error = ""
        self.port80_forward_port = 0
        if self.port80_button is not None and self.port80_button.winfo_ismapped():
            self.port80_button.pack_forget()
        self.password_label.config(text="Password is hidden")
        self.qr_button.config(state="disabled")
        self.open_browser_button.config(state="disabled")
        self.new_link_button.config(state="disabled")
        self.apply_pw_button.config(state="disabled")
        self.progress.stop()
        self.status_var.set("Sharing has stopped. Your folder is no longer available over the network.")
        self.choose_button.config(state="normal")
        self.start_button.config(state="normal" if self.folder else "disabled")
        self.stop_button.config(state="disabled")
        self._on_password_edit()
        if self.pending_release:
            self._show_update_banner(self.pending_release, show_popup=True)

    def close(self):
        if getattr(self, "_pump_job", None) is not None:
            try:
                self.window.after_cancel(self._pump_job)
            except tk.TclError:
                pass
            self._pump_job = None
        self.stop()
        self.window.destroy()

    def show_qr(self):
        link = self._share_link()
        if not link:
            messagebox.showinfo("QR code not ready", "Start sharing and wait until a sharing link appears.")
            return
        qr_target = self.public_url or self.lan_url or link
        include = bool(self.qr_password_var.get())
        if include and not messagebox.askyesno("Include the password?", "Anyone who scans this QR code gets the link AND the password.\n\nOnly continue if you are showing it in person to someone you trust.", default="no"):
            return
        self._qr_has_password = include
        self._qr_link_shown = qr_target
        self.qr_button.config(state="disabled")
        self.status_var.set("Preparing the QR code…")
        threading.Thread(target=self._qr_worker, args=(include, qr_target, self.password), daemon=True).start()

    def _qr_worker(self, include_password: bool, url: str, password: str):
        try:
            payload = f"{url}\nPassword: {password}" if include_password else url
            image_path = make_qr_image(payload, CLOUDFLARED_DIR / "folder-share-qr.png")
            self.ui(self._display_qr, image_path, payload)
        except Exception as exc:
            self.ui(self._qr_failed, str(exc))

    def _qr_failed(self, details: str):
        self.qr_button.config(state="normal")
        self.status_var.set("The QR code could not be created.")
        messagebox.showerror("Could not create QR code", "The QR setup could not finish.\n\n" + details)

    def _display_qr(self, image_path: Path, payload: str = ""):
        image = None
        try:
            image = tk.PhotoImage(file=str(image_path))
        except Exception:
            try:
                ppm_path = image_path.with_suffix(".ppm")
                matrix = _QrEncoder.encode(payload or self._share_link())
                _write_qr_ppm(matrix, ppm_path, scale=6, border=4)
                image = tk.PhotoImage(file=str(ppm_path))
            except Exception as exc:
                self._qr_failed(str(exc))
                return
        self.qr_button.config(state="normal")
        self.status_var.set("QR code ready. Only show it to someone you trust.")
        qr_window = tk.Toplevel(self.window)
        qr_window.title("Scan to receive sharing details")
        qr_window.transient(self.window)
        ttk.Label(qr_window, text=("Scan this only with someone you trust.\nIt contains the link and the password." if getattr(self, "_qr_has_password", False) else "Scan this to open the link.\nThe password is not included."), justify="center").pack(padx=18, pady=(18, 8))
        label = ttk.Label(qr_window, image=image)
        label.image = image
        label.pack(padx=18, pady=8)
        link_shown = getattr(self, "_qr_link_shown", self._share_link())
        caption = link_shown
        if not self.public_url and self.mdns_url and link_shown != self.mdns_url:
            caption = f"QR uses direct Wi-Fi IP (works on every phone): {link_shown}\nEasy link to type on same Wi-Fi: {self.mdns_url}"
        ttk.Label(qr_window, text=caption, wraplength=440, justify="center").pack(padx=18, pady=(0, 8))
        btn_row = ttk.Frame(qr_window)
        btn_row.pack(pady=(0, 16))
        ttk.Button(btn_row, text="Copy link", command=lambda: self._copy(link_shown, "Link copied.")).pack(side="left", padx=(0, 8))
        def save_qr():
            dest = filedialog.asksaveasfilename(parent=qr_window, title="Save QR image", defaultextension=".png", initialfile="folder-share-qr.png", filetypes=[("PNG image", "*.png")])
            if dest:
                try:
                    _safe_copy_file(image_path, Path(dest))
                except OSError as exc:
                    messagebox.showerror("Could not save QR image", str(exc), parent=qr_window)
        ttk.Button(btn_row, text="Save PNG…", command=save_qr).pack(side="left")

    def _start_tunnel(self, port: int, cloudflared_path: str | None):
        self.tunnel_generation += 1
        generation = self.tunnel_generation
        self.public_url = ""
        self.tunnel_logs = []
        self.qr_button.config(state="normal" if self.local_url_var.get() else "disabled")
        old = self.tunnel_process
        if old and old.poll() is None:
            try:
                old.terminate()
            except OSError:
                pass
        try:
            tunnel_kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1}
            if os.name == "nt":
                tunnel_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            self.tunnel_process = subprocess.Popen([cloudflared_path or "cloudflared", "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"], **tunnel_kwargs)
        except OSError as exc:
            self._handle_tunnel_failure(f"Could not launch cloudflared: {exc}")
            return
        self.progress.start(12)
        threading.Thread(target=self._read_tunnel_output, args=(self.tunnel_process, generation), daemon=True).start()
        self.window.after(60000, self._tunnel_timeout, generation)

    def _read_tunnel_output(self, process, generation: int):
        announced = False
        candidate_url = ""
        registered = False
        try:
            for line in process.stdout:  # keep draining for the whole life of the process so its pipe never fills up
                clean = line.strip()
                if clean:
                    self.tunnel_logs.append(clean)
                    if len(self.tunnel_logs) > 25:
                        self.tunnel_logs.pop(0)
                if not candidate_url:
                    # cloudflared prints a Cloudflare terms URL before the real
                    # tunnel URL. Only accept the generated Quick Tunnel hostname.
                    match = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com(?:/[^\s]*)?", line)
                    if match:
                        candidate_url = match.group(0).rstrip(".,)") + "/"
                        self.ui(self._tunnel_registering, process, candidate_url)
                if candidate_url and not registered and "Registered tunnel connection" in line:
                    registered = True
                    announced = True
                    threading.Thread(target=self._wait_for_tunnel_dns, args=(process, generation, candidate_url), daemon=True).start()
        except (OSError, ValueError):
            pass
        if candidate_url and not registered and process.poll() is None:
            announced = True
            self.ui(self._tunnel_ready, process, candidate_url)
        self.ui(self._tunnel_ended, process, announced)

    def _tunnel_registering(self, process, url: str):
        if self.server and process is self.tunnel_process:
            self.url_var.set("Finishing Cloudflare edge setup…")
            self.status_var.set(f"Tunnel reserved ({url}) — waiting for DNS propagation so the link works immediately…")

    def _wait_for_tunnel_dns(self, process, generation: int, url: str):
        host = urlparse(url).hostname or ""
        # Give Cloudflare a few seconds before polling so DoH caches don't hold negative TTLs.
        for _ in range(5):
            if not self.server or generation != self.tunnel_generation or process.poll() is not None:
                return
            time.sleep(1.0)
        deadline = time.monotonic() + 35.0
        while time.monotonic() < deadline:
            if not self.server or generation != self.tunnel_generation or process.poll() is not None:
                return
            if host and _tunnel_dns_ready(host):
                time.sleep(0.8)
                break
            time.sleep(2.0)
        if self.server and generation == self.tunnel_generation and process.poll() is None:
            self.ui(self._tunnel_ready, process, url)

    def _tunnel_ready(self, process, url: str):
        if self.server and process is self.tunnel_process:
            reconnected = self.tunnel_retry_count > 0
            self.tunnel_retry_count = 0
            self.public_url = url
            self.url_var.set(url)
            self.qr_button.config(state="normal")
            self.progress.stop()
            self.status_var.set(("⚠ Tunnel recovered with a new link — share the updated link. " if reconnected else "") + "Encrypted internet sharing is active.")

    def _tunnel_ended(self, process, announced: bool):
        if not self.server or process is not self.tunnel_process:
            return  # stopped on purpose, or already replaced
        meaningful = [line for line in self.tunnel_logs if "ICMP proxy" not in line]
        detail = meaningful[-1] if meaningful else (self.tunnel_logs[-1] if self.tunnel_logs else "tunnel process exited unexpectedly")
        if announced:
            self._handle_tunnel_failure(f"The active tunnel disconnected ({detail}).")
        else:
            self._handle_tunnel_failure(f"Tunnel startup failed ({detail}).")

    def _tunnel_timeout(self, generation: int):
        if self.server and generation == self.tunnel_generation and not self.public_url and self.tunnel_process:
            try:
                self.tunnel_process.terminate()
            except OSError:
                pass
            self._handle_tunnel_failure("Tunnel timed out after 60 seconds.")

    def _handle_tunnel_failure(self, reason: str):
        if not self.server:
            return
        self.public_url = ""
        self.qr_button.config(state="normal" if self.local_url_var.get() else "disabled")
        _safe_print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Tunnel error: {reason}", file=sys.stderr)
        delays = (0, 2, 5, 10, 15)
        if self.tunnel_retry_count < len(delays):
            delay = delays[self.tunnel_retry_count]
            self.tunnel_retry_count += 1
            self.url_var.set("⚠ Tunnel interrupted — creating a new link…")
            when = "immediately" if delay == 0 else f"in {delay}s"
            self.status_var.set(f"{reason} Making a new tunnel {when} (attempt {self.tunnel_retry_count} of {len(delays)})…")
            self.progress.start(12)
            self.window.after(max(150, delay * 1000), self._reconnect_tunnel, self.tunnel_generation)
            return
        self.progress.stop()
        self.url_var.set("⚠ Internet tunnel unavailable — press New link to retry")
        self.status_var.set(f"Tunnel failed after {len(delays)} attempts: {reason}")
        lan_hint = "\n\nLocal same-Wi-Fi sharing is still active." if self.local_url_var.get() else "\n\nYou can press 'New link' to try again or enable same-Wi-Fi sharing."
        messagebox.showwarning(
            "Internet link interrupted",
            f"The encrypted internet tunnel could not stay connected.\n\nReason: {reason}{lan_hint}",
        )

    def _reconnect_tunnel(self, generation: int):
        if self.server and generation == self.tunnel_generation:
            self._start_tunnel(self.server_port, self.cloudflared_path)


def _handle_cli_flags() -> bool:
    """Handle non-GUI CLI flags. Returns True if the process should exit now."""
    args = sys.argv[1:]
    if "-h" in args or "--help" in args:
        _safe_print(
            f"{APP_TITLE} v{APP_VERSION}\n\n"
            "Usage: sharer.py [options]\n"
            "  --foreground, --no-detach  Keep running attached to this terminal\n"
            "  --install                  Install the 'sharer' terminal command\n"
            "  --uninstall                Remove the 'sharer' command and any old desktop entry\n"
            "  --enable-port80            Allow port 80 so sharer.local works without :8080\n"
            "  -v, --version              Show version and exit\n"
            "  -h, --help                 Show this help message and exit"
        )
        return True
    if "-v" in args or "--version" in args:
        _safe_print(f"{APP_TITLE} {APP_VERSION}")
        return True
    if "--install" in args:
        path = install_sharer_command()
        _safe_print(f"Installed '{LAUNCH_COMMAND}' launcher: {path}")
        return True
    if "--uninstall" in args:
        uninstall_sharer_command()
        _safe_print(f"Removed '{LAUNCH_COMMAND}' launcher and desktop shortcut.")
        return True
    if "--enable-port80" in args:
        plan, manual = port80_setup_plan(8080, local_ip(), gui=False)
        if not plan:
            _safe_print(manual)
            return True
        res = subprocess.run(plan)
        if res.returncode == 0:
            _safe_print("Port 80 enabled. You can now use http://sharer.local without a port number.")
        else:
            _safe_print(manual)
        return True
    return False


def _enable_windows_dpi_awareness() -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                import ctypes
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


if __name__ == "__main__":
    if _handle_cli_flags():
        raise SystemExit(0)
    detach_from_terminal()
    if startup_update_guard():
        restart_app()  # the new version failed to start, so the previous one was restored
    if tk is None:
        _safe_print("The graphical interface needs Python Tkinter, but it is not installed.")
        _, instructions = _tkinter_install_plan()
        _safe_print(instructions)
        _show_missing_tk_alert(f"The graphical interface needs Python Tkinter.\n\n{instructions}")
        sys.exit(1)
    _ensure_gui_session()
    _enable_windows_dpi_awareness()
    root = tk.Tk(className="FriendlyFolderShare")
    App(root)
    root.mainloop()
