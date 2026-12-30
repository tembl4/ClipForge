from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db.models import (
    AnalysisJob,
    AppSettings,
    Clip,
    JobStatus,
    JobType,
    LiveSession,
    LiveSessionStatus,
    Streamer,
)
from app.services.audio_dynamics import AudioDynamicsAnalyzer
from app.services.highlight_engine import HighlightEngine
from app.services.live_capture import LiveCaptureWorker
from app.services.llm_evaluator import LLMEvaluator
from app.services.storage import StorageManager
from app.services.transcriber import SpeechTranscriber
from app.services.twitch_api import TwitchAPIClient
from app.services.video_editor import VideoEditorService
from app.services.vod_analyzer import VodAnalyzerService

logger = logging.getLogger(__name__)


class JobManager:
    """
    Центральный координатор фоновых задач и Live-мониторинга:
    - следит за онлайн-статусом отслеживаемых стримеров и запускает/останавливает LiveCaptureWorker;
    - управляет очередью задач VOD-анализа, подрезки и 9:16 рендеринга;
    - выполняет периодическую очистку хранилища по retention-политике.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        cfg = get_settings()
        self.session_factory = session_factory
        self.storage = StorageManager()
        self.twitch_api = TwitchAPIClient()
        self.transcriber = SpeechTranscriber()
        self.audio_analyzer = AudioDynamicsAnalyzer()
        self.llm_evaluator = LLMEvaluator()
        self.highlight_engine = HighlightEngine(self.llm_evaluator)
        self.video_editor = VideoEditorService()
        self.vod_analyzer = VodAnalyzerService(
            session_factory=session_factory,
            storage=self.storage,
            twitch_api=self.twitch_api,
            transcriber=self.transcriber,
            audio_analyzer=self.audio_analyzer,
            highlight_engine=self.highlight_engine,
        )

        self._vod_sem = asyncio.Semaphore(cfg.max_concurrent_vod_jobs)
        self._render_sem = asyncio.Semaphore(cfg.max_concurrent_render_jobs)
        self._live_workers: dict[int, LiveCaptureWorker] = {}
        self._active_tasks: dict[str, asyncio.Task[None]] = {}
        self._running = False
        self._supervisor_task: Optional[asyncio.Task[None]] = None

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        await self._recover_interrupted_jobs()
        self._supervisor_task = asyncio.create_task(self._supervisor_loop(), name="job-supervisor")
        logger.info("JobManager запущен.")

    async def stop(self) -> None:
        self._running = False
        if self._supervisor_task and not self._supervisor_task.done():
            self._supervisor_task.cancel()
            try:
                await self._supervisor_task
            except asyncio.CancelledError:
                pass

        for worker in list(self._live_workers.values()):
            await worker.stop()
        self._live_workers.clear()

        for task in list(self._active_tasks.values()):
            if not task.done():
                task.cancel()
        if self._active_tasks:
            await asyncio.gather(*self._active_tasks.values(), return_exceptions=True)
        self._active_tasks.clear()
        logger.info("JobManager остановлен.")

    async def _recover_interrupted_jobs(self) -> None:
        """Восстанавливает состояние БД после аварийного перезапуска."""
        async with self.session_factory() as db:
            # Незавершенные Live-сессии помечаем stopped и удаляем осиротевший буфер
            old_live = (
                await db.execute(
                    select(LiveSession).where(
                        LiveSession.status.in_(
                            [
                                LiveSessionStatus.starting,
                                LiveSessionStatus.capturing,
                                LiveSessionStatus.reconnecting,
                            ]
                        )
                    )
                )
            ).scalars().all()
            for sess in old_live:
                sess.status = LiveSessionStatus.stopped
                sess.chat_connected = False
                sess.ended_at = datetime.now(timezone.utc)
                self.storage.cleanup_buffer_dir(sess.id)

            # Прерванные задачи возвращаем в очередь или помечаем failed
            interrupted = (
                await db.execute(
                    select(AnalysisJob).where(AnalysisJob.status == JobStatus.running)
                )
            ).scalars().all()
            for job in interrupted:
                if job.job_type == JobType.vod_analysis:
                    job.status = JobStatus.queued
                    job.stage = "queued"
                    job.progress = 0.0
                else:
                    job.status = JobStatus.failed
                    job.error_message = "Прервано перезапуском сервера"
                    job.finished_at = datetime.now(timezone.utc)

            # Также ставим на выполнение уже ожидающие queued задачи
            queued_jobs = (
                await db.execute(
                    select(AnalysisJob)
                    .where(AnalysisJob.status == JobStatus.queued)
                    .order_by(AnalysisJob.created_at.asc())
                )
            ).scalars().all()
            await db.commit()

        for job in queued_jobs:
            self._schedule_job_execution(job.id, job.job_type)

    async def enqueue_vod_analysis(
        self,
        *,
        vod_url: str,
        streamer_id: Optional[int] = None,
        vod_id: Optional[int] = None,
        range_start_sec: Optional[float] = None,
        range_end_sec: Optional[float] = None,
        min_score_override: Optional[int] = None,
        label: Optional[str] = None,
    ) -> AnalysisJob:
        job_id = str(uuid.uuid4())
        job = AnalysisJob(
            id=job_id,
            job_type=JobType.vod_analysis,
            status=JobStatus.queued,
            label=label or f"Анализ VOD: {vod_url[:80]}",
            streamer_id=streamer_id,
            vod_id=vod_id,
            source_url=vod_url,
            stage="queued",
            progress=0.0,
            range_start_sec=range_start_sec,
            range_end_sec=range_end_sec,
            params_json={"min_score_override": min_score_override} if min_score_override is not None else {},
        )
        async with self.session_factory() as db:
            db.add(job)
            await db.commit()
            await db.refresh(job)

        self._schedule_job_execution(job.id, JobType.vod_analysis)
        return job

    async def enqueue_clip_trim(
        self,
        *,
        clip_id: str,
        start_sec: float,
        end_sec: float,
        label: str,
    ) -> AnalysisJob:
        job = AnalysisJob(
            id=str(uuid.uuid4()),
            job_type=JobType.clip_rerender,
            status=JobStatus.queued,
            label=label,
            clip_id=clip_id,
            stage="queued",
            params_json={"start_sec": start_sec, "end_sec": end_sec},
        )
        async with self.session_factory() as db:
            db.add(job)
            await db.commit()
            await db.refresh(job)

        self._schedule_job_execution(job.id, JobType.clip_rerender)
        return job

    async def enqueue_vertical_export(
        self,
        *,
        clip_id: str,
        burn_subtitles: bool,
        crop_mode: str,
        label: str,
    ) -> AnalysisJob:
        job = AnalysisJob(
            id=str(uuid.uuid4()),
            job_type=JobType.vertical_export,
            status=JobStatus.queued,
            label=label,
            clip_id=clip_id,
            stage="queued",
            params_json={"burn_subtitles": burn_subtitles, "crop_mode": crop_mode},
        )
        async with self.session_factory() as db:
            db.add(job)
            await db.commit()
            await db.refresh(job)

        self._schedule_job_execution(job.id, JobType.vertical_export)
        return job

    def _schedule_job_execution(self, job_id: str, job_type: JobType) -> None:
        if job_id in self._active_tasks:
            return

        async def _runner() -> None:
            try:
                if job_type == JobType.vod_analysis:
                    async with self._vod_sem:
                        await self.vod_analyzer.process_vod_job(job_id)
                elif job_type == JobType.clip_rerender:
                    async with self._render_sem:
                        await self._run_trim_job(job_id)
                elif job_type == JobType.vertical_export:
                    async with self._render_sem:
                        await self._run_vertical_job(job_id)
            finally:
                self._active_tasks.pop(job_id, None)

        self._active_tasks[job_id] = asyncio.create_task(_runner(), name=f"job-{job_id[:8]}")

    async def _run_trim_job(self, job_id: str) -> None:
        try:
            async with self.session_factory() as db:
                job = (await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))).scalar_one_or_none()
                if not job or not job.clip_id:
                    return
                clip = (await db.execute(select(Clip).where(Clip.id == job.clip_id))).scalar_one_or_none()
                if not clip:
                    job.status = JobStatus.failed
                    job.error_message = "Клип не найден"
                    await db.commit()
                    return

                job.status = JobStatus.running
                job.stage = "rendering"
                job.progress = 30.0
                job.started_at = datetime.now(timezone.utc)
                await db.commit()

                start_sec = float(job.params_json.get("start_sec", 0.0))
                end_sec = float(job.params_json.get("end_sec", clip.duration_sec))
                src_abs = self.storage.resolve_safe_path(clip.file_rel_path)

            tmp_out = self.storage.exports_dir / f"trim_{clip.id}_{uuid.uuid4().hex[:6]}.mp4"
            await self.video_editor.trim_clip(src_abs, tmp_out, start_sec=start_sec, end_sec=end_sec)

            # Перерегистрируем клип, заменяя прежний файл и обновляя превью
            old_thumb = clip.thumbnail_rel_path
            old_vertical = clip.vertical_rel_path
            clip_rel, thumb_rel, meta = await self.storage.register_clip_file(
                tmp_out,
                streamer_login=clip.streamer_login,
                clip_id=clip.id,
                move=True,
            )
            if old_vertical:
                self.storage.delete_clip_assets(None, None, old_vertical)
            if old_thumb and old_thumb != thumb_rel:
                self.storage.delete_clip_assets(None, old_thumb, None)

            async with self.session_factory() as db:
                clip = (await db.execute(select(Clip).where(Clip.id == clip.id))).scalar_one()
                prev_duration = clip.duration_sec
                clip.file_rel_path = clip_rel
                clip.thumbnail_rel_path = thumb_rel
                clip.vertical_rel_path = None
                clip.vertical_size_bytes = 0
                clip.has_subtitles_vertical = False
                clip.duration_sec = meta.duration_sec
                clip.file_size_bytes = meta.file_size_bytes
                clip.trim_start_offset += start_sec
                clip.trim_end_offset += max(0.0, prev_duration - end_sec)
                clip.words_json = self.video_editor.shift_words_for_trim(
                    clip.words_json, start_sec, end_sec
                )

                job = (await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))).scalar_one()
                job.status = JobStatus.completed
                job.stage = "done"
                job.progress = 100.0
                job.finished_at = datetime.now(timezone.utc)
                await db.commit()
        except Exception as exc:
            logger.exception("Ошибка подрезки клипа job=%s: %s", job_id, exc)
            async with self.session_factory() as db:
                job = (await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))).scalar_one_or_none()
                if job:
                    job.status = JobStatus.failed
                    job.stage = "failed"
                    job.error_message = str(exc)[:600]
                    job.finished_at = datetime.now(timezone.utc)
                    await db.commit()

    async def _run_vertical_job(self, job_id: str) -> None:
        try:
            async with self.session_factory() as db:
                job = (await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))).scalar_one_or_none()
                if not job or not job.clip_id:
                    return
                clip = (await db.execute(select(Clip).where(Clip.id == job.clip_id))).scalar_one_or_none()
                if not clip:
                    job.status = JobStatus.failed
                    job.error_message = "Клип не найден"
                    await db.commit()
                    return

                job.status = JobStatus.running
                job.stage = "rendering_vertical"
                job.progress = 25.0
                job.started_at = datetime.now(timezone.utc)
                await db.commit()

                burn_subs = bool(job.params_json.get("burn_subtitles", True))
                crop_mode = str(job.params_json.get("crop_mode", "center_blur"))
                src_abs = self.storage.resolve_safe_path(clip.file_rel_path)
                words = clip.words_json or []

            tmp_vert = self.storage.exports_dir / f"vert_{clip.id}_{uuid.uuid4().hex[:6]}.mp4"
            await self.video_editor.render_vertical_9x16(
                src_abs,
                tmp_vert,
                crop_mode=crop_mode,
                words_json=words,
                burn_subtitles=burn_subs,
            )

            vert_rel, vert_size = await self.storage.register_vertical_clip(
                tmp_vert,
                streamer_login=clip.streamer_login,
                clip_id=clip.id,
                move=True,
            )

            async with self.session_factory() as db:
                clip = (await db.execute(select(Clip).where(Clip.id == clip.id))).scalar_one()
                clip.vertical_rel_path = vert_rel
                clip.vertical_size_bytes = vert_size
                clip.has_subtitles_vertical = burn_subs and bool(words)

                job = (await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))).scalar_one()
                job.status = JobStatus.completed
                job.stage = "done"
                job.progress = 100.0
                job.finished_at = datetime.now(timezone.utc)
                await db.commit()
        except Exception as exc:
            logger.exception("Ошибка 9:16 рендера job=%s: %s", job_id, exc)
            async with self.session_factory() as db:
                job = (await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))).scalar_one_or_none()
                if job:
                    job.status = JobStatus.failed
                    job.stage = "failed"
                    job.error_message = str(exc)[:600]
                    job.finished_at = datetime.now(timezone.utc)
                    await db.commit()

    async def sync_streamers_and_live_workers(self) -> None:
        """Проверяет статус всех отслеживаемых стримеров и управляет LiveCaptureWorker."""
        async with self.session_factory() as db:
            cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
            streamers = (await db.execute(select(Streamer))).scalars().all()
            if not streamers:
                return

            logins = [s.login for s in streamers]
            live_map = {}
            has_twitch_keys = bool(cfg.twitch_client_id and cfg.twitch_client_secret)

            if has_twitch_keys:
                try:
                    live_map = await self.twitch_api.get_live_streams(
                        logins,
                        cfg.twitch_client_id,
                        cfg.twitch_client_secret,
                    )
                except Exception as exc:
                    logger.warning("Ошибка проверки Helix /streams: %s", exc)

            now = datetime.now(timezone.utc)
            to_start: list[Streamer] = []
            to_stop_ids: list[int] = []

            for s in streamers:
                s.last_checked_at = now
                if has_twitch_keys:
                    info = live_map.get(s.login)
                    if info:
                        s.is_live = True
                        s.current_stream_id = info.stream_id
                        s.current_title = info.title
                        s.current_game = info.game_name
                        s.viewer_count = info.viewer_count
                        s.stream_started_at = info.started_at
                    else:
                        s.is_live = False
                        s.current_stream_id = None
                        s.viewer_count = 0
                else:
                    is_live = await self.twitch_api.probe_live_via_streamlink(s.login)
                    s.is_live = is_live
                    if not is_live:
                        s.viewer_count = 0

                if s.is_live and s.auto_monitor:
                    if s.id not in self._live_workers or not self._live_workers[s.id].is_running:
                        to_start.append(s)
                else:
                    if s.id in self._live_workers:
                        to_stop_ids.append(s.id)

            await db.commit()

        for sid in to_stop_ids:
            worker = self._live_workers.pop(sid, None)
            if worker:
                await worker.stop()

        for s in to_start:
            worker = LiveCaptureWorker(
                streamer_id=s.id,
                streamer_login=s.login,
                streamer_name=s.display_name,
                stream_id=s.current_stream_id,
                session_factory=self.session_factory,
                storage=self.storage,
                transcriber=self.transcriber,
                highlight_engine=self.highlight_engine,
                audio_analyzer=self.audio_analyzer,
            )
            self._live_workers[s.id] = worker
            await worker.start()

    async def _supervisor_loop(self) -> None:
        retention_counter = 0
        while self._running:
            try:
                await self.sync_streamers_and_live_workers()

                retention_counter += 1
                if retention_counter >= 20:  # каждые ~10 минут проверяем политику очистки
                    retention_counter = 0
                    async with self.session_factory() as db:
                        cfg = (
                            await db.execute(select(AppSettings).where(AppSettings.id == 1))
                        ).scalar_one()
                        await self.storage.enforce_retention_policy(
                            db,
                            limit_gb=cfg.storage_limit_gb,
                            auto_cleanup_days=cfg.auto_cleanup_days,
                            auto_cleanup_enabled=cfg.auto_cleanup_enabled,
                        )

                async with self.session_factory() as db:
                    cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
                    interval = max(15, cfg.live_poll_interval_sec)

                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Ошибка цикла супервизора JobManager: %s", exc)
                await asyncio.sleep(30.0)
