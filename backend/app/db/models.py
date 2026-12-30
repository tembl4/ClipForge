from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class JobType(str, enum.Enum):
    live_monitor = "live_monitor"
    vod_analysis = "vod_analysis"
    clip_rerender = "clip_rerender"
    vertical_export = "vertical_export"


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class LiveSessionStatus(str, enum.Enum):
    starting = "starting"
    capturing = "capturing"
    reconnecting = "reconnecting"
    stopped = "stopped"
    error = "error"


class ClipSourceType(str, enum.Enum):
    LIVE = "LIVE"
    VOD = "VOD"


class ClipCategory(str, enum.Enum):
    debate = "debate"
    situation = "situation"
    humor = "humor"
    highlight = "highlight"


CATEGORY_LABELS: dict[str, str] = {
    ClipCategory.debate.value: "Спор / Дебаты",
    ClipCategory.situation.value: "Интересная ситуация",
    ClipCategory.humor.value: "Юмор / Рофл",
    ClipCategory.highlight.value: "Хайлайт / Эмоции",
}


class ClipStatus(str, enum.Enum):
    new = "new"
    favorite = "favorite"
    archived = "archived"


class LLMProvider(str, enum.Enum):
    openai = "openai"
    gemini = "gemini"
    anthropic = "anthropic"
    ollama = "ollama"


class Streamer(Base):
    """Отслеживаемый Twitch-канал."""

    __tablename__ = "streamers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    login: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    twitch_user_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    profile_image_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    channel_url: Mapped[str] = mapped_column(String(256), nullable=False)

    auto_monitor: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    current_stream_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    current_title: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    current_game: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    viewer_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stream_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    vods: Mapped[list["VodRecord"]] = relationship(
        back_populates="streamer", cascade="all, delete-orphan"
    )
    live_sessions: Mapped[list["LiveSession"]] = relationship(
        back_populates="streamer", cascade="all, delete-orphan"
    )
    jobs: Mapped[list["AnalysisJob"]] = relationship(
        back_populates="streamer", cascade="all, delete-orphan"
    )
    clips: Mapped[list["Clip"]] = relationship(back_populates="streamer")


class VodRecord(Base):
    """Запись прошедшей трансляции (VOD) Twitch."""

    __tablename__ = "vods"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    streamer_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("streamers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    twitch_vod_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, index=True, nullable=True)
    url: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False, default="Twitch VOD")
    streamer_login: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    thumbnail_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    view_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    streamer: Mapped[Optional["Streamer"]] = relationship(back_populates="vods")
    jobs: Mapped[list["AnalysisJob"]] = relationship(back_populates="vod")


class LiveSession(Base):
    """Активная или завершенная сессия Live-буферизации и мониторинга чата."""

    __tablename__ = "live_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    streamer_id: Mapped[int] = mapped_column(
        ForeignKey("streamers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    twitch_stream_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[LiveSessionStatus] = mapped_column(
        SAEnum(LiveSessionStatus, native_enum=False),
        default=LiveSessionStatus.starting,
        nullable=False,
        index=True,
    )
    buffer_dir: Mapped[str] = mapped_column(String(512), nullable=False)
    buffer_segments_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    buffer_duration_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    buffer_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    chat_connected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    chat_msg_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    last_analysis_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    clips_created: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    streamer: Mapped["Streamer"] = relationship(back_populates="live_sessions")


class AnalysisJob(Base):
    """Персистентная фоновая задача (анализ VOD, Live, подрезка, 9:16 рендер)."""

    __tablename__ = "analysis_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    job_type: Mapped[JobType] = mapped_column(
        SAEnum(JobType, native_enum=False), nullable=False, index=True
    )
    status: Mapped[JobStatus] = mapped_column(
        SAEnum(JobStatus, native_enum=False),
        default=JobStatus.queued,
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    streamer_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("streamers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    vod_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("vods.id", ondelete="SET NULL"), nullable=True, index=True
    )
    clip_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("clips.id", ondelete="SET NULL"), nullable=True, index=True
    )

    source_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    stage: Mapped[str] = mapped_column(String(64), default="queued", nullable=False)
    progress: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    range_start_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    range_end_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    clips_found: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    worker_heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    streamer: Mapped[Optional["Streamer"]] = relationship(back_populates="jobs")
    vod: Mapped[Optional["VodRecord"]] = relationship(back_populates="jobs")


