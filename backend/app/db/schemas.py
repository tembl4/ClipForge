from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.models import (
    CATEGORY_LABELS,
    ClipCategory,
    ClipSourceType,
    ClipStatus,
    JobStatus,
    JobType,
    LLMProvider,
    LiveSessionStatus,
)


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:2]}{'*' * min(12, len(value) - 6)}{value[-4:]}"


def is_masked_placeholder(value: Optional[str]) -> bool:
    return bool(value and "***" in value)


# === Streamers ===
class StreamerCreate(BaseModel):
    channel: str = Field(..., min_length=2, max_length=256, description="Ник или ссылка twitch.tv/...")
    auto_monitor: bool = True

    @field_validator("channel")
    @classmethod
    def normalize_channel(cls, v: str) -> str:
        return v.strip()


class StreamerUpdate(BaseModel):
    auto_monitor: Optional[bool] = None
    display_name: Optional[str] = Field(default=None, max_length=128)


class StreamerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    login: str
    display_name: str
    twitch_user_id: Optional[str] = None
    profile_image_url: Optional[str] = None
    channel_url: str
    auto_monitor: bool
    is_live: bool
    current_stream_id: Optional[str] = None
    current_title: Optional[str] = None
    current_game: Optional[str] = None
    viewer_count: int
    stream_started_at: Optional[datetime] = None
    last_checked_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


# === VOD ===
class VodOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: Optional[int] = None
    streamer_id: Optional[int] = None
    twitch_vod_id: Optional[str] = None
    url: str
    title: str
    streamer_login: str
    duration_seconds: float
    published_at: Optional[datetime] = None
    thumbnail_url: Optional[str] = None
    view_count: int = 0


class VodAnalyzeRequest(BaseModel):
    vod_url: str = Field(..., min_length=8, max_length=512)
    range_start_sec: Optional[float] = Field(default=None, ge=0.0)
    range_end_sec: Optional[float] = Field(default=None, ge=1.0)
    min_score_override: Optional[int] = Field(default=None, ge=0, le=100)
    streamer_login: Optional[str] = Field(default=None, max_length=64)

    @field_validator("range_end_sec")
    @classmethod
    def validate_range(cls, end: Optional[float], info) -> Optional[float]:
        start = info.data.get("range_start_sec")
        if end is not None and start is not None and end <= start:
            raise ValueError("Конец диапазона (range_end_sec) должен быть больше начала.")
        return end


# === Live Sessions & Jobs ===
class LiveSessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    streamer_id: int
    streamer_login: Optional[str] = None
    twitch_stream_id: Optional[str] = None
    status: LiveSessionStatus
    buffer_segments_count: int
    buffer_duration_sec: float
    buffer_size_bytes: int
    chat_connected: bool
    chat_msg_rate: float
    last_analysis_at: Optional[datetime] = None
    clips_created: int
    error_message: Optional[str] = None
    started_at: datetime
    updated_at: datetime
    ended_at: Optional[datetime] = None


class AnalysisJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_type: JobType
    status: JobStatus
    label: str
    streamer_id: Optional[int] = None
    vod_id: Optional[int] = None
    clip_id: Optional[str] = None
    source_url: Optional[str] = None
    stage: str
    progress: float
    range_start_sec: Optional[float] = None
    range_end_sec: Optional[float] = None
    clips_found: int
    error_message: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


# === Clips («Нарезки») ===
class ClipWordToken(BaseModel):
    word: str
    start: float
    end: float


class ClipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    streamer_id: Optional[int] = None
    streamer_login: str
    streamer_name: str
    job_id: Optional[str] = None
    source_type: ClipSourceType
    source_id: Optional[str] = None
    source_url: Optional[str] = None
    title: str
    reason: str
    category: ClipCategory
    category_label: str = ""
    ai_score: int
    llm_score: int
    chat_score: int
    audio_score: int
    peak_chat_rate: float
    peak_audio_rms: float
    transcript_excerpt: str
    words_json: list[dict[str, Any]] = Field(default_factory=list)
    source_start_sec: float
    source_end_sec: float
    trim_start_offset: float
    trim_end_offset: float
    duration_sec: float
    width: int
    height: int
    file_size_bytes: int
    vertical_size_bytes: int
    has_vertical: bool = False
    has_subtitles_vertical: bool
    status: ClipStatus
    downloaded_count: int
    stream_url: str = ""
    thumbnail_url: str = ""
    vertical_stream_url: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_orm_clip(cls, clip: Any) -> "ClipOut":
        has_vertical = bool(clip.vertical_rel_path)
        return cls(
            id=clip.id,
            streamer_id=clip.streamer_id,
            streamer_login=clip.streamer_login,
            streamer_name=clip.streamer_name,
            job_id=clip.job_id,
            source_type=clip.source_type,
            source_id=clip.source_id,
            source_url=clip.source_url,
            title=clip.title,
            reason=clip.reason,
            category=clip.category,
            category_label=CATEGORY_LABELS.get(clip.category.value, clip.category.value),
            ai_score=clip.ai_score or 0,
            llm_score=clip.llm_score or 0,
            chat_score=clip.chat_score or 0,
            audio_score=clip.audio_score or 0,
            peak_chat_rate=clip.peak_chat_rate or 0.0,
            peak_audio_rms=clip.peak_audio_rms or 0.0,
            transcript_excerpt=clip.transcript_excerpt or "",
            words_json=clip.words_json or [],
            source_start_sec=clip.source_start_sec or 0.0,
            source_end_sec=clip.source_end_sec or 0.0,
            trim_start_offset=clip.trim_start_offset or 0.0,
            trim_end_offset=clip.trim_end_offset or 0.0,
            duration_sec=clip.duration_sec or 0.0,
            width=clip.width or 1920,
            height=clip.height or 1080,
            file_size_bytes=clip.file_size_bytes or 0,
            vertical_size_bytes=clip.vertical_size_bytes or 0,
            has_vertical=has_vertical,
            has_subtitles_vertical=bool(clip.has_subtitles_vertical),
            status=clip.status,
            downloaded_count=clip.downloaded_count or 0,
            stream_url=f"/api/clips/{clip.id}/stream",
            thumbnail_url=f"/api/clips/{clip.id}/thumbnail" if clip.thumbnail_rel_path else "",
            vertical_stream_url=f"/api/clips/{clip.id}/stream?variant=vertical" if has_vertical else None,
            created_at=clip.created_at,
            updated_at=clip.updated_at or clip.created_at,
        )


class ClipListResponse(BaseModel):
    items: list[ClipOut]
    total: int
    limit: int
    offset: int


class ClipUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=256)
    status: Optional[ClipStatus] = None
    category: Optional[ClipCategory] = None


class ClipTrimRequest(BaseModel):
    start_sec: float = Field(..., ge=0.0)
    end_sec: float = Field(..., gt=0.0)

    @field_validator("end_sec")
    @classmethod
    def check_min_duration(cls, end_sec: float, info) -> float:
        start_sec = info.data.get("start_sec", 0.0)
        if end_sec - start_sec < 3.0:
            raise ValueError("Минимальная длина обрезанного клипа — 3 секунды.")
        return end_sec


class ClipVerticalRequest(BaseModel):
    burn_subtitles: bool = True
    crop_mode: str = Field(default="center_blur", pattern="^(center_crop|center_blur)$")


class ClipBatchDownloadRequest(BaseModel):
    clip_ids: list[str] = Field(..., min_length=1, max_length=100)
    variant: str = Field(default="horizontal", pattern="^(horizontal|vertical)$")


