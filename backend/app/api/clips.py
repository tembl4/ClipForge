from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import aiofiles
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_job_manager, get_storage
from app.db.database import get_db
from app.db.models import Clip, ClipCategory, ClipSourceType, ClipStatus
from app.db.schemas import (
    AnalysisJobOut,
    ClipBatchDownloadRequest,
    ClipListResponse,
    ClipOut,
    ClipTrimRequest,
    ClipUpdateRequest,
    ClipVerticalRequest,
)
from app.services.job_manager import JobManager
from app.services.storage import StorageManager, StorageSecurityError, sanitize_slug

router = APIRouter(prefix="/api/clips", tags=["clips"])

RANGE_HEADER_RE = re.compile(r"bytes=(\d*)-(\d*)")
CHUNK_SIZE = 256 * 1024


def _build_content_disposition(filename: str) -> str:
    ascii_fallback = re.sub(r"[^a-zA-Z0-9._-]+", "_", filename)
    if not ascii_fallback.endswith((".mp4", ".zip")):
        ascii_fallback += Path(filename).suffix
    utf8_encoded = quote(filename)
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{utf8_encoded}'


def _resolve_clip_variant_path(clip: Clip, storage: StorageManager, variant: str) -> Path:
    rel = clip.vertical_rel_path if variant == "vertical" else clip.file_rel_path
    if not rel:
        raise HTTPException(
            status_code=404,
            detail="Вертикальная версия 9:16 еще не создана для этого клипа."
            if variant == "vertical"
            else "Файл клипа не найден в хранилище.",
        )
    try:
        abs_path = storage.resolve_safe_path(rel)
    except StorageSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not abs_path.exists():
        raise HTTPException(status_code=404, detail="Файл клипа отсутствует на диске.")
    return abs_path


