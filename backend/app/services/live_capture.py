from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db.models import (
    AppSettings,
    Clip,
    ClipSourceType,
    ClipStatus,
    LiveSession,
    LiveSessionStatus,
    Streamer,
)
from app.services.audio_dynamics import AudioDynamicsAnalyzer
from app.services.chat_monitor import LiveChatMonitor
from app.services.highlight_engine import HighlightConfig, HighlightEngine
from app.services.llm_evaluator import LLMConfig
from app.services.storage import StorageManager

logger = logging.getLogger(__name__)

SEGMENT_DURATION_SEC = 10


@dataclass(slots=True)
class BufferSegmentInfo:
    filename: str
    path: Path
    start_sec: float
    end_sec: float
    duration_sec: float


class LiveCaptureWorker:
    """
    Управляет Live-мониторингом одного стримера:
    - Streamlink -> FFmpeg кольцевой буфер (последние N минут в TS-сегментах);
    - Параллельный Twitch IRC WebSocket чат-монитор;
    - Периодический AI-анализ свежего окна и вырезание клипов без потери контекста;
    - Обработка обрывов стрима и автоочистка отработанных сегментов буфера.
    """

    def __init__(
        self,
        *,
        streamer_id: int,
        streamer_login: str,
        streamer_name: str,
        stream_id: Optional[str],
        session_factory: async_sessionmaker[AsyncSession],
        storage: StorageManager,
        transcriber: object,
        highlight_engine: HighlightEngine,
        audio_analyzer: AudioDynamicsAnalyzer,
    ) -> None:
        self.session_id = str(uuid.uuid4())
        self.streamer_id = streamer_id
        self.streamer_login = streamer_login.lower()
        self.streamer_name = streamer_name
        self.stream_id = stream_id

        self._session_factory = session_factory
        self._storage = storage
        self._transcriber = transcriber
        self._highlight_engine = highlight_engine
        self._audio_analyzer = audio_analyzer

        self.buffer_dir = self._storage.create_session_buffer_dir(self.session_id)
        self.chat_monitor = LiveChatMonitor(self.streamer_login, retention_minutes=25)

        self._stop_event = asyncio.Event()
        self._main_task: Optional[asyncio.Task[None]] = None
        self._segments: list[BufferSegmentInfo] = []
        self._cumulative_sec: float = 0.0
        self._seen_files: set[str] = set()
        self._protected_files: set[str] = set()
        self._clipped_intervals: list[tuple[float, float]] = []
        self._seen_clip_urls: set[str] = set()
        self._last_analyzed_end_sec: float = 0.0
        self._clips_created: int = 0

    @property
    def is_running(self) -> bool:
        return self._main_task is not None and not self._main_task.done()

    async def start(self) -> None:
        async with self._session_factory() as db:
            row = LiveSession(
                id=self.session_id,
                streamer_id=self.streamer_id,
                twitch_stream_id=self.stream_id,
                status=LiveSessionStatus.starting,
                buffer_dir=str(self.buffer_dir),
            )
            db.add(row)
            await db.commit()

        self.chat_monitor.start()
        self._main_task = asyncio.create_task(self._run(), name=f"live-{self.streamer_login}")

    async def stop(self) -> None:
        self._stop_event.set()
        await self.chat_monitor.stop()
        if self._main_task and not self._main_task.done():
            self._main_task.cancel()
            try:
                await self._main_task
            except asyncio.CancelledError:
                pass
        await self._finalize_session(LiveSessionStatus.stopped)
        self._storage.cleanup_buffer_dir(self.session_id)

    async def _run(self) -> None:
        capture_task = asyncio.create_task(self._capture_loop(), name=f"cap-{self.streamer_login}")
        analysis_task = asyncio.create_task(self._analysis_loop(), name=f"ai-{self.streamer_login}")
        try:
            await self._stop_event.wait()
        except asyncio.CancelledError:
            pass
        finally:
            capture_task.cancel()
            analysis_task.cancel()
            await asyncio.gather(capture_task, analysis_task, return_exceptions=True)

    async def _capture_loop(self) -> None:
        """Держит поток Streamlink | FFmpeg в рабочем состоянии с авто-переподключением."""
        cfg = get_settings()
        backoff = 3.0

        while not self._stop_event.is_set():
            streamlink_proc: Optional[asyncio.subprocess.Process] = None
            ffmpeg_proc: Optional[asyncio.subprocess.Process] = None
            pump_task: Optional[asyncio.Task[None]] = None

            try:
                channel_url = f"https://www.twitch.tv/{self.streamer_login}"
                seg_pattern = str(self.buffer_dir / "seg_%06d.ts")

                streamlink_proc = await asyncio.create_subprocess_exec(
                    cfg.streamlink_bin,
                    "--twitch-disable-ads",
                    "--retry-streams",
                    "3",
                    "--stdout",
                    channel_url,
                    "best",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                ffmpeg_proc = await asyncio.create_subprocess_exec(
                    cfg.ffmpeg_bin,
                    "-y",
                    "-loglevel",
                    "warning",
                    "-f",
                    "mpegts",
                    "-i",
                    "pipe:0",
                    "-c",
                    "copy",
                    "-f",
                    "segment",
                    "-segment_time",
                    str(SEGMENT_DURATION_SEC),
                    "-segment_format",
                    "mpegts",
                    "-reset_timestamps",
                    "1",
                    seg_pattern,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )

                await self._update_session_status(LiveSessionStatus.capturing, error=None)
                backoff = 3.0

                async def _pump_stdout() -> None:
                    assert streamlink_proc and streamlink_proc.stdout
                    assert ffmpeg_proc and ffmpeg_proc.stdin
                    try:
                        while not self._stop_event.is_set():
                            chunk = await streamlink_proc.stdout.read(65536)
                            if not chunk:
                                break
                            ffmpeg_proc.stdin.write(chunk)
                            await ffmpeg_proc.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    finally:
                        try:
                            ffmpeg_proc.stdin.close()
                        except Exception:
                            pass

                pump_task = asyncio.create_task(_pump_stdout())
                # Периодически сканируем буфер и обрезаем старые сегменты пока процессы живы
                while not self._stop_event.is_set():
                    if streamlink_proc.returncode is not None or ffmpeg_proc.returncode is not None:
                        break
                    await self._refresh_buffer_index()
                    await asyncio.sleep(5.0)

                if pump_task and not pump_task.done():
                    await asyncio.gather(pump_task, return_exceptions=True)

                if not self._stop_event.is_set():
                    sl_err = ""
                    if streamlink_proc.stderr:
                        raw_err = await streamlink_proc.stderr.read()
                        sl_err = raw_err.decode("utf-8", errors="ignore").strip()[-300:]
                    logger.warning(
                        "Live-поток %s прервался (%s). Переподключение через %.1fs",
                        self.streamer_login,
                        sl_err or "EOF",
                        backoff,
                    )
                    await self._update_session_status(
                        LiveSessionStatus.reconnecting,
                        error=sl_err or "Ожидание переподключения к потоку",
                    )
                    await asyncio.sleep(backoff)
                    backoff = min(30.0, backoff * 1.6)

            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Ошибка захвата Live-потока %s: %s", self.streamer_login, exc)
                await self._update_session_status(LiveSessionStatus.reconnecting, error=str(exc))
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 1.6)
            finally:
                for proc in (streamlink_proc, ffmpeg_proc):
                    if proc and proc.returncode is None:
                        try:
                            proc.terminate()
                            await asyncio.wait_for(proc.wait(), timeout=3.0)
                        except Exception:
                            proc.kill()

    async def _refresh_buffer_index(self) -> None:
        """Индексирует завершенные сегменты и удаляет устаревшие за пределами кольцевого буфера."""
        ring_minutes = 15
        async with self._session_factory() as db:
            cfg_row = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one_or_none()
            if cfg_row:
                ring_minutes = cfg_row.ring_buffer_minutes

        max_segments = max(12, int((ring_minutes * 60) / SEGMENT_DURATION_SEC))

        ts_files = sorted(self.buffer_dir.glob("seg_*.ts"), key=lambda p: p.name)
        # Последний файл еще пишется FFmpeg -> завершенными считаем все кроме последнего
        completed_files = ts_files[:-1] if len(ts_files) > 1 else []
        for seg_path in completed_files:
            if seg_path.name in self._seen_files:
                continue
            self._seen_files.add(seg_path.name)
            try:
                meta = await self._storage.probe_media(seg_path)
                dur = meta.duration_sec if meta.duration_sec > 0 else float(SEGMENT_DURATION_SEC)
            except Exception:
                dur = float(SEGMENT_DURATION_SEC)
            start_s = self._cumulative_sec
            end_s = start_s + dur
            self._cumulative_sec = end_s
            self._segments.append(
                BufferSegmentInfo(
                    filename=seg_path.name,
                    path=seg_path,
                    start_sec=start_s,
                    end_sec=end_s,
                    duration_sec=dur,
                )
            )

        count, total_bytes = self._storage.trim_ring_buffer(
            self.buffer_dir,
            max_segments=max_segments,
            protected_names=self._protected_files,
        )
        existing_names = {p.name for p in self.buffer_dir.glob("seg_*.ts")}
        self._segments = [s for s in self._segments if s.filename in existing_names]
        buf_duration = sum(s.duration_sec for s in self._segments)

        async with self._session_factory() as db:
            sess = (
                await db.execute(select(LiveSession).where(LiveSession.id == self.session_id))
            ).scalar_one_or_none()
            if sess:
                sess.buffer_segments_count = count
                sess.buffer_duration_sec = round(buf_duration, 1)
                sess.buffer_size_bytes = total_bytes
                sess.chat_connected = self.chat_monitor.connected
                sess.chat_msg_rate = self.chat_monitor.current_rate()
                sess.clips_created = self._clips_created
                await db.commit()

    async def _analysis_loop(self) -> None:
        """Каждые 60 секунд анализирует свежее 110-секундное окно кольцевого буфера."""
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(8.0)
                if self._stop_event.is_set():
                    break

                # Быстрый импорт клипов Twitch, которые зрители скинули в чат (без ожидания 60с)
                recent_chat = self.chat_monitor.get_messages_snapshot()
                for clip_url in self.chat_monitor.extract_clip_urls(recent_chat):
                    if clip_url not in self._seen_clip_urls:
                        self._seen_clip_urls.add(clip_url)
                        temp_dir = self.buffer_dir / "_work"
                        temp_dir.mkdir(parents=True, exist_ok=True)
                        try:
                            await self._import_twitch_chat_clip(clip_url, temp_dir)
                        except Exception as exc:
                            logger.debug("Ошибка импорта клипа из чата %s: %s", clip_url, exc)

                await self._refresh_buffer_index()
                if len(self._segments) < 4:
                    continue

                latest_end = self._segments[-1].end_sec
                # Ждем накопления не менее 55 секунд нового эфира с прошлого скана
                if latest_end - self._last_analyzed_end_sec < 55.0:
                    continue

                window_end = latest_end
                window_start = max(self._segments[0].start_sec, window_end - 115.0)
                target_segs = [
                    s for s in self._segments if s.end_sec > window_start and s.start_sec < window_end
                ]
                if len(target_segs) < 3:
                    continue

                # Защищаем выбранные сегменты от удаления из буфера на время анализа и вырезки
                self._protected_files = {s.filename for s in target_segs}
                try:
                    await self._analyze_window_segments(target_segs)
                    self._last_analyzed_end_sec = window_end
                finally:
                    self._protected_files.clear()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Ошибка Live AI-цикла для %s: %s", self.streamer_login, exc)

    async def _analyze_window_segments(self, segments: list[BufferSegmentInfo]) -> None:
        async with self._session_factory() as db:
            app_cfg = (await db.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()

        if app_cfg.llm_provider.value != "ollama" and not app_cfg.llm_api_key:
            # Без LLM-ключа продолжаем буферизацию, но пропускаем LLM-скоринг до настройки
            return

        win_start = segments[0].start_sec
        win_end = segments[-1].end_sec

        temp_dir = self.buffer_dir / "_work"
        temp_dir.mkdir(parents=True, exist_ok=True)
        concat_list = temp_dir / f"concat_{uuid.uuid4().hex[:6]}.txt"
        merged_ts = temp_dir / f"win_{uuid.uuid4().hex[:6]}.ts"
        wav_path = temp_dir / f"win_{uuid.uuid4().hex[:6]}.wav"

        try:
            chat_msgs_all = self.chat_monitor.get_messages_snapshot(win_start, win_end)
            for clip_url in self.chat_monitor.extract_clip_urls(chat_msgs_all):
                if clip_url not in self._seen_clip_urls:
                    self._seen_clip_urls.add(clip_url)
                    await self._import_twitch_chat_clip(clip_url, temp_dir)
        except Exception as exc:
            logger.debug("Ошибка импорта клипа из чата: %s", exc)

        try:
            lines = [f"file '{s.path.resolve().as_posix()}'" for s in segments]
            concat_list.write_text("\n".join(lines), encoding="utf-8")

            await self._run_cmd(
                [
                    get_settings().ffmpeg_bin,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list),
                    "-c",
                    "copy",
                    str(merged_ts),
                ]
            )
            await self._run_cmd(
                [
                    get_settings().ffmpeg_bin,
                    "-y",
                    "-i",
                    str(merged_ts),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(wav_path),
                ]
            )

            transcript = await self._transcriber.transcribe(
                wav_path,
                model_name=app_cfg.whisper_model,
                device=app_cfg.whisper_device,
                time_offset_sec=win_start,
            )
            audio_profile = await self._audio_analyzer.analyze_file(wav_path)
            chat_msgs = self.chat_monitor.get_messages_snapshot(win_start, win_end)

            llm_cfg = LLMConfig(
                provider=app_cfg.llm_provider,
                api_key=app_cfg.llm_api_key,
                model=app_cfg.llm_model,
                base_url=app_cfg.llm_base_url,
            )
            hl_cfg = HighlightConfig(
                min_ai_score=app_cfg.min_ai_score,
                min_clip_duration_sec=app_cfg.min_clip_duration_sec,
                max_clip_duration_sec=app_cfg.max_clip_duration_sec,
                context_pre_roll_sec=app_cfg.context_pre_roll_sec,
                preferred_categories=app_cfg.preferred_categories_json or [],
                category_weights=app_cfg.category_weights_json or {},
            )

            highlights = await self._highlight_engine.find_highlights(
                streamer_name=self.streamer_name,
                transcript=transcript,
                audio_profile=audio_profile,
                chat_messages=chat_msgs,
                llm_config=llm_cfg,
                highlight_cfg=hl_cfg,
                timeline_start_sec=win_start,
                timeline_end_sec=win_end,
                audio_offset_sec=win_start,
            )

            for hl in highlights:
                if self._overlaps_existing_clip(hl.start_sec, hl.end_sec):
                    continue

                clip_id = str(uuid.uuid4())
                raw_mp4 = temp_dir / f"{clip_id}.mp4"
                rel_start = max(0.0, hl.start_sec - win_start)
                clip_dur = max(5.0, hl.end_sec - hl.start_sec)

                await self._run_cmd(
                    [
                        get_settings().ffmpeg_bin,
                        "-y",
                        "-ss",
                        f"{rel_start:.3f}",
                        "-i",
                        str(merged_ts),
                        "-t",
                        f"{clip_dur:.3f}",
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
                        str(raw_mp4),
                    ]
                )

                clip_rel, thumb_rel, meta = await self._storage.register_clip_file(
                    raw_mp4,
                    streamer_login=self.streamer_login,
                    clip_id=clip_id,
                    move=True,
                )

                async with self._session_factory() as db:
                    clip_row = Clip(
                        id=clip_id,
                        streamer_id=self.streamer_id,
                        streamer_login=self.streamer_login,
                        streamer_name=self.streamer_name,
                        source_type=ClipSourceType.LIVE,
                        source_id=self.stream_id or self.session_id,
                        source_url=f"https://www.twitch.tv/{self.streamer_login}",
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
                    sess = (
                        await db.execute(select(LiveSession).where(LiveSession.id == self.session_id))
                    ).scalar_one_or_none()
                    if sess:
                        sess.last_analysis_at = datetime.now(timezone.utc)
                        sess.clips_created += 1
                    await db.commit()

                self._clipped_intervals.append((hl.start_sec, hl.end_sec))
                self._clips_created += 1
                logger.info(
                    "LIVE клип создан: [%s] '%s' (%d/100)",
                    self.streamer_login,
                    hl.title,
                    hl.ai_score,
                )
        finally:
            for p in (concat_list, merged_ts, wav_path):
                p.unlink(missing_ok=True)

    async def _import_twitch_chat_clip(self, clip_url: str, temp_dir: Path) -> None:
        """Скачивает клип Twitch, которым поделились в чате во время эфира, и сохраняет в Нарезки."""
        cfg = get_settings()
        clip_id = str(uuid.uuid4())
        out_path = temp_dir / f"chatclip_{clip_id}.mp4"
        info_json_path = out_path.with_suffix(".info.json")
        await self._run_cmd(
            [
                cfg.ytdlp_bin,
                "-f",
                "best[vcodec^=avc1][height<=1080]/best[height<=1080]/best",
                "--remux-video",
                "mp4",
                "--write-info-json",
                "--no-warnings",
                "-o",
                str(out_path),
                clip_url,
            ]
        )
        clip_title = f"Клип со стрима {self.streamer_name}"
        if info_json_path.exists():
            try:
                import json

                info_data = json.loads(info_json_path.read_text(encoding="utf-8", errors="ignore"))
                raw_title = str(info_data.get("title") or "").strip()
                if raw_title:
                    clip_title = raw_title[:200]
            except Exception:
                pass
            finally:
                info_json_path.unlink(missing_ok=True)

        if not out_path.exists() or out_path.stat().st_size < 1024:
            return

        clip_rel, thumb_rel, meta = await self._storage.register_clip_file(
            out_path,
            streamer_login=self.streamer_login,
            clip_id=clip_id,
            move=True,
        )
        async with self._session_factory() as db:
            from app.db.models import ClipCategory

            db.add(
                Clip(
                    id=clip_id,
                    streamer_id=self.streamer_id,
                    streamer_login=self.streamer_login,
                    streamer_name=self.streamer_name,
                    source_type=ClipSourceType.LIVE,
                    source_id=self.stream_id or self.session_id,
                    source_url=clip_url,
                    title=clip_title,
                    reason="Зрители создали и отправили этот клип в чат во время прямого эфира.",
                    category=ClipCategory.highlight,
                    ai_score=85,
                    duration_sec=meta.duration_sec,
                    width=meta.width,
                    height=meta.height,
                    file_rel_path=clip_rel,
                    thumbnail_rel_path=thumb_rel,
                    file_size_bytes=meta.file_size_bytes,
                    status=ClipStatus.new,
                )
            )
            await db.commit()
        self._clips_created += 1

    def _overlaps_existing_clip(self, start_sec: float, end_sec: float) -> bool:
        for prev_s, prev_e in self._clipped_intervals[-30:]:
            overlap = min(prev_e, end_sec) - max(prev_s, start_sec)
            if overlap > 6.0:
                return True
        return False

    async def _update_session_status(
        self,
        status: LiveSessionStatus,
        *,
        error: Optional[str] = None,
    ) -> None:
        async with self._session_factory() as db:
            sess = (
                await db.execute(select(LiveSession).where(LiveSession.id == self.session_id))
            ).scalar_one_or_none()
            if sess:
                sess.status = status
                sess.error_message = error
                await db.commit()

    async def _finalize_session(self, status: LiveSessionStatus) -> None:
        async with self._session_factory() as db:
            sess = (
                await db.execute(select(LiveSession).where(LiveSession.id == self.session_id))
            ).scalar_one_or_none()
            if sess:
                sess.status = status
                sess.chat_connected = False
                sess.ended_at = datetime.now(timezone.utc)
                await db.commit()

    @staticmethod
    async def _run_cmd(cmd: list[str]) -> None:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"Command failed ({cmd[0]}): {err[-400:]}")
