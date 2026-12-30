from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_job_manager, get_storage
from app.db.database import get_db
from app.db.models import (
    AnalysisJob,
    AppSettings,
    Clip,
    ClipStatus,
    JobStatus,
    LiveSession,
    LiveSessionStatus,
    Streamer,
)
from app.db.schemas import (
    AnalysisJobOut,
    DashboardOverviewOut,
    LiveSessionOut,
    StorageStatsOut,
)
from app.services.job_manager import JobManager
from app.services.storage import StorageManager

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview", response_model=DashboardOverviewOut)
async def get_dashboard_overview(
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
) -> DashboardOverviewOut:
    streamers_total = int((await db.execute(select(func.count(Streamer.id)))).scalar() or 0)
    streamers_live = int(
        (await db.execute(select(func.count(Streamer.id)).where(Streamer.is_live.is_(True)))).scalar()
        or 0
    )
    total_clips = int((await db.execute(select(func.count(Clip.id)))).scalar() or 0)
    new_clips_count = int(
        (await db.execute(select(func.count(Clip.id)).where(Clip.status == ClipStatus.new))).scalar()
        or 0
    )

    sessions_rows = (
        await db.execute(
            select(LiveSession, Streamer.login)
            .join(Streamer, LiveSession.streamer_id == Streamer.id)
            .where(
                LiveSession.status.in_(
                    [
                        LiveSessionStatus.starting,
                        LiveSessionStatus.capturing,
                        LiveSessionStatus.reconnecting,
                    ]
                )
            )
            .order_by(LiveSession.started_at.desc())
        )
    ).all()

    active_sessions = [
        LiveSessionOut(
            id=sess.id,
            streamer_id=sess.streamer_id,
            streamer_login=login,
            twitch_stream_id=sess.twitch_stream_id,
            status=sess.status,
            buffer_segments_count=sess.buffer_segments_count,
            buffer_duration_sec=sess.buffer_duration_sec,
            buffer_size_bytes=sess.buffer_size_bytes,
            chat_connected=sess.chat_connected,
            chat_msg_rate=sess.chat_msg_rate,
            last_analysis_at=sess.last_analysis_at,
            clips_created=sess.clips_created,
            error_message=sess.error_message,
            started_at=sess.started_at,
            updated_at=sess.updated_at,
            ended_at=sess.ended_at,
        )
        for sess, login in sessions_rows
    ]

    recent_jobs = (
        await db.execute(
            select(AnalysisJob).order_by(AnalysisJob.created_at.desc()).limit(25)
        )
    ).scalars().all()

    cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    breakdown = storage.get_storage_stats(limit_gb=cfg.storage_limit_gb, clips_count=total_clips)

    return DashboardOverviewOut(
        streamers_total=streamers_total,
        streamers_live=streamers_live,
        active_sessions=active_sessions,
        recent_jobs=[AnalysisJobOut.model_validate(j) for j in recent_jobs],
        storage=StorageStatsOut(
            storage_root=breakdown.storage_root,
            clips_bytes=breakdown.clips_bytes,
            vertical_bytes=breakdown.vertical_bytes,
            thumbnails_bytes=breakdown.thumbnails_bytes,
            ring_buffer_bytes=breakdown.ring_buffer_bytes,
            vod_cache_bytes=breakdown.vod_cache_bytes,
            exports_bytes=breakdown.exports_bytes,
            total_used_bytes=breakdown.total_used_bytes,
            limit_bytes=breakdown.limit_bytes,
            usage_percent=breakdown.usage_percent,
            disk_free_bytes=breakdown.disk_free_bytes,
            clips_count=breakdown.clips_count,
            is_over_limit=breakdown.is_over_limit,
        ),
        total_clips=total_clips,
        new_clips_count=new_clips_count,
    )


@router.get("/jobs", response_model=list[AnalysisJobOut])
async def list_jobs(
    status: Optional[JobStatus] = Query(default=None),
    limit: int = Query(default=40, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
) -> list[AnalysisJobOut]:
    stmt = select(AnalysisJob)
    if status is not None:
        stmt = stmt.where(AnalysisJob.status == status)
    stmt = stmt.order_by(AnalysisJob.created_at.desc()).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [AnalysisJobOut.model_validate(r) for r in rows]


@router.post("/jobs/{job_id}/cancel", response_model=AnalysisJobOut)
async def cancel_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> AnalysisJobOut:
    job = (await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")

    if job.status in (JobStatus.completed, JobStatus.failed, JobStatus.cancelled):
        return AnalysisJobOut.model_validate(job)

    task = job_manager._active_tasks.get(job_id)
    if task and not task.done():
        task.cancel()

    job.status = JobStatus.cancelled
    job.stage = "cancelled"
    job.finished_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(job)
    return AnalysisJobOut.model_validate(job)


@router.post("/storage/cleanup")
async def run_storage_cleanup(
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
) -> dict[str, object]:
    cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
    deleted = await storage.enforce_retention_policy(
        db,
        limit_gb=cfg.storage_limit_gb,
        auto_cleanup_days=cfg.auto_cleanup_days,
        auto_cleanup_enabled=cfg.auto_cleanup_enabled,
    )
    total_clips = int((await db.execute(select(func.count(Clip.id)))).scalar() or 0)
    stats = storage.get_storage_stats(limit_gb=cfg.storage_limit_gb, clips_count=total_clips)
    return {
        "deleted_clips": deleted,
        "storage": StorageStatsOut(
            storage_root=stats.storage_root,
            clips_bytes=stats.clips_bytes,
            vertical_bytes=stats.vertical_bytes,
            thumbnails_bytes=stats.thumbnails_bytes,
            ring_buffer_bytes=stats.ring_buffer_bytes,
            vod_cache_bytes=stats.vod_cache_bytes,
            exports_bytes=stats.exports_bytes,
            total_used_bytes=stats.total_used_bytes,
            limit_bytes=stats.limit_bytes,
            usage_percent=stats.usage_percent,
            disk_free_bytes=stats.disk_free_bytes,
            clips_count=stats.clips_count,
            is_over_limit=stats.is_over_limit,
        ),
    }
