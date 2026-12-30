from __future__ import annotations

import asyncio
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.database import build_engine, init_db
from app.db.models import (
    AppSettings,
    Clip,
    ClipCategory,
    ClipSourceType,
    ClipStatus,
    Streamer,
)
from app.db.schemas import AppSettingsOut, ClipOut
from app.services.storage import StorageManager, StorageSecurityError


async def _make_sample_mp4(path: Path, duration_sec: float = 2.0) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x9146FF:s=640x360:d={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode("utf-8", errors="ignore")


@pytest.mark.asyncio
async def test_db_init_and_seed_settings(tmp_path: Path) -> None:
    db_file = tmp_path / "test_clipper.db"
    engine = build_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await init_db(engine)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        settings_row = (await session.execute(select(AppSettings).where(AppSettings.id == 1))).scalar_one()
        assert settings_row.min_ai_score == 65
        assert settings_row.storage_limit_gb == 20.0

        out = AppSettingsOut.from_orm_settings(settings_row)
        assert out.min_ai_score == 65

        streamer = Streamer(
            login="bratishkinoff",
            display_name="bratishkinoff",
            channel_url="https://www.twitch.tv/bratishkinoff",
            auto_monitor=True,
        )
        session.add(streamer)
        await session.commit()
        await session.refresh(streamer)
        assert streamer.id is not None

    await engine.dispose()


def test_storage_rejects_downloads_and_traversal(tmp_path: Path) -> None:
    downloads = Path.home().resolve() / "Downloads"
    with pytest.raises(StorageSecurityError):
        StorageManager(downloads)

    storage = StorageManager(tmp_path / "managed_storage")
    with pytest.raises(StorageSecurityError):
        storage.resolve_safe_path("../../outside.mp4")


@pytest.mark.asyncio
async def test_storage_register_clip_probe_thumb_and_zip(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "managed_storage")
    src_video = tmp_path / "raw_candidate.mp4"
    await _make_sample_mp4(src_video, duration_sec=2.0)

    clip_rel, thumb_rel, meta = await storage.register_clip_file(
        src_video,
        streamer_login="Test_Streamer!",
        clip_id="clip-123",
        move=True,
    )

    assert not src_video.exists()
    assert clip_rel == "clips/test_streamer/clip-123.mp4"
    assert thumb_rel == "thumbnails/test_streamer/clip-123.jpg"
    assert storage.resolve_safe_path(clip_rel).exists()
    assert storage.resolve_safe_path(thumb_rel).exists()
    assert meta.width == 640
    assert meta.height == 360
    assert meta.has_audio is True
    assert 1.5 <= meta.duration_sec <= 2.5

    # Проверка пакетного ZIP
    clip_abs = storage.resolve_safe_path(clip_rel)
    zip_path = storage.create_batch_zip([(clip_abs, "moment_1.mp4"), (clip_abs, "moment_1.mp4")])
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert names == ["moment_1.mp4", "moment_1_2.mp4"]


def test_storage_trim_ring_buffer(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path / "managed_storage")
    buf_dir = storage.create_session_buffer_dir("sess-1")
    for idx in range(5):
        seg = buf_dir / f"seg_{idx:03d}.ts"
        seg.write_bytes(b"tsdata" * 100)

    count, size_bytes = storage.trim_ring_buffer(
        buf_dir,
        max_segments=2,
        protected_names={"seg_000.ts"},
    )
    remaining_names = sorted(p.name for p in buf_dir.glob("*.ts"))
    assert count == 2
    assert size_bytes == 2 * 600
    assert "seg_000.ts" in remaining_names


@pytest.mark.asyncio
async def test_retention_policy_protects_favorites_and_downloaded(tmp_path: Path) -> None:
    db_file = tmp_path / "retention.db"
    engine = build_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await init_db(engine)
    storage = StorageManager(tmp_path / "managed_storage")

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    old_date = datetime.now(timezone.utc) - timedelta(days=30)

    async with session_factory() as session:
        for idx, (status, dl_count) in enumerate(
            [
                (ClipStatus.new, 0),       # должен удалиться (старый и несохраненный)
                (ClipStatus.favorite, 0),  # защищен (Избранное)
                (ClipStatus.new, 1),       # защищен (уже скачан пользователем)
            ]
        ):
            clip_id = f"clip-{idx}"
            raw = tmp_path / f"{clip_id}.mp4"
            raw.write_bytes(b"\x00" * 1024)
            dst = storage.clips_dir / "chan" / f"{clip_id}.mp4"
            dst.parent.mkdir(parents=True, exist_ok=True)
            raw.replace(dst)

            clip = Clip(
                id=clip_id,
                streamer_login="chan",
                streamer_name="Chan",
                source_type=ClipSourceType.VOD,
                title=f"Moment {idx}",
                reason="Интересный спор",
                category=ClipCategory.debate,
                ai_score=88,
                duration_sec=30.0,
                file_rel_path=f"clips/chan/{clip_id}.mp4",
                file_size_bytes=1024,
                status=status,
                downloaded_count=dl_count,
                created_at=old_date,
            )
            session.add(clip)
            await session.flush()
            out = ClipOut.from_orm_clip(clip)
            assert out.category_label == "Спор / Дебаты"

        await session.commit()

        deleted = await storage.enforce_retention_policy(
            session,
            limit_gb=20.0,
            auto_cleanup_days=14,
            auto_cleanup_enabled=True,
        )
        assert deleted == 1

        remaining_ids = [
            row.id for row in (await session.execute(select(Clip).order_by(Clip.id))).scalars().all()
        ]
        assert remaining_ids == ["clip-1", "clip-2"]
        assert not (storage.clips_dir / "chan" / "clip-0.mp4").exists()
        assert (storage.clips_dir / "chan" / "clip-1.mp4").exists()
        assert (storage.clips_dir / "chan" / "clip-2.mp4").exists()

    await engine.dispose()
