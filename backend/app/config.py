from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import sys
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Корень проекта (twitch-clipper/) вычисляется относительно backend/app/config.py
PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _resolve_env_file() -> str | None:
    for candidate in (PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"):
        if candidate.exists():
            return str(candidate)
    return None


class Settings(BaseSettings):
    """Глобальная конфигурация запуска и дефолтные параметры приложения."""

    model_config = SettingsConfigDict(
        env_file=_resolve_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"

    database_url: str = f"sqlite+aiosqlite:///{(PROJECT_ROOT / 'data' / 'db' / 'clipper.db').as_posix()}"
    storage_dir: str = str(PROJECT_ROOT / "data" / "storage")
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"

    # Начальные значения API-ключей (переопределяются в БД через вкладку «Настройки»)
    twitch_client_id: str = ""
    twitch_client_secret: str = ""

    llm_provider: str = "openai"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_base_url: str = ""

    whisper_model: str = "small"
    whisper_device: str = "auto"
    whisper_compute_type: str = "auto"

    default_min_ai_score: int = Field(default=65, ge=0, le=100)
    default_min_clip_duration_sec: int = Field(default=20, ge=5, le=120)
    default_max_clip_duration_sec: int = Field(default=90, ge=15, le=300)
    default_ring_buffer_minutes: int = Field(default=15, ge=3, le=60)
    default_storage_limit_gb: float = Field(default=20.0, ge=1.0, le=2000.0)
    default_auto_cleanup_days: int = Field(default=14, ge=1, le=365)

    # Параметры воркеров и FFmpeg/бинарников
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    streamlink_bin: str = str(
        Path(sys.executable).resolve().parent / "streamlink.exe"
        if (Path(sys.executable).resolve().parent / "streamlink.exe").exists()
        else "streamlink"
    )
    ytdlp_bin: str = str(
        Path(sys.executable).resolve().parent / "yt-dlp.exe"
        if (Path(sys.executable).resolve().parent / "yt-dlp.exe").exists()
        else "yt-dlp"
    )
    max_concurrent_vod_jobs: int = Field(default=2, ge=1, le=8)
    max_concurrent_render_jobs: int = Field(default=2, ge=1, le=8)

    @property
    def storage_path(self) -> Path:
        raw = Path(self.storage_dir)
        if not raw.is_absolute():
            raw = (PROJECT_ROOT / raw).resolve()
        return raw

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
