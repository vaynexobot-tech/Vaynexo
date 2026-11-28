import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .config import settings

if settings.database_url.startswith("sqlite") and ":memory:" not in settings.database_url:
    Path(settings.database_url.split("///", 1)[-1]).parent.mkdir(parents=True, exist_ok=True)

engine = create_async_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

# Bitta jarayon uchun: summa ajratish, kirimni moslash va balansga yozish ketma-ket bajariladi.
LOCK = asyncio.Lock()


class Base(DeclarativeBase):
    pass


async def init_db() -> None:
    from . import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as s:
        yield s
