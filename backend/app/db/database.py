from __future__ import annotations

from pathlib import Path
from typing import AsyncGenerator

from sqlalchemy import event, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.models import AppSettings, Base, LLMProvider


def _prepare_sqlite_path(database_url: str) -> None:
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        db_path = Path(url.database)
        db_path.parent.mkdir(parents=True, exist_ok=True)


def build_engine(database_url: str | None = None) -> AsyncEngine:
    settings = get_settings()
    target_url = database_url or settings.database_url
    _prepare_sqlite_path(target_url)

    connect_args: dict[str, object] = {}
    if target_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 30

    engine = create_async_engine(
        target_url,
        echo=False,
        pool_pre_ping=True,
        connect_args=connect_args,
    )

    if target_url.startswith("sqlite"):
        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _connection_record) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    return engine


engine: AsyncEngine = build_engine()
AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def seed_default_settings(session: AsyncSession) -> AppSettings:
    """Создает единственную запись настроек из .env при первом запуске."""
    result = await session.execute(select(AppSettings).where(AppSettings.id == 1))
    existing = result.scalar_one_or_none()
    if existing is not None:
        return existing

    cfg = get_settings()
    try:
        provider = LLMProvider(cfg.llm_provider.lower())
    except ValueError:
        provider = LLMProvider.openai

    row = AppSettings(
        id=1,
        twitch_client_id=cfg.twitch_client_id,
        twitch_client_secret=cfg.twitch_client_secret,
        llm_provider=provider,
        llm_api_key=cfg.llm_api_key,
        llm_model=cfg.llm_model,
        llm_base_url=cfg.llm_base_url,
        whisper_model=cfg.whisper_model,
        whisper_device=cfg.whisper_device,
        min_ai_score=cfg.default_min_ai_score,
        min_clip_duration_sec=cfg.default_min_clip_duration_sec,
        max_clip_duration_sec=cfg.default_max_clip_duration_sec,
        ring_buffer_minutes=cfg.default_ring_buffer_minutes,
        storage_limit_gb=cfg.default_storage_limit_gb,
        auto_cleanup_days=cfg.default_auto_cleanup_days,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def init_db(custom_engine: AsyncEngine | None = None) -> None:
    target_engine = custom_engine or engine
    async with target_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=target_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as session:
        await seed_default_settings(session)
