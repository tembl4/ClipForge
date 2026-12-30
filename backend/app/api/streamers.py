from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_job_manager
from app.db.database import get_db
from app.db.models import AppSettings, Streamer
from app.db.schemas import StreamerCreate, StreamerOut, StreamerUpdate
from app.services.job_manager import JobManager
from app.services.twitch_api import parse_twitch_login

router = APIRouter(prefix="/api/streamers", tags=["streamers"])


@router.get("", response_model=list[StreamerOut])
async def list_streamers(db: AsyncSession = Depends(get_db)) -> list[StreamerOut]:
    rows = (
        await db.execute(
            select(Streamer).order_by(Streamer.is_live.desc(), Streamer.display_name.asc())
        )
    ).scalars().all()
    return [StreamerOut.model_validate(r) for r in rows]


@router.post("", response_model=StreamerOut, status_code=status.HTTP_201_CREATED)
async def add_streamer(
    payload: StreamerCreate,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> StreamerOut:
    try:
        login = parse_twitch_login(payload.channel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = (await db.execute(select(Streamer).where(Streamer.login == login))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail=f"Канал '{login}' уже есть в списке.")

    cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    display_name = login
    twitch_user_id = None
    profile_image_url = None
    is_live = False
    stream_id = None
    title = None
    game = None
    viewers = 0
    started_at = None

    if cfg.twitch_client_id and cfg.twitch_client_secret:
        try:
            users = await job_manager.twitch_api.get_users(
                [login], cfg.twitch_client_id, cfg.twitch_client_secret
            )
            u = users.get(login)
            if not u:
                raise HTTPException(status_code=404, detail=f"Канал '{login}' не найден на Twitch.")
            display_name = u.display_name
            twitch_user_id = u.user_id
            profile_image_url = u.profile_image_url

            live_map = await job_manager.twitch_api.get_live_streams(
                [login], cfg.twitch_client_id, cfg.twitch_client_secret
            )
            if login in live_map:
                st = live_map[login]
                is_live = True
                stream_id = st.stream_id
                title = st.title
                game = st.game_name
                viewers = st.viewer_count
                started_at = st.started_at
        except HTTPException:
            raise
        except Exception:
            # Если сеть/ключи временно недоступны — добавляем канал без метаданных
            pass

    streamer = Streamer(
        login=login,
        display_name=display_name,
        twitch_user_id=twitch_user_id,
        profile_image_url=profile_image_url,
        channel_url=f"https://www.twitch.tv/{login}",
        auto_monitor=payload.auto_monitor,
        is_live=is_live,
        current_stream_id=stream_id,
        current_title=title,
        current_game=game,
        viewer_count=viewers,
        stream_started_at=started_at,
    )
    db.add(streamer)
    await db.commit()
    await db.refresh(streamer)

    if streamer.auto_monitor:
        asyncio.create_task(job_manager.sync_streamers_and_live_workers())

    return StreamerOut.model_validate(streamer)


@router.patch("/{streamer_id}", response_model=StreamerOut)
async def update_streamer(
    streamer_id: int,
    payload: StreamerUpdate,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> StreamerOut:
    streamer = (await db.execute(select(Streamer).where(Streamer.id == streamer_id))).scalar_one_or_none()
    if not streamer:
        raise HTTPException(status_code=404, detail="Стример не найден.")

    if payload.auto_monitor is not None:
        streamer.auto_monitor = payload.auto_monitor
    if payload.display_name is not None:
        streamer.display_name = payload.display_name.strip() or streamer.login

    await db.commit()
    await db.refresh(streamer)

    asyncio.create_task(job_manager.sync_streamers_and_live_workers())
    return StreamerOut.model_validate(streamer)


@router.post("/refresh", response_model=list[StreamerOut])
async def refresh_streamers_status(
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> list[StreamerOut]:
    await job_manager.sync_streamers_and_live_workers()
    rows = (
        await db.execute(
            select(Streamer).order_by(Streamer.is_live.desc(), Streamer.display_name.asc())
        )
    ).scalars().all()
    return [StreamerOut.model_validate(r) for r in rows]


@router.delete("/{streamer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_streamer(
    streamer_id: int,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> None:
    streamer = (await db.execute(select(Streamer).where(Streamer.id == streamer_id))).scalar_one_or_none()
    if not streamer:
        raise HTTPException(status_code=404, detail="Стример не найден.")

    worker = job_manager._live_workers.pop(streamer_id, None)
    if worker:
        await worker.stop()

    await db.delete(streamer)
    await db.commit()
