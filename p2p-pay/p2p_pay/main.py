import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import api, admin_api, service as svc, tg_bank, webhooks
from .config import settings
from .db import LOCK, SessionLocal, init_db
from .notify import notify_admin

log = logging.getLogger("p2p_pay")
STATIC = Path(__file__).parent / "static"


async def housekeeping_once() -> None:
    async with LOCK, SessionLocal() as s:
        await svc.expire_topups(s)
        msgs = await svc.review_due(s)
        await s.commit()
    for m in msgs:
        await notify_admin(m)


async def _loop(name: str, fn, every: float) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("%s xatosi", name)
        await asyncio.sleep(every)


@asynccontextmanager
async def lifespan(app: FastAPI):
    for name, val in (("API_KEY", settings.api_key), ("ADMIN_PASSWORD", settings.admin_password)):
        if not val:
            log.warning("%s sozlanmagan (.env) — tegishli bo'lim ishlamaydi", name)
    await init_db()
    tasks = [asyncio.create_task(_loop("housekeeping", housekeeping_once, 20)),
             asyncio.create_task(_loop("webhooks", webhooks.run_once, 5)),
             asyncio.create_task(tg_bank.run_forever())]
    yield
    for t in tasks:
        t.cancel()
    for t in tasks:
        with suppress(asyncio.CancelledError, Exception):
            await t


app = FastAPI(title="P2P-Pay", lifespan=lifespan, docs_url="/docs" if settings.api_key else None, redoc_url=None)


@app.exception_handler(svc.PayError)
async def pay_error(_: Request, e: svc.PayError):
    return JSONResponse({"error": e.code, "message": e.message}, status_code=e.status)


app.include_router(api.router)
app.include_router(admin_api.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
async def root():
    return RedirectResponse("/admin")


@app.get("/admin", include_in_schema=False)
async def admin_page():
    return FileResponse(STATIC / "admin.html", headers={"Cache-Control": "no-store"})
