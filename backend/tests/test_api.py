from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.database import build_engine, get_db, init_db
from app.db.models import Clip, ClipCategory, ClipSourceType, ClipStatus
from app.main import app
from app.services.job_manager import JobManager
from app.services.storage import StorageManager


async def _make_mp4(path: Path) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x9146FF:s=640x360:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=2",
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
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode("utf-8", errors="ignore")


@pytest.mark.asyncio
async def test_api_end_to_end_clips_range_download_and_streamers(tmp_path: Path) -> None:
    db_path = tmp_path / "api_test.db"
    test_engine = build_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    await init_db(test_engine)

    session_factory = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    storage = StorageManager(tmp_path / "storage")
    jm = JobManager(session_factory)
    jm.storage = storage

    app.state.job_manager = jm
    app.state.storage = storage

    async def _override_db():
        async with session_factory() as sess:
            yield sess

    app.dependency_overrides[get_db] = _override_db

    try:
        # Создадим реальный клип в управляемом хранилище
        raw_src = tmp_path / "src.mp4"
        await _make_mp4(raw_src)
        clip_rel, thumb_rel, meta = await storage.register_clip_file(
            raw_src, streamer_login="testchan", clip_id="clip-api-1", move=True
        )
        async with session_factory() as db:
            db.add(
                Clip(
                    id="clip-api-1",
                    streamer_login="testchan",
                    streamer_name="TestChan",
                    source_type=ClipSourceType.VOD,
                    title="Жаркий спор о балансе",
                    reason="Стример и чат столкнулись мнениями.",
                    category=ClipCategory.debate,
                    ai_score=93,
                    llm_score=92,
                    chat_score=95,
                    audio_score=80,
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

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/api/health")).status_code == 200

            # Streamers CRUD
            r_add = await client.post(
                "/api/streamers",
                json={"channel": "https://www.twitch.tv/testchan", "auto_monitor": False},
            )
            assert r_add.status_code == 201
            st_id = r_add.json()["id"]
            assert r_add.json()["login"] == "testchan"

            r_dup = await client.post(
                "/api/streamers",
                json={"channel": "testchan", "auto_monitor": True},
            )
            assert r_dup.status_code == 409

            # Clips list & filter
            r_list = await client.get("/api/clips?category=debate&min_score=90")
            assert r_list.status_code == 200
            data = r_list.json()
            assert data["total"] == 1
            assert data["items"][0]["ai_score"] == 93

            # HTTP Range streaming (плеер) НЕ увеличивает downloaded_count
            r_stream = await client.get(
                "/api/clips/clip-api-1/stream",
                headers={"Range": "bytes=0-127"},
            )
            assert r_stream.status_code == 206
            assert r_stream.headers["accept-ranges"] == "bytes"
            assert r_stream.headers["content-range"].startswith("bytes 0-127/")
            assert len(r_stream.content) == 128

            r_clip = await client.get("/api/clips/clip-api-1")
            assert r_clip.json()["downloaded_count"] == 0

            # Явная кнопка «Скачать» увеличивает downloaded_count
            r_dl = await client.get("/api/clips/clip-api-1/download")
            assert r_dl.status_code == 200
            assert "attachment;" in r_dl.headers["content-disposition"]
            assert (await client.get("/api/clips/clip-api-1")).json()["downloaded_count"] == 1

            # Пакетный ZIP
            r_zip = await client.post(
                "/api/clips/download-batch",
                json={"clip_ids": ["clip-api-1"], "variant": "horizontal"},
            )
            assert r_zip.status_code == 200
            with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
                assert len(zf.namelist()) == 1

            # Настройки с сохранением секрета
            await client.put(
                "/api/settings",
                json={"llm_api_key": "sk-secret-123456", "min_ai_score": 72},
            )
            s_out = (await client.get("/api/settings")).json()
            assert s_out["min_ai_score"] == 72
            assert s_out["has_llm_api_key"] is True
            assert "***" in s_out["llm_api_key_masked"]

            # Overview
            ov = (await client.get("/api/dashboard/overview")).json()
            assert ov["total_clips"] == 1
            assert ov["streamers_total"] == 1

            # Delete clip frees file from disk
            assert (await client.delete("/api/clips/clip-api-1")).status_code == 204
            assert not storage.resolve_safe_path(clip_rel).exists()

            # Delete streamer
            assert (await client.delete(f"/api/streamers/{st_id}")).status_code == 204
    finally:
        app.dependency_overrides.clear()
        await test_engine.dispose()
