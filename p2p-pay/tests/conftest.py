import os
import tempfile

_d = tempfile.mkdtemp()
os.environ.update(DATABASE_URL=f"sqlite+aiosqlite:///{_d}/t.db", API_KEY="k", ADMIN_PASSWORD="pw", SMS_SECRET="smskey", WEBHOOK_SECRET="whsec",
                  CARD_NUMBER="8600123412341234", CARD_HOLDER="TEST USER", ENCRYPTION_KEY="")

import httpx  # noqa: E402
import pytest_asyncio  # noqa: E402

from p2p_pay.db import Base, engine  # noqa: E402
from p2p_pay.main import app  # noqa: E402


@pytest_asyncio.fixture
async def client():
    from p2p_pay import models  # noqa: F401

    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


H = {"X-API-Key": "k"}
