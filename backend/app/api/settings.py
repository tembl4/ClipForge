from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_job_manager
from app.db.database import get_db
from app.db.models import AppSettings, LLMProvider
from app.db.schemas import AppSettingsOut, AppSettingsUpdate, is_masked_placeholder
from app.services.job_manager import JobManager
from app.services.llm_evaluator import LLMConfig, LLMConfigurationError, LLMRequestError
from app.services.twitch_api import TwitchAPIError

router = APIRouter(prefix="/api/settings", tags=["settings"])


class TestTwitchPayload(BaseModel):
    twitch_client_id: Optional[str] = None
    twitch_client_secret: Optional[str] = None


class TestLLMPayload(BaseModel):
    llm_provider: Optional[LLMProvider] = None
    llm_api_key: Optional[str] = None
    llm_model: Optional[str] = None
    llm_base_url: Optional[str] = None


@router.get("", response_model=AppSettingsOut)
async def get_settings_endpoint(db: AsyncSession = Depends(get_db)) -> AppSettingsOut:
    row = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    return AppSettingsOut.from_orm_settings(row)


@router.put("", response_model=AppSettingsOut)
async def update_settings_endpoint(
    payload: AppSettingsUpdate,
    db: AsyncSession = Depends(get_db),
) -> AppSettingsOut:
    row = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()

    if payload.twitch_client_id is not None:
        row.twitch_client_id = payload.twitch_client_id.strip()
    if payload.twitch_client_secret is not None and not is_masked_placeholder(
        payload.twitch_client_secret
    ):
        if payload.twitch_client_secret.strip():
            row.twitch_client_secret = payload.twitch_client_secret.strip()

    if payload.llm_provider is not None:
        row.llm_provider = payload.llm_provider
    if payload.llm_api_key is not None and not is_masked_placeholder(payload.llm_api_key):
        if payload.llm_api_key.strip():
            row.llm_api_key = payload.llm_api_key.strip()
    if payload.llm_model is not None:
        row.llm_model = payload.llm_model.strip()
    if payload.llm_base_url is not None:
        row.llm_base_url = payload.llm_base_url.strip()

    if payload.whisper_model is not None:
        row.whisper_model = payload.whisper_model.strip()
    if payload.whisper_device is not None:
        row.whisper_device = payload.whisper_device.strip()

    if payload.min_ai_score is not None:
        row.min_ai_score = payload.min_ai_score
    if payload.preferred_categories is not None:
        row.preferred_categories_json = payload.preferred_categories
    if payload.category_weights is not None:
        row.category_weights_json = payload.category_weights

    if payload.min_clip_duration_sec is not None:
        row.min_clip_duration_sec = payload.min_clip_duration_sec
    if payload.max_clip_duration_sec is not None:
        row.max_clip_duration_sec = max(row.min_clip_duration_sec + 5, payload.max_clip_duration_sec)
    if payload.context_pre_roll_sec is not None:
        row.context_pre_roll_sec = payload.context_pre_roll_sec

    if payload.ring_buffer_minutes is not None:
        row.ring_buffer_minutes = payload.ring_buffer_minutes
    if payload.live_poll_interval_sec is not None:
        row.live_poll_interval_sec = payload.live_poll_interval_sec
    if payload.storage_limit_gb is not None:
        row.storage_limit_gb = payload.storage_limit_gb
    if payload.auto_cleanup_days is not None:
        row.auto_cleanup_days = payload.auto_cleanup_days
    if payload.auto_cleanup_enabled is not None:
        row.auto_cleanup_enabled = payload.auto_cleanup_enabled

    await db.commit()
    await db.refresh(row)
    return AppSettingsOut.from_orm_settings(row)


@router.post("/test-twitch")
async def test_twitch_credentials(
    payload: TestTwitchPayload,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> dict[str, str]:
    row = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    cid = (payload.twitch_client_id or row.twitch_client_id).strip()
    csec = row.twitch_client_secret
    if payload.twitch_client_secret and not is_masked_placeholder(payload.twitch_client_secret):
        csec = payload.twitch_client_secret.strip()

    try:
        users = await job_manager.twitch_api.get_users(["twitch"], cid, csec)
    except TwitchAPIError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "status": "ok",
        "message": f"Twitch API подключен успешно (проверен канал: {list(users.keys())}).",
    }


@router.post("/test-llm")
async def test_llm_credentials(
    payload: TestLLMPayload,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> dict[str, str]:
    row = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    provider = payload.llm_provider or row.llm_provider
    model = (payload.llm_model or row.llm_model).strip()
    base_url = (payload.llm_base_url if payload.llm_base_url is not None else row.llm_base_url).strip()
    api_key = row.llm_api_key
    if payload.llm_api_key and not is_masked_placeholder(payload.llm_api_key):
        api_key = payload.llm_api_key.strip()

    try:
        status_str = await job_manager.llm_evaluator.test_connection(
            LLMConfig(provider=provider, api_key=api_key, model=model, base_url=base_url)
        )
    except (LLMConfigurationError, LLMRequestError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "status": "ok",
        "message": f"LLM ({provider.value} / {model}) ответила: {status_str}",
    }
