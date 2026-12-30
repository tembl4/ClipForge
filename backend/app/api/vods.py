from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_job_manager
from app.db.database import get_db
from app.db.models import AppSettings, Streamer, VodRecord
from app.db.schemas import AnalysisJobOut, VodAnalyzeRequest, VodOut
from app.services.job_manager import JobManager
from app.services.twitch_api import TwitchAPIError, parse_twitch_vod_id

router = APIRouter(prefix="/api/vods", tags=["vods"])


@router.get("/channel/{streamer_id}", response_model=list[VodOut])
async def list_streamer_vods(
    streamer_id: int,
    limit: int = Query(default=15, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> list[VodOut]:
    streamer = (await db.execute(select(Streamer).where(Streamer.id == streamer_id))).scalar_one_or_none()
    if not streamer:
        raise HTTPException(status_code=404, detail="Стример не найден.")

    cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    if not cfg.twitch_client_id or not cfg.twitch_client_secret:
        raise HTTPException(
            status_code=400,
            detail="Для загрузки списка VOD канала укажите Twitch Client ID и Secret в «Настройках» или вставьте прямую ссылку на VOD.",
        )

    try:
        user_id = streamer.twitch_user_id
        if not user_id:
            users = await job_manager.twitch_api.get_users(
                [streamer.login], cfg.twitch_client_id, cfg.twitch_client_secret
            )
            u = users.get(streamer.login)
            if not u:
                raise HTTPException(status_code=404, detail="Пользователь не найден на Twitch.")
            user_id = u.user_id
            streamer.twitch_user_id = user_id
            streamer.display_name = u.display_name
            streamer.profile_image_url = u.profile_image_url
            await db.commit()

        vods = await job_manager.twitch_api.get_channel_vods(
            user_id, cfg.twitch_client_id, cfg.twitch_client_secret, first=limit
        )
    except TwitchAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    results: list[VodOut] = []
    for item in vods:
        existing = (
            await db.execute(select(VodRecord).where(VodRecord.twitch_vod_id == item.vod_id))
        ).scalar_one_or_none()
        if existing is None:
            existing = VodRecord(
                streamer_id=streamer.id,
                twitch_vod_id=item.vod_id,
                url=item.url,
                title=item.title,
                streamer_login=item.user_login or streamer.login,
                duration_seconds=item.duration_seconds,
                published_at=item.published_at,
                thumbnail_url=item.thumbnail_url,
                view_count=item.view_count,
            )
            db.add(existing)
            await db.flush()
        results.append(
            VodOut(
                id=existing.id,
                streamer_id=streamer.id,
                twitch_vod_id=item.vod_id,
                url=item.url,
                title=item.title,
                streamer_login=item.user_login or streamer.login,
                duration_seconds=item.duration_seconds,
                published_at=item.published_at,
                thumbnail_url=item.thumbnail_url,
                view_count=item.view_count,
            )
        )
    await db.commit()
    return results


@router.post("/resolve", response_model=VodOut)
async def resolve_vod_url(
    vod_url: str = Query(..., min_length=8, max_length=512),
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> VodOut:
    cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    try:
        info = await job_manager.twitch_api.resolve_vod_metadata(
            vod_url,
            client_id=cfg.twitch_client_id,
            client_secret=cfg.twitch_client_secret,
        )
    except TwitchAPIError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return VodOut(
        twitch_vod_id=info.vod_id,
        url=info.url,
        title=info.title,
        streamer_login=info.user_login,
        duration_seconds=info.duration_seconds,
        published_at=info.published_at,
        thumbnail_url=info.thumbnail_url,
        view_count=info.view_count,
    )


@router.post("/analyze", response_model=AnalysisJobOut, status_code=202)
async def start_vod_analysis(
    payload: VodAnalyzeRequest,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> AnalysisJobOut:
    cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    if cfg.llm_provider.value != "ollama" and not cfg.llm_api_key:
        raise HTTPException(
            status_code=400,
            detail="Не задан API-ключ LLM. Укажите ключ во вкладке «Настройки» или выберите Ollama.",
        )

    vod_id_str = parse_twitch_vod_id(payload.vod_url)
    vod_row: VodRecord | None = None
    if vod_id_str:
        vod_row = (
            await db.execute(select(VodRecord).where(VodRecord.twitch_vod_id == vod_id_str))
        ).scalar_one_or_none()

    streamer_id = vod_row.streamer_id if vod_row else None
    streamer_login = (payload.streamer_login or (vod_row.streamer_login if vod_row else "")).lower()

    if not streamer_id and streamer_login:
        st = (await db.execute(select(Streamer).where(Streamer.login == streamer_login))).scalar_one_or_none()
        if st:
            streamer_id = st.id

    range_label = ""
    if payload.range_start_sec is not None or payload.range_end_sec is not None:
        s_str = f"{int(payload.range_start_sec or 0)}s"
        e_str = f"{int(payload.range_end_sec)}s" if payload.range_end_sec is not None else "конец"
        range_label = f" [{s_str}–{e_str}]"

    title_hint = vod_row.title[:48] if vod_row else payload.vod_url[:56]
    job = await job_manager.enqueue_vod_analysis(
        vod_url=payload.vod_url,
        streamer_id=streamer_id,
        vod_id=vod_row.id if vod_row else None,
        range_start_sec=payload.range_start_sec,
        range_end_sec=payload.range_end_sec,
        min_score_override=payload.min_score_override,
        label=f"VOD: {title_hint}{range_label}",
    )
    return AnalysisJobOut.model_validate(job)
