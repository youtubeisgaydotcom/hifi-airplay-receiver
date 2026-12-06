"""Launch the Hi-Fi AirPlay Receiver backend, desktop UI window, and Windows system tray icon."""

from __future__ import annotations

import argparse
import logging
import multiprocessing
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

import uvicorn

from backend.server import create_app

DEFAULT_PORT = 8765


def _find_free_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]


def _find_app_browser() -> Optional[str]:
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    return next((c for c in candidates if c and os.path.exists(c)), None)


def _open_window(url: str) -> None:
    browser = _find_app_browser()
    if browser:
        subprocess.Popen([browser, f"--app={url}", "--window-size=1180,760"])
    else:
        webbrowser.open(url)


def _wait_and_open(url: str) -> None:
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=0.5):
                break
        except Exception:
            time.sleep(0.2)
    _open_window(url)


def _build_tray_icon_image(streaming: bool = False):
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark chassis circle with subtle metallic rim
    draw.ellipse((2, 2, size - 3, size - 3), fill=(26, 28, 32, 255), outline=(95, 100, 108, 255), width=3)

    # AirPlay / Hi-Fi speaker arc
    accent = (77, 255, 166, 255) if streaming else (255, 181, 71, 255)
    draw.arc((12, 12, size - 13, size - 13), start=210, end=330, fill=accent, width=4)
    draw.arc((20, 20, size - 21, size - 21), start=210, end=330, fill=accent, width=4)

    # Center status LED / speaker cone
    draw.ellipse((26, 28, 38, 40), fill=accent)
    draw.polygon([(32, 38), (22, 50), (42, 50)], fill=(201, 204, 209, 255))
    return img


def _run_with_tray(server: uvicorn.Server, app, url: str, open_window: bool) -> None:
    import pystray

    server_thread = threading.Thread(target=server.run, name="UvicornServer", daemon=True)
    server_thread.start()

    if open_window:
        threading.Thread(target=_wait_and_open, args=(url,), daemon=True).start()

    def status_label(_item) -> str:
        st = app.state.streamer.get_status()
        if st["state"] == "STREAMING":
            return f"Streaming → {st.get('target_name') or 'Speaker'}"
        return f"Status: {st['state'].title()}"

    def on_open(icon, _item=None) -> None:
        _open_window(url)

    def on_disconnect(icon, _item) -> None:
        try:
            req = urllib.request.Request(f"{url}/api/disconnect", method="POST")
            urllib.request.urlopen(req, timeout=2.0)
        except Exception:
            pass

    def on_quit(icon, _item) -> None:
        server.should_exit = True
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open Receiver UI", on_open, default=True),
        pystray.MenuItem(status_label, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Disconnect Speaker", on_disconnect),
        pystray.MenuItem("Quit", on_quit),
    )
    tray = pystray.Icon("hf-ap1", _build_tray_icon_image(False), "HF-AP1 AirPlay Receiver", menu)

    stop_watcher = threading.Event()

    def _sync_icon() -> None:
        last_streaming = None
        while not stop_watcher.is_set():
            st = app.state.streamer.get_status()
            is_streaming = st["state"] == "STREAMING"
            if is_streaming != last_streaming:
                tray.icon = _build_tray_icon_image(is_streaming)
                tray.title = (
                    f"HF-AP1 — Streaming to {st.get('target_name') or 'Speaker'}"
                    if is_streaming
                    else "HF-AP1 AirPlay Receiver (Standby)"
                )
                last_streaming = is_streaming
            stop_watcher.wait(1.0)

    threading.Thread(target=_sync_icon, daemon=True).start()
    try:
        tray.run()
    finally:
        stop_watcher.set()
        server.should_exit = True
        server_thread.join(timeout=3.0)


def _ensure_stdio() -> None:
    """When launched via pythonw.exe from Explorer, stdout/stderr are None and crash uvicorn."""
    if sys.stdout is None or sys.stderr is None:
        log_dir = Path.home() / ".hifi-airplay-receiver"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = open(log_dir / "receiver.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


def _check_existing_instance() -> Optional[str]:
    inst_file = Path.home() / ".hifi-airplay-receiver" / "instance.url"
    if not inst_file.exists():
        return None
    try:
        url = inst_file.read_text(encoding="utf-8").strip()
        if url:
            with urllib.request.urlopen(f"{url}/api/health", timeout=0.5):
                return url
    except Exception:
        pass
    return None


def _write_instance_url(url: str) -> Path:
    inst_dir = Path.home() / ".hifi-airplay-receiver"
    inst_dir.mkdir(parents=True, exist_ok=True)
    inst_file = inst_dir / "instance.url"
    inst_file.write_text(url, encoding="utf-8")
    return inst_file


def main() -> None:
    multiprocessing.freeze_support()
    _ensure_stdio()
    parser = argparse.ArgumentParser(description="Hi-Fi AirPlay Receiver")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-window", action="store_true", help="Don't open the UI window")
    parser.add_argument("--no-tray", action="store_true", help="Run without system tray icon")
    args = parser.parse_args()

    if args.port == DEFAULT_PORT and not args.no_tray:
        existing = _check_existing_instance()
        if existing:
            if not args.no_window:
                _open_window(existing)
            return

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    print(f"Hi-Fi AirPlay Receiver running at {url}")

    inst_file = _write_instance_url(url) if args.port == DEFAULT_PORT else None

    app = create_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
    server = uvicorn.Server(config)

    try:
        if args.no_tray:
            if not args.no_window:
                threading.Thread(target=_wait_and_open, args=(url,), daemon=True).start()
            server.run()
        else:
            _run_with_tray(server, app, url, open_window=not args.no_window)
    finally:
        if inst_file and inst_file.exists():
            try:
                inst_file.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()
