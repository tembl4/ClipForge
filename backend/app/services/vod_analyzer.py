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
    ClipSourceType,
    ClipStatus,
    JobStatus,
)
from app.services.audio_dynamics import AudioDynamicsAnalyzer
from app.services.chat_monitor import fetch_vod_chat_logs
from app.services.highlight_engine import HighlightConfig, HighlightEngine
from app.services.llm_evaluator import LLMConfig
from app.services.storage import StorageManager
from app.services.transcriber import SpeechTranscriber
from app.services.twitch_api import TwitchAPIClient, parse_twitch_vod_id

logger = logging.getLogger(__name__)


class VodAnalyzerService:
    """
    Оптимизированный пайплайн разбора прошедших стримов (VOD):
    1) Скачивает ТОЛЬКО аудиодорожку и логи чата для указанного диапазона [start, end];
    2) Транскрибирует речь (Whisper) + вычисляет аудиодинамику и всплески чата;
    3) Оценивает окна в LLM и применяет Smart Clipping;
    4) Выкачивает и вырезает видео (yt-dlp / FFmpeg seek) ТОЛЬКО для найденных клипов;
    5) Регистрирует клипы во внутреннем хранилище и очищает временный vod_cache.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        storage: StorageManager,
        twitch_api: TwitchAPIClient,
        transcriber: SpeechTranscriber,
        audio_analyzer: AudioDynamicsAnalyzer,
        highlight_engine: HighlightEngine,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._twitch_api = twitch_api
        self._transcriber = transcriber
        self._audio_analyzer = audio_analyzer
        self._highlight_engine = highlight_engine

    async def process_vod_job(self, job_id: str) -> None:
        cache_dir = self._storage.create_vod_cache_dir(job_id)

        try:
            async with self._session_factory() as db:
                job = (
                    await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))
                ).scalar_one_or_none()
                if job is None:
                    return

                app_cfg = (
                    await db.execute(select(AppSettings).where(AppSettings.id == 1))
                ).scalar_one()

                job.status = JobStatus.running
                job.stage = "resolving_metadata"
                job.progress = 5.0
                job.started_at = datetime.now(timezone.utc)
                await db.commit()

                vod_url = job.source_url or ""
                range_start = float(job.range_start_sec or 0.0)
                range_end = float(job.range_end_sec) if job.range_end_sec is not None else None
                min_score_override = (job.params_json or {}).get("min_score_override")
                streamer_id = job.streamer_id

            # Шаг 1: Метаданные VOD
            vod_info = await self._twitch_api.resolve_vod_metadata(
                vod_url,
                client_id=app_cfg.twitch_client_id,
                client_secret=app_cfg.twitch_client_secret,
            )
            vod_id = vod_info.vod_id or parse_twitch_vod_id(vod_url) or ""
            effective_end = range_end or (vod_info.duration_seconds if vod_info.duration_seconds > 0 else None)

            # Шаг 2: Загрузка ТОЛЬКО аудиодорожки выбранного диапазона
            await self._set_job_progress(job_id, "downloading_audio", 15.0)
            audio_wav_path = cache_dir / "audio_16k.wav"
            await self._download_vod_audio_only(
                vod_url=vod_url,
                output_wav=audio_wav_path,
                range_start=range_start,
                range_end=effective_end,
            )

            # Шаг 3: Загрузка логов чата VOD (если это Twitch VOD)
            await self._set_job_progress(job_id, "downloading_chat", 30.0)
            chat_messages = (
                await fetch_vod_chat_logs(
                    vod_id,
                    range_start_sec=range_start,
                    range_end_sec=effective_end,
                )
                if vod_id
                else []
            )

            # Шаг 4: Транскрибация Whisper + Анализ аудиодинамики
            await self._set_job_progress(job_id, "transcribing", 45.0)
            transcript = await self._transcriber.transcribe(
                audio_wav_path,
                model_name=app_cfg.whisper_model,
                device=app_cfg.whisper_device,
                time_offset_sec=range_start,
            )

            await self._set_job_progress(job_id, "analyzing_audio", 60.0)
            audio_profile = await self._audio_analyzer.analyze_file(audio_wav_path)

            timeline_end = effective_end or (range_start + audio_profile.duration_sec)
            if timeline_end <= range_start + 5.0 and audio_profile.duration_sec > 5.0:
                timeline_end = range_start + audio_profile.duration_sec

            # Шаг 5: Поиск и оценка моментов в LLM + Smart Clipping
            await self._set_job_progress(job_id, "scoring_llm", 72.0)
            llm_cfg = LLMConfig(
                provider=app_cfg.llm_provider,
                api_key=app_cfg.llm_api_key,
                model=app_cfg.llm_model,
                base_url=app_cfg.llm_base_url,
            )
            hl_cfg = HighlightConfig(
                min_ai_score=int(min_score_override if min_score_override is not None else app_cfg.min_ai_score),
                min_clip_duration_sec=app_cfg.min_clip_duration_sec,
                max_clip_duration_sec=app_cfg.max_clip_duration_sec,
                context_pre_roll_sec=app_cfg.context_pre_roll_sec,
                preferred_categories=app_cfg.preferred_categories_json or [],
                category_weights=app_cfg.category_weights_json or {},
            )

            highlights = await self._highlight_engine.find_highlights(
                streamer_name=vod_info.user_name,
                transcript=transcript,
                audio_profile=audio_profile,
                chat_messages=chat_messages,
                llm_config=llm_cfg,
                highlight_cfg=hl_cfg,
                timeline_start_sec=range_start,
                timeline_end_sec=timeline_end,
                audio_offset_sec=range_start,
            )

            # Шаг 6: Точечная загрузка и вырезка видео ТОЛЬКО для найденных клипов
            await self._set_job_progress(job_id, "cutting_clips", 82.0)
            created_count = 0
            total_hl = max(1, len(highlights))
            stream_video_url = await self._resolve_video_stream_url(vod_url)

            for idx, hl in enumerate(highlights):
                clip_id = str(uuid.uuid4())
                raw_clip_path = cache_dir / f"{clip_id}.mp4"
                await self._download_and_cut_clip_segment(
                    vod_url=vod_url,
                    direct_stream_url=stream_video_url,
                    start_sec=hl.start_sec,
                    end_sec=hl.end_sec,
                    output_path=raw_clip_path,
                )

                clip_rel, thumb_rel, meta = await self._storage.register_clip_file(
                    raw_clip_path,
                    streamer_login=vod_info.user_login,
                    clip_id=clip_id,
                    move=True,
                )

                async with self._session_factory() as db:
                    clip_row = Clip(
                        id=clip_id,
                        streamer_id=streamer_id,
                        streamer_login=vod_info.user_login,
                        streamer_name=vod_info.user_name,
                        job_id=job_id,
                        source_type=ClipSourceType.VOD,
                        source_id=vod_id or vod_url,
                        source_url=vod_url,
                        title=hl.title,
                        reason=hl.reason,
                        category=hl.category,
                        ai_score=hl.ai_score,
                        llm_score=hl.llm_score,
                        chat_score=hl.chat_score,
                        audio_score=hl.audio_score,
                        peak_chat_rate=hl.peak_chat_rate,
                        peak_audio_rms=hl.peak_audio_rms,
                        transcript_excerpt=hl.transcript_excerpt,
                        words_json=hl.words_rebased,
                        source_start_sec=hl.start_sec,
                        source_end_sec=hl.end_sec,
                        duration_sec=meta.duration_sec,
                        width=meta.width,
                        height=meta.height,
                        file_rel_path=clip_rel,
                        thumbnail_rel_path=thumb_rel,
                        file_size_bytes=meta.file_size_bytes,
                        status=ClipStatus.new,
                    )
                    db.add(clip_row)
                    await db.commit()

                created_count += 1
                pct = 82.0 + (17.0 * (idx + 1) / total_hl)
                await self._set_job_progress(job_id, "cutting_clips", round(pct, 1), clips_found=created_count)

            async with self._session_factory() as db:
                job = (
                    await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))
                ).scalar_one_or_none()
                if job:
                    job.status = JobStatus.completed
                    job.stage = "done"
                    job.progress = 100.0
                    job.clips_found = created_count
                    job.finished_at = datetime.now(timezone.utc)
                    await db.commit()

        except Exception as exc:
            logger.exception("Ошибка анализа VOD job=%s: %s", job_id, exc)
            async with self._session_factory() as db:
                job = (
                    await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))
                ).scalar_one_or_none()
                if job:
                    job.status = JobStatus.failed
                    job.stage = "failed"
                    job.error_message = str(exc)[:1000]
                    job.finished_at = datetime.now(timezone.utc)
                    await db.commit()
        finally:
            self._storage.cleanup_vod_cache(job_id)

    async def _set_job_progress(
        self,
        job_id: str,
        stage: str,
        progress: float,
        *,
        clips_found: Optional[int] = None,
    ) -> None:
        async with self._session_factory() as db:
            job = (
                await db.execute(select(AnalysisJob).where(AnalysisJob.id == job_id))
            ).scalar_one_or_none()
            if job:
                job.stage = stage
                job.progress = progress
                job.worker_heartbeat_at = datetime.now(timezone.utc)
                if clips_found is not None:
                    job.clips_found = clips_found
                await db.commit()

    async def _resolve_stream_url_by_format(self, vod_url: str, fmt_selector: str) -> Optional[str]:
        cfg = get_settings()
        proc = await asyncio.create_subprocess_exec(
            cfg.ytdlp_bin,
            "-g",
            "-f",
            fmt_selector,
            "--no-playlist",
            "--no-warnings",
            vod_url,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        if proc.returncode != 0:
            return None
        lines = [ln.strip() for ln in stdout.decode("utf-8", errors="ignore").splitlines() if ln.strip()]
        return lines[0] if len(lines) == 1 else None

    async def _resolve_video_stream_url(self, vod_url: str) -> Optional[str]:
        return await self._resolve_stream_url_by_format(vod_url, "best[height<=1080]/best")

    async def _download_vod_audio_only(
        self,
        *,
        vod_url: str,
        output_wav: Path,
        range_start: float,
        range_end: Optional[float],
    ) -> None:
        cfg = get_settings()
        # Быстрый путь: прямой HLS seek в аудиопотоке (без скачивания видео)
        audio_url = await self._resolve_stream_url_by_format(vod_url, "audio_only/bestaudio/best")
        if audio_url:
            cmd = [cfg.ffmpeg_bin, "-y", "-loglevel", "warning"]
            if range_start > 0:
                cmd.extend(["-ss", f"{range_start:.3f}"])
            cmd.extend(["-i", audio_url])
            if range_end is not None and range_end > range_start:
                cmd.extend(["-t", f"{range_end - range_start:.3f}"])
            cmd.extend(["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(output_wav)])
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, _ = await proc.communicate()
            if proc.returncode == 0 and output_wav.exists() and output_wav.stat().st_size > 3200:
                return

        # Резервный путь через yt-dlp --download-sections (только аудио)
        raw_tpl = str(output_wav.parent / "raw_audio.%(ext)s")
        yt_cmd = [
            cfg.ytdlp_bin,
            "-f",
            "audio_only/bestaudio/best",
            "--no-playlist",
            "--no-warnings",
            "-o",
            raw_tpl,
        ]
        if range_end is not None and range_end > range_start:
            yt_cmd.extend(["--download-sections", f"*{range_start:.1f}-{range_end:.1f}"])
        elif range_start > 0:
            yt_cmd.extend(["--download-sections", f"*{range_start:.1f}-inf"])
        yt_cmd.append(vod_url)

        yt_proc = await asyncio.create_subprocess_exec(
            *yt_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, yt_err = await yt_proc.communicate()
        if yt_proc.returncode != 0:
            raise RuntimeError(
                f"Не удалось скачать аудио VOD: {yt_err.decode('utf-8', errors='ignore')[-400:]}"
            )

        downloaded = next(
            (p for p in output_wav.parent.glob("raw_audio.*") if p.is_file()),
            None,
        )
        if not downloaded:
            raise RuntimeError("yt-dlp завершился без создания аудиофайла.")

        ff_proc = await asyncio.create_subprocess_exec(
            cfg.ffmpeg_bin,
            "-y",
            "-i",
            str(downloaded),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(output_wav),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, ff_err = await ff_proc.communicate()
        downloaded.unlink(missing_ok=True)
        if ff_proc.returncode != 0 or not output_wav.exists():
            raise RuntimeError(
                f"Не удалось декодировать аудио VOD в WAV: {ff_err.decode('utf-8', errors='ignore')[-400:]}"
            )

    async def _download_and_cut_clip_segment(
        self,
        *,
        vod_url: str,
        direct_stream_url: Optional[str],
        start_sec: float,
        end_sec: float,
        output_path: Path,
    ) -> None:
        cfg = get_settings()
        duration = max(3.0, end_sec - start_sec)

        if direct_stream_url:
            cmd = [
                cfg.ffmpeg_bin,
                "-y",
                "-loglevel",
                "warning",
                "-ss",
                f"{start_sec:.3f}",
                "-i",
                direct_stream_url,
                "-t",
                f"{duration:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, _ = await proc.communicate()
            if proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 1024:
                return

        # Резервный путь через yt-dlp --download-sections (только целевой сегмент)
        tmp_tpl = str(output_path.with_suffix(".%(ext)s"))
        yt_cmd = [
            cfg.ytdlp_bin,
            "-f",
            "best[height<=1080]/best",
            "--no-playlist",
            "--download-sections",
            f"*{start_sec:.2f}-{end_sec:.2f}",
            "--force-keyframes-at-cuts",
            "--remux-video",
            "mp4",
            "-o",
            tmp_tpl,
            vod_url,
        ]
        yt_proc = await asyncio.create_subprocess_exec(
            *yt_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, yt_err = await yt_proc.communicate()
        if yt_proc.returncode != 0 or not output_path.exists():
            raise RuntimeError(
                f"Не удалось вырезать фрагмент VOD [{start_sec:.1f}-{end_sec:.1f}]: "
                f"{yt_err.decode('utf-8', errors='ignore')[-400:]}"
            )
