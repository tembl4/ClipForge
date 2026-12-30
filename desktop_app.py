from __future__ import annotations

import ctypes
import json
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

if getattr(sys, "frozen", False):
    MEIPASS_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    ROOT_DIR = MEIPASS_DIR
    os.environ["PATH"] = f"{MEIPASS_DIR}{os.pathsep}{os.environ.get('PATH', '')}"
    app_data_root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ClipForge" / "data"
    (app_data_root / "db").mkdir(parents=True, exist_ok=True)
    (app_data_root / "storage").mkdir(parents=True, exist_ok=True)
    os.environ.setdefault(
        "DATABASE_URL",
        f"sqlite+aiosqlite:///{(app_data_root / 'db' / 'clipper.db').as_posix()}",
    )
    os.environ.setdefault("STORAGE_DIR", str(app_data_root / "storage"))
else:
    ROOT_DIR = Path(__file__).resolve().parent
    BACKEND_DIR = ROOT_DIR / "backend"
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    os.chdir(BACKEND_DIR)

import uvicorn
import webview


class DesktopBridge:
    """Нативные диалоги «Сохранить как...» для скачивания клипов в окне ClipForge.exe."""

    def __init__(self, port: int) -> None:
        self._base_url = f"http://127.0.0.1:{port}"
        self.window: webview.Window | None = None

    def _ask_save_path(self, default_name: str, file_types: tuple[str, ...]) -> str | None:
        if not self.window:
            return None
        result = self.window.create_file_dialog(
            webview.SAVE_DIALOG,
            save_filename=default_name,
            file_types=file_types,
        )
        if not result:
            return None
        if isinstance(result, (list, tuple)):
            return str(result[0]) if result else None
        return str(result)

    def save_clip_as(self, clip_id: str, variant: str = "horizontal", default_name: str = "clip.mp4") -> dict[str, object]:
        target = self._ask_save_path(default_name, ("MP4 Video (*.mp4)", "All files (*.*)"))
        if not target:
            return {"saved": False, "cancelled": True}

        url = f"{self._base_url}/api/clips/{clip_id}/download?variant={variant}"
        with urllib.request.urlopen(url, timeout=120) as resp, open(target, "wb") as out:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                out.write(chunk)
        return {"saved": True, "path": target}

    def save_batch_zip_as(self, clip_ids: list[str], variant: str = "horizontal") -> dict[str, object]:
        target = self._ask_save_path("twitch_clips_bundle.zip", ("ZIP Archive (*.zip)", "All files (*.*)"))
        if not target:
            return {"saved": False, "cancelled": True}

        body = json.dumps({"clip_ids": clip_ids, "variant": variant}).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url}/api/clips/download-batch",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=300) as resp, open(target, "wb") as out:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                out.write(chunk)
        return {"saved": True, "path": target}

    def save_merged_video_as(self, clip_ids: list[str]) -> dict[str, object]:
        target = self._ask_save_path("clipforge_full_video.mp4", ("MP4 Video (*.mp4)", "All files (*.*)"))
        if not target:
            return {"saved": False, "cancelled": True}

        body = json.dumps({"clip_ids": clip_ids, "mode": "download"}).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url}/api/clips/merge",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=600) as resp, open(target, "wb") as out:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                out.write(chunk)
        return {"saved": True, "path": target}


def _find_free_port(preferred: int = 8000) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(port: int, timeout_sec: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_sec
    url = f"http://127.0.0.1:{port}/api/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.2)


def main() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "clipforge.twitch.clipper.app"
            )
        except Exception:
            pass

    port = _find_free_port(8000)
    config = uvicorn.Config(
        "app.main:app",
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )
    server = uvicorn.Server(config)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_for_server(port)

    icon_path = ROOT_DIR / "app_icon.ico"
    bridge = DesktopBridge(port)
    win = webview.create_window(
        title="ClipForge — Twitch AI Clipper",
        url=f"http://127.0.0.1:{port}",
        width=1360,
        height=860,
        min_size=(1024, 680),
        background_color="#101219",
        js_api=bridge,
    )
    bridge.window = win
    webview.start(icon=str(icon_path) if icon_path.exists() else None)
    server.should_exit = True


if __name__ == "__main__":
    main()