@router.get("", response_model=ClipListResponse)
async def list_clips(
    streamer_login: Optional[str] = Query(default=None),
    category: Optional[ClipCategory] = Query(default=None),
    status_filter: Optional[ClipStatus] = Query(default=None, alias="status"),
    source_type: Optional[ClipSourceType] = Query(default=None),
    min_score: int = Query(default=0, ge=0, le=100),
    search: Optional[str] = Query(default=None, max_length=120),
    sort_by: str = Query(default="newest", pattern="^(newest|oldest|score_desc|duration_desc)$"),
    limit: int = Query(default=36, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> ClipListResponse:
    stmt = select(Clip)
    count_stmt = select(func.count(Clip.id))

    filters = []
    if streamer_login:
        filters.append(Clip.streamer_login == streamer_login.lower().strip())
    if category is not None:
        filters.append(Clip.category == category)
    if status_filter is not None:
        filters.append(Clip.status == status_filter)
    if source_type is not None:
        filters.append(Clip.source_type == source_type)
    if min_score > 0:
        filters.append(Clip.ai_score >= min_score)
    if search and search.strip():
        q = f"%{search.strip()}%"
        filters.append(
            or_(
                Clip.title.ilike(q),
                Clip.reason.ilike(q),
                Clip.transcript_excerpt.ilike(q),
                Clip.streamer_name.ilike(q),
            )
        )

    if filters:
        stmt = stmt.where(*filters)
        count_stmt = count_stmt.where(*filters)

    if sort_by == "score_desc":
        stmt = stmt.order_by(Clip.ai_score.desc(), Clip.created_at.desc())
    elif sort_by == "duration_desc":
        stmt = stmt.order_by(Clip.duration_sec.desc(), Clip.created_at.desc())
    elif sort_by == "oldest":
        stmt = stmt.order_by(Clip.created_at.asc())
    else:
        stmt = stmt.order_by(Clip.created_at.desc())

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (await db.execute(stmt.offset(offset).limit(limit))).scalars().all()

    return ClipListResponse(
        items=[ClipOut.from_orm_clip(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/facets")
async def get_clip_facets(db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    rows = (
        await db.execute(
            select(Clip.streamer_login, Clip.streamer_name, func.count(Clip.id))
            .group_by(Clip.streamer_login, Clip.streamer_name)
            .order_by(func.count(Clip.id).desc())
        )
    ).all()
    return {
        "streamers": [
            {"login": login, "name": name, "count": int(cnt)} for login, name, cnt in rows
        ]
    }


@router.post("/download-batch")
async def download_clips_batch(
    payload: ClipBatchDownloadRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
) -> FileResponse:
    """Упаковывает выбранные клипы в ZIP только по запросу пользователя (скачивание на ПК)."""
    clips = (await db.execute(select(Clip).where(Clip.id.in_(payload.clip_ids)))).scalars().all()
    if not clips:
        raise HTTPException(status_code=404, detail="Выбранные клипы не найдены.")

    entries: list[tuple[Path, str]] = []
    exported_clips: list[Clip] = []
    for clip in clips:
        rel = (
            clip.vertical_rel_path
            if payload.variant == "vertical" and clip.vertical_rel_path
            else clip.file_rel_path
        )
        try:
            abs_path = storage.resolve_safe_path(rel)
        except StorageSecurityError:
            continue
        if not abs_path.exists():
            continue

        suffix_tag = "_9x16" if (payload.variant == "vertical" and clip.vertical_rel_path) else ""
        slug = sanitize_slug(clip.title, clip.id[:8])
        arcname = f"{clip.streamer_login}_{clip.ai_score}_{slug}{suffix_tag}.mp4"
        entries.append((abs_path, arcname))
        exported_clips.append(clip)

    if not entries:
        raise HTTPException(status_code=404, detail="Файлы выбранных клипов отсутствуют на диске.")

    zip_path = storage.create_batch_zip(entries)
    for clip in exported_clips:
        clip.downloaded_count += 1
    await db.commit()

    background_tasks.add_task(zip_path.unlink, True)
    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        headers={"Content-Disposition": _build_content_disposition("twitch_clips_bundle.zip")},
    )


class ClipMergeRequest(BaseModel):
    clip_ids: list[str] = Field(..., min_length=1, max_length=50)
    mode: str = Field(default="download", pattern="^(download|save)$")
    title: Optional[str] = Field(default=None, max_length=200)


@router.post("/merge")
async def merge_clips_into_full_video(
    payload: ClipMergeRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
    job_manager: JobManager = Depends(get_job_manager),
):
    """Склеивает выбранные клипы в одно полноценное MP4-видео: скачивает на ПК или сохраняет в Нарезки."""
    rows = (await db.execute(select(Clip).where(Clip.id.in_(payload.clip_ids)))).scalars().all()
    by_id = {c.id: c for c in rows}
    ordered_clips = [by_id[cid] for cid in payload.clip_ids if cid in by_id]
    if not ordered_clips:
        raise HTTPException(status_code=404, detail="Выбранные клипы не найдены.")

    paths: list[Path] = []
    for c in ordered_clips:
        try:
            p = storage.resolve_safe_path(c.file_rel_path)
            if p.exists():
                paths.append(p)
        except StorageSecurityError:
            continue

    if not paths:
        raise HTTPException(status_code=404, detail="Файлы выбранных клипов отсутствуют на диске.")

    merged_tmp = storage.create_temp_export_path(".mp4")
    await job_manager.video_editor.merge_clips(paths, merged_tmp)

    if payload.mode == "save":
        new_id = str(uuid.uuid4())
        first = ordered_clips[0]
        comp_title = (payload.title or f"Полноценное видео ({len(paths)} клипов)").strip()
        clip_rel, thumb_rel, meta = await storage.register_clip_file(
            merged_tmp,
            streamer_login=first.streamer_login,
            clip_id=new_id,
            move=True,
        )
        new_clip = Clip(
            id=new_id,
            streamer_id=first.streamer_id,
            streamer_login=first.streamer_login,
            streamer_name=first.streamer_name,
            source_type=first.source_type,
            title=comp_title,
            reason=f"Собрано пользователем из {len(paths)} нарезок.",
            category=ClipCategory.highlight,
            ai_score=100,
            duration_sec=meta.duration_sec,
            width=meta.width,
            height=meta.height,
            file_rel_path=clip_rel,
            thumbnail_rel_path=thumb_rel,
            file_size_bytes=meta.file_size_bytes,
            status=ClipStatus.favorite,
        )
        db.add(new_clip)
        await db.commit()
        await db.refresh(new_clip)
        return ClipOut.from_orm_clip(new_clip)

    for c in ordered_clips:
        c.downloaded_count += 1
    await db.commit()
    background_tasks.add_task(merged_tmp.unlink, True)
    return FileResponse(
        path=merged_tmp,
        media_type="video/mp4",
        headers={"Content-Disposition": _build_content_disposition("clipforge_full_video.mp4")},
    )


@router.get("/{clip_id}", response_model=ClipOut)
async def get_clip(clip_id: str, db: AsyncSession = Depends(get_db)) -> ClipOut:
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Клип не найден.")
    return ClipOut.from_orm_clip(clip)


@router.patch("/{clip_id}", response_model=ClipOut)
async def update_clip(
    clip_id: str,
    payload: ClipUpdateRequest,
    db: AsyncSession = Depends(get_db),
) -> ClipOut:
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Клип не найден.")

    if payload.title is not None:
        clip.title = payload.title.strip()
    if payload.status is not None:
        clip.status = payload.status
    if payload.category is not None:
        clip.category = payload.category

    await db.commit()
    await db.refresh(clip)
    return ClipOut.from_orm_clip(clip)


@router.get("/{clip_id}/thumbnail")
async def get_clip_thumbnail(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
) -> FileResponse:
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip or not clip.thumbnail_rel_path:
        raise HTTPException(status_code=404, detail="Превью не найдено.")
    try:
        thumb_path = storage.resolve_safe_path(clip.thumbnail_rel_path)
    except StorageSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not thumb_path.exists():
        raise HTTPException(status_code=404, detail="Файл превью не найден.")
    return FileResponse(path=thumb_path, media_type="image/jpeg")


@router.get("/{clip_id}/stream")
@router.head("/{clip_id}/stream")
async def stream_clip_video(
    clip_id: str,
    variant: str = Query(default="horizontal", pattern="^(horizontal|vertical)$"),
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
) -> FileResponse:
    """HTTP Range-стриминг видео для мгновенной перемотки во встроенном плеере."""
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Клип не найден.")

    video_path = _resolve_clip_variant_path(clip, storage, variant)
    return FileResponse(
        path=video_path,
        media_type="video/mp4",
        headers={
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-cache",
        },
    )


@router.get("/{clip_id}/download")
async def download_single_clip(
    clip_id: str,
    variant: str = Query(default="horizontal", pattern="^(horizontal|vertical)$"),
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
) -> FileResponse:
    """Явное скачивание клипа на ПК пользователя по кнопке «Скачать»."""
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Клип не найден.")

    video_path = _resolve_clip_variant_path(clip, storage, variant)
    clip.downloaded_count += 1
    await db.commit()

    suffix_tag = "_9x16" if variant == "vertical" else ""
    safe_title = sanitize_slug(clip.title, clip.id[:8])
    filename = f"{clip.streamer_login}_{clip.ai_score}_{safe_title}{suffix_tag}.mp4"

    return FileResponse(
        path=video_path,
        media_type="video/mp4",
        headers={"Content-Disposition": _build_content_disposition(filename)},
    )


@router.post("/{clip_id}/trim", response_model=AnalysisJobOut, status_code=202)
async def trim_clip_endpoint(
    clip_id: str,
    payload: ClipTrimRequest,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> AnalysisJobOut:
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Клип не найден.")
    if payload.end_sec > clip.duration_sec + 0.5:
        raise HTTPException(
            status_code=400,
            detail=f"Конец подрезки ({payload.end_sec:.1f}с) превышает длину клипа ({clip.duration_sec:.1f}с).",
        )

    job = await job_manager.enqueue_clip_trim(
        clip_id=clip.id,
        start_sec=payload.start_sec,
        end_sec=min(payload.end_sec, clip.duration_sec),
        label=f"Подрезка: {clip.title[:48]}",
    )
    return AnalysisJobOut.model_validate(job)


@router.post("/{clip_id}/vertical", response_model=AnalysisJobOut, status_code=202)
async def render_vertical_endpoint(
    clip_id: str,
    payload: ClipVerticalRequest,
    db: AsyncSession = Depends(get_db),
    job_manager: JobManager = Depends(get_job_manager),
) -> AnalysisJobOut:
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Клип не найден.")

    job = await job_manager.enqueue_vertical_export(
        clip_id=clip.id,
        burn_subtitles=payload.burn_subtitles,
        crop_mode=payload.crop_mode,
        label=f"9:16 рендер: {clip.title[:48]}",
    )
    return AnalysisJobOut.model_validate(job)


@router.delete("/{clip_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_clip(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    storage: StorageManager = Depends(get_storage),
) -> None:
    clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Клип не найден.")

    storage.delete_clip_assets(
        clip.file_rel_path,
        clip.thumbnail_rel_path,
        clip.vertical_rel_path,
    )
    await db.delete(clip)
    await db.commit()