# === Settings & Storage ===
class AppSettingsOut(BaseModel):
    twitch_client_id: str
    twitch_client_secret_masked: str
    has_twitch_credentials: bool

    llm_provider: LLMProvider
    llm_api_key_masked: str
    has_llm_api_key: bool
    llm_model: str
    llm_base_url: str

    whisper_model: str
    whisper_device: str

    min_ai_score: int
    preferred_categories: list[str]
    category_weights: dict[str, float]
    min_clip_duration_sec: int
    max_clip_duration_sec: int
    context_pre_roll_sec: float
    ring_buffer_minutes: int
    live_poll_interval_sec: int
    storage_limit_gb: float
    auto_cleanup_days: int
    auto_cleanup_enabled: bool
    updated_at: datetime

    @classmethod
    def from_orm_settings(cls, row: Any) -> "AppSettingsOut":
        return cls(
            twitch_client_id=row.twitch_client_id,
            twitch_client_secret_masked=mask_secret(row.twitch_client_secret),
            has_twitch_credentials=bool(row.twitch_client_id and row.twitch_client_secret),
            llm_provider=row.llm_provider,
            llm_api_key_masked=mask_secret(row.llm_api_key),
            has_llm_api_key=bool(row.llm_api_key or row.llm_provider == LLMProvider.ollama),
            llm_model=row.llm_model,
            llm_base_url=row.llm_base_url,
            whisper_model=row.whisper_model,
            whisper_device=row.whisper_device,
            min_ai_score=row.min_ai_score,
            preferred_categories=row.preferred_categories_json or [],
            category_weights=row.category_weights_json or {},
            min_clip_duration_sec=row.min_clip_duration_sec,
            max_clip_duration_sec=row.max_clip_duration_sec,
            context_pre_roll_sec=row.context_pre_roll_sec,
            ring_buffer_minutes=row.ring_buffer_minutes,
            live_poll_interval_sec=row.live_poll_interval_sec,
            storage_limit_gb=row.storage_limit_gb,
            auto_cleanup_days=row.auto_cleanup_days,
            auto_cleanup_enabled=row.auto_cleanup_enabled,
            updated_at=row.updated_at,
        )


class AppSettingsUpdate(BaseModel):
    twitch_client_id: Optional[str] = None
    twitch_client_secret: Optional[str] = None
    llm_provider: Optional[LLMProvider] = None
    llm_api_key: Optional[str] = None
    llm_model: Optional[str] = None
    llm_base_url: Optional[str] = None
    whisper_model: Optional[str] = None
    whisper_device: Optional[str] = None
    min_ai_score: Optional[int] = Field(default=None, ge=0, le=100)
    preferred_categories: Optional[list[str]] = None
    category_weights: Optional[dict[str, float]] = None
    min_clip_duration_sec: Optional[int] = Field(default=None, ge=5, le=120)
    max_clip_duration_sec: Optional[int] = Field(default=None, ge=15, le=300)
    context_pre_roll_sec: Optional[float] = Field(default=None, ge=0.0, le=15.0)
    ring_buffer_minutes: Optional[int] = Field(default=None, ge=3, le=60)
    live_poll_interval_sec: Optional[int] = Field(default=None, ge=10, le=300)
    storage_limit_gb: Optional[float] = Field(default=None, ge=1.0, le=2000.0)
    auto_cleanup_days: Optional[int] = Field(default=None, ge=1, le=365)
    auto_cleanup_enabled: Optional[bool] = None


class StorageStatsOut(BaseModel):
    storage_root: str
    clips_bytes: int
    vertical_bytes: int
    thumbnails_bytes: int
    ring_buffer_bytes: int
    vod_cache_bytes: int
    exports_bytes: int
    total_used_bytes: int
    limit_bytes: int
    usage_percent: float
    disk_free_bytes: int
    clips_count: int
    is_over_limit: bool


class DashboardOverviewOut(BaseModel):
    streamers_total: int
    streamers_live: int
    active_sessions: list[LiveSessionOut]
    recent_jobs: list[AnalysisJobOut]
    storage: StorageStatsOut
    total_clips: int
    new_clips_count: int
