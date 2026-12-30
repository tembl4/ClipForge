from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Clip, ClipStatus

logger = logging.getLogger(__name__)

SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def sanitize_slug(value: str, fallback: str = "clip") -> str:
    cleaned = SAFE_SLUG_RE.sub("_", value.strip().lower()).strip("_")
    return cleaned[:64] or fallback


@dataclass(slots=True)
class MediaMetadata:
    duration_sec: float
    width: int
    height: int
    fps: float
    has_audio: bool
    file_size_bytes: int


@dataclass(slots=True)
class StorageBreakdown:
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


class StorageSecurityError(ValueError):
    """Исключение при попытке доступа за пределы управляемого хранилища."""


class StorageManager:
    """
    Управляемое внутреннее медиахранилище.

    Гарантирует, что клипы, превью, кольцевой буфер и временные файлы VOD
    хранятся исключительно внутри изолированной директории STORAGE_DIR,
    и никогда не записываются автоматически в пользовательские Загрузки/Рабочий стол.
    """

    MANAGED_SUBDIRS = (
        "clips",
        "vertical",
        "thumbnails",
        "ring_buffer",
        "vod_cache",
        "exports",
    )

    def __init__(self, root_dir: Path | str | None = None) -> None:
        settings = get_settings()
        self.root = Path(root_dir) if root_dir is not None else settings.storage_path
        self.root = self.root.resolve()
        self._ffmpeg_bin = settings.ffmpeg_bin
        self._ffprobe_bin = settings.ffprobe_bin
        self._assert_safe_root()
        self.ensure_layout()

    def _assert_safe_root(self) -> None:
        home = Path.home().resolve()
        forbidden = {home / "Downloads", home / "Desktop", home / "Загрузки", home / "Рабочий стол"}
        if self.root in forbidden:
            raise StorageSecurityError(
                f"Запрещено использовать пользовательскую папку {self.root} как внутреннее хранилище."
            )

    def ensure_layout(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in self.MANAGED_SUBDIRS:
            (self.root / sub).mkdir(parents=True, exist_ok=True)

    @property
    def clips_dir(self) -> Path:
        return self.root / "clips"

    @property
    def vertical_dir(self) -> Path:
        return self.root / "vertical"

    @property
    def thumbnails_dir(self) -> Path:
        return self.root / "thumbnails"

    @property
    def ring_buffer_dir(self) -> Path:
        return self.root / "ring_buffer"

    @property
    def vod_cache_dir(self) -> Path:
        return self.root / "vod_cache"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    def resolve_safe_path(self, rel_path: str) -> Path:
        if not rel_path:
            raise StorageSecurityError("Пустой относительный путь.")
        candidate = (self.root / rel_path).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise StorageSecurityError(f"Попытка выхода за пределы хранилища: {rel_path}") from exc
        return candidate

    def create_session_buffer_dir(self, session_id: str) -> Path:
        safe_id = sanitize_slug(session_id, "session")
        target = self.ring_buffer_dir / safe_id
        target.mkdir(parents=True, exist_ok=True)
        return target

    def create_vod_cache_dir(self, job_id: str) -> Path:
        safe_id = sanitize_slug(job_id, "vodjob")
        target = self.vod_cache_dir / safe_id
        target.mkdir(parents=True, exist_ok=True)
        return target

    def create_temp_export_path(self, suffix: str = ".zip") -> Path:
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        return self.exports_dir / f"export_{uuid.uuid4().hex}{suffix}"

    async def probe_media(self, file_path: Path) -> MediaMetadata:
        if not file_path.exists():
            raise FileNotFoundError(f"Медиафайл не найден: {file_path}")
        size_bytes = file_path.stat().st_size
        if size_bytes <= 0:
            raise ValueError(f"Медиафайл пустой: {file_path}")

        cmd = [
            self._ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"ffprobe завершился с ошибкой ({proc.returncode}): {err}")

        payload = json.loads(stdout.decode("utf-8", errors="replace"))
        fmt = payload.get("format", {})
        streams = payload.get("streams", [])

        duration = float(fmt.get("duration") or 0.0)
        width = 0
        height = 0
        fps = 30.0
        has_audio = False

        for stream in streams:
            codec_type = stream.get("codec_type")
            if codec_type == "video" and width == 0:
                width = int(stream.get("width") or 0)
                height = int(stream.get("height") or 0)
                if duration <= 0.0 and stream.get("duration"):
                    duration = float(stream["duration"])
                rate_str = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "30/1"
                if "/" in rate_str:
                    num_s, den_s = rate_str.split("/", 1)
                    try:
                        den = float(den_s)
                        if den > 0:
                            fps = round(float(num_s) / den, 2)
                    except ValueError:
                        pass
            elif codec_type == "audio":
                has_audio = True

        return MediaMetadata(
            duration_sec=round(duration, 3),
            width=width or 1920,
            height=height or 1080,
            fps=fps if fps > 0 else 30.0,
            has_audio=has_audio,
            file_size_bytes=size_bytes,
        )

    async def generate_thumbnail(
        self,
        video_path: Path,
        output_path: Path,
        timestamp_sec: Optional[float] = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        seek_sec = max(0.0, timestamp_sec if timestamp_sec is not None else 1.5)
        cmd = [
            self._ffmpeg_bin,
            "-y",
            "-ss",
            f"{seek_sec:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            "scale=720:-2",
            "-q:v",
            "3",
            str(output_path),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
            # Fallback: первый кадр с 0 сек если seek оказался за пределами короткого клипа
            fallback_cmd = [
                self._ffmpeg_bin,
                "-y",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=720:-2",
                "-q:v",
                "4",
                str(output_path),
            ]
            fb_proc = await asyncio.create_subprocess_exec(
                *fallback_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, fb_err = await fb_proc.communicate()
            if fb_proc.returncode != 0 or not output_path.exists():
                msg = (fb_err or stderr).decode("utf-8", errors="ignore")
                raise RuntimeError(f"Не удалось создать превью для {video_path.name}: {msg}")
        return output_path

    def _atomic_place_file(self, src_path: Path, dst_path: Path, move: bool) -> None:
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dst_path.with_suffix(f".tmp_{uuid.uuid4().hex[:8]}{dst_path.suffix}")
        try:
            if move:
                shutil.move(str(src_path), str(tmp_path))
            else:
                shutil.copy2(str(src_path), str(tmp_path))
            tmp_path.replace(dst_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    async def register_clip_file(
        self,
        src_path: Path,
        streamer_login: str,
        clip_id: str,
        *,
        move: bool = True,
        thumb_timestamp_sec: Optional[float] = None,
        generate_thumb: bool = True,
    ) -> tuple[str, Optional[str], MediaMetadata]:
        """Регистрирует готовый MP4 клип во внутреннем хранилище и создает превью."""
        if not src_path.exists() or src_path.stat().st_size == 0:
            raise FileNotFoundError(f"Исходный клип отсутствует или пуст: {src_path}")

        safe_login = sanitize_slug(streamer_login, "streamer")
        safe_clip = sanitize_slug(clip_id, uuid.uuid4().hex)

        dst_clip = self.clips_dir / safe_login / f"{safe_clip}.mp4"
        await asyncio.to_thread(self._atomic_place_file, src_path, dst_clip, move)

        metadata = await self.probe_media(dst_clip)
        clip_rel = dst_clip.relative_to(self.root).as_posix()

        thumb_rel: Optional[str] = None
        if generate_thumb:
            dst_thumb = self.thumbnails_dir / safe_login / f"{safe_clip}.jpg"
            target_ts = (
                thumb_timestamp_sec
                if thumb_timestamp_sec is not None
                else max(0.2, min(metadata.duration_sec * 0.25, metadata.duration_sec - 0.1))
            )
            try:
                await self.generate_thumbnail(dst_clip, dst_thumb, timestamp_sec=target_ts)
                thumb_rel = dst_thumb.relative_to(self.root).as_posix()
            except Exception as exc:
                logger.warning("Thumbnail generation failed for %s: %s", clip_id, exc)

        return clip_rel, thumb_rel, metadata

    async def register_vertical_clip(
        self,
        src_path: Path,
        streamer_login: str,
        clip_id: str,
        *,
        move: bool = True,
    ) -> tuple[str, int]:
        if not src_path.exists() or src_path.stat().st_size == 0:
            raise FileNotFoundError(f"Вертикальный клип отсутствует или пуст: {src_path}")

        safe_login = sanitize_slug(streamer_login, "streamer")
        safe_clip = sanitize_slug(clip_id, uuid.uuid4().hex)
        dst_path = self.vertical_dir / safe_login / f"{safe_clip}_9x16.mp4"
        await asyncio.to_thread(self._atomic_place_file, src_path, dst_path, move)

        rel_path = dst_path.relative_to(self.root).as_posix()
        return rel_path, dst_path.stat().st_size

    def _remove_file_and_empty_parent(self, rel_path: Optional[str], stop_at: Path) -> None:
        if not rel_path:
            return
        try:
            abs_path = self.resolve_safe_path(rel_path)
        except StorageSecurityError:
            return
        if abs_path.exists() and abs_path.is_file():
            try:
                abs_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Не удалось сразу удалить файл %s (возможно занят плеером): %s", abs_path, exc)
        parent = abs_path.parent
        while parent != stop_at and parent != self.root:
            try:
                if parent.exists() and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
                else:
                    break
            except OSError:
                break

    def delete_clip_assets(
        self,
        file_rel_path: Optional[str],
        thumbnail_rel_path: Optional[str],
        vertical_rel_path: Optional[str] = None,
    ) -> None:
        self._remove_file_and_empty_parent(file_rel_path, self.clips_dir)
        self._remove_file_and_empty_parent(thumbnail_rel_path, self.thumbnails_dir)
        self._remove_file_and_empty_parent(vertical_rel_path, self.vertical_dir)

    def cleanup_buffer_dir(self, session_id: str) -> None:
        target = self.ring_buffer_dir / sanitize_slug(session_id, "session")
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

    def cleanup_vod_cache(self, job_id: str) -> None:
        target = self.vod_cache_dir / sanitize_slug(job_id, "vodjob")
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

    def trim_ring_buffer(
        self,
        session_dir: Path,
        max_segments: int,
        protected_names: Optional[set[str]] = None,
    ) -> tuple[int, int]:
        """Удаляет устаревшие TS-сегменты кольцевого буфера, возвращая (осталось файлов, байт)."""
        if not session_dir.exists():
            return 0, 0
        protected = protected_names or set()
        segments = sorted(
            (p for p in session_dir.glob("*.ts") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
        )
        if len(segments) > max_segments:
            excess = len(segments) - max_segments
            removed = 0
            for seg in segments:
                if removed >= excess:
                    break
                if seg.name in protected:
                    continue
                try:
                    seg.unlink(missing_ok=True)
                    removed += 1
                except OSError as exc:
                    logger.debug("Не удалось удалить старый сегмент %s: %s", seg, exc)

        remaining = [p for p in session_dir.glob("*.ts") if p.is_file()]
        total_bytes = sum(p.stat().st_size for p in remaining)
        return len(remaining), total_bytes

    def create_batch_zip(self, entries: Iterable[tuple[Path, str]]) -> Path:
        """
        Создает временный ZIP-архив для пакетного скачивания выбранных клипов.
        Используется ZIP_STORED для мгновенной упаковки уже сжатого H.264 видео.
        """
        zip_path = self.create_temp_export_path(".zip")
        used_names: set[str] = set()

        with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_STORED) as zf:
            for src_path, desired_name in entries:
                if not src_path.exists():
                    continue
                arcname = desired_name
                stem = Path(desired_name).stem
                ext = Path(desired_name).suffix or ".mp4"
                counter = 2
                while arcname in used_names:
                    arcname = f"{stem}_{counter}{ext}"
                    counter += 1
                used_names.add(arcname)
                zf.write(src_path, arcname=arcname)

        return zip_path

    def cleanup_stale_temp_files(
        self,
        *,
        export_max_age_sec: int = 3600,
        vod_cache_max_age_sec: int = 86400,
    ) -> int:
        now = time.time()
        removed = 0

        if self.exports_dir.exists():
            for item in self.exports_dir.iterdir():
                if item.is_file() and (now - item.stat().st_mtime) > export_max_age_sec:
                    item.unlink(missing_ok=True)
                    removed += 1

        if self.vod_cache_dir.exists():
            for folder in self.vod_cache_dir.iterdir():
                if folder.is_dir() and (now - folder.stat().st_mtime) > vod_cache_max_age_sec:
                    shutil.rmtree(folder, ignore_errors=True)
                    removed += 1
        return removed

    @staticmethod
    def _dir_size(path: Path) -> int:
        if not path.exists():
            return 0
        total = 0
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return total

    def get_storage_stats(self, limit_gb: float, clips_count: int = 0) -> StorageBreakdown:
        self.ensure_layout()
        clips_bytes = self._dir_size(self.clips_dir)
        vertical_bytes = self._dir_size(self.vertical_dir)
        thumbnails_bytes = self._dir_size(self.thumbnails_dir)
        ring_buffer_bytes = self._dir_size(self.ring_buffer_dir)
        vod_cache_bytes = self._dir_size(self.vod_cache_dir)
        exports_bytes = self._dir_size(self.exports_dir)

        total_used = (
            clips_bytes
            + vertical_bytes
            + thumbnails_bytes
            + ring_buffer_bytes
            + vod_cache_bytes
            + exports_bytes
        )
        limit_bytes = int(max(0.5, limit_gb) * (1024**3))
        usage_percent = round(min(100.0, (total_used / limit_bytes) * 100.0), 2) if limit_bytes else 0.0
        disk_free = shutil.disk_usage(self.root).free

        if clips_count == 0 and self.clips_dir.exists():
            clips_count = sum(1 for p in self.clips_dir.rglob("*.mp4") if p.is_file())

        return StorageBreakdown(
            storage_root=str(self.root),
            clips_bytes=clips_bytes,
            vertical_bytes=vertical_bytes,
            thumbnails_bytes=thumbnails_bytes,
            ring_buffer_bytes=ring_buffer_bytes,
            vod_cache_bytes=vod_cache_bytes,
            exports_bytes=exports_bytes,
            total_used_bytes=total_used,
            limit_bytes=limit_bytes,
            usage_percent=usage_percent,
            disk_free_bytes=disk_free,
            clips_count=clips_count,
            is_over_limit=total_used > limit_bytes,
        )

    async def enforce_retention_policy(
        self,
        db: AsyncSession,
        *,
        limit_gb: float,
        auto_cleanup_days: int,
        auto_cleanup_enabled: bool = True,
    ) -> int:
        """
        Автоочистка устаревших несохраненных клипов (status='new' и downloaded_count==0)
        и временных директорий при превышении возраста или квоты хранилища.
        Клипы в статусе 'favorite' / 'archived' и скачанные клипы защищены.
        """
        self.cleanup_stale_temp_files()
        deleted_clips = 0

        if auto_cleanup_enabled and auto_cleanup_days > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=auto_cleanup_days)
            stmt = (
                select(Clip)
                .where(
                    Clip.status == ClipStatus.new,
                    Clip.downloaded_count == 0,
                    Clip.created_at < cutoff,
                )
                .order_by(Clip.created_at.asc())
            )
            expired_rows = (await db.execute(stmt)).scalars().all()
            for clip in expired_rows:
                self.delete_clip_assets(
                    clip.file_rel_path,
                    clip.thumbnail_rel_path,
                    clip.vertical_rel_path,
                )
                await db.delete(clip)
                deleted_clips += 1
            if deleted_clips:
                await db.commit()

        # Проверка квоты по размеру
        stats = self.get_storage_stats(limit_gb=limit_gb)
        if stats.is_over_limit and auto_cleanup_enabled:
            target_bytes = int(stats.limit_bytes * 0.90)
            used_now = stats.total_used_bytes
            stmt_oldest = (
                select(Clip)
                .where(
                    Clip.status == ClipStatus.new,
                    Clip.downloaded_count == 0,
                )
                .order_by(Clip.created_at.asc())
            )
            candidates = (await db.execute(stmt_oldest)).scalars().all()
            removed_for_quota = 0
            for clip in candidates:
                if used_now <= target_bytes:
                    break
                freed = clip.file_size_bytes + clip.vertical_size_bytes
                self.delete_clip_assets(
                    clip.file_rel_path,
                    clip.thumbnail_rel_path,
                    clip.vertical_rel_path,
                )
                await db.delete(clip)
                used_now = max(0, used_now - freed)
                deleted_clips += 1
                removed_for_quota += 1
            if removed_for_quota:
                await db.commit()

        return deleted_clips