class Clip(Base):
    """Готовая нарезка, сохраненная во внутреннем управляемом хранилище."""

    __tablename__ = "clips"
    __table_args__ = (
        Index("ix_clips_score", "ai_score"),
        Index("ix_clips_created_at", "created_at"),
        Index("ix_clips_status_category", "status", "category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    streamer_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("streamers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    streamer_login: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    streamer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    job_id: Mapped[Optional[str]] = mapped_column(String(36), index=True, nullable=True)

    source_type: Mapped[ClipSourceType] = mapped_column(
        SAEnum(ClipSourceType, native_enum=False), nullable=False, index=True
    )
    source_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    source_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)

    title: Mapped[str] = mapped_column(String(256), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[ClipCategory] = mapped_column(
        SAEnum(ClipCategory, native_enum=False),
        default=ClipCategory.highlight,
        nullable=False,
        index=True,
    )

    ai_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    llm_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chat_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    audio_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    peak_chat_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    peak_audio_rms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    transcript_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    words_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)

    source_start_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    source_end_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    trim_start_offset: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    trim_end_offset: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    width: Mapped[int] = mapped_column(Integer, default=1920, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=1080, nullable=False)

    # Относительные пути внутри STORAGE_DIR (никогда не в Загрузки пользователя)
    file_rel_path: Mapped[str] = mapped_column(String(512), nullable=False)
    thumbnail_rel_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    vertical_rel_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)

    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    vertical_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    has_subtitles_vertical: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    status: Mapped[ClipStatus] = mapped_column(
        SAEnum(ClipStatus, native_enum=False),
        default=ClipStatus.new,
        nullable=False,
        index=True,
    )
    downloaded_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    streamer: Mapped[Optional["Streamer"]] = relationship(back_populates="clips")


class AppSettings(Base):
    """Персистентные настройки приложения, редактируемые из UI."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)

    twitch_client_id: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    twitch_client_secret: Mapped[str] = mapped_column(String(256), default="", nullable=False)

    llm_provider: Mapped[LLMProvider] = mapped_column(
        SAEnum(LLMProvider, native_enum=False), default=LLMProvider.openai, nullable=False
    )
    llm_api_key: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    llm_model: Mapped[str] = mapped_column(String(128), default="gpt-4o-mini", nullable=False)
    llm_base_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)

    whisper_model: Mapped[str] = mapped_column(String(64), default="small", nullable=False)
    whisper_device: Mapped[str] = mapped_column(String(32), default="auto", nullable=False)

    min_ai_score: Mapped[int] = mapped_column(Integer, default=65, nullable=False)
    preferred_categories_json: Mapped[list[str]] = mapped_column(
        JSON,
        default=lambda: ["debate", "situation", "humor", "highlight"],
        nullable=False,
    )
    category_weights_json: Mapped[dict[str, float]] = mapped_column(
        JSON,
        default=lambda: {
            "debate": 1.15,
            "situation": 1.10,
            "humor": 1.0,
            "highlight": 1.0,
        },
        nullable=False,
    )

    min_clip_duration_sec: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    max_clip_duration_sec: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    context_pre_roll_sec: Mapped[float] = mapped_column(Float, default=4.0, nullable=False)

    ring_buffer_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    live_poll_interval_sec: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    storage_limit_gb: Mapped[float] = mapped_column(Float, default=20.0, nullable=False)
    auto_cleanup_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)
    auto_cleanup_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
