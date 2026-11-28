"""Admin panel API (parol bilan kirish → vaqtinchalik token)."""

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import service as svc
from . import tg_bank
from .config import settings
from .crypto import check_admin_token, make_admin_token, safe_eq
from .db import LOCK, get_session
from .models import Card, Incoming, Topup, WebhookJob, now

router = APIRouter(prefix="/admin/api")


def require_admin(authorization: str | None = Header(default=None)) -> None:
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not check_admin_token(token):
        raise HTTPException(401, "Kirish talab qilinadi")


class Login(BaseModel):
    password: str


@router.post("/login")
async def login(b: Login):
    if not settings.admin_password or not safe_eq(b.password, settings.admin_password):
        raise HTTPException(401, "Parol noto'g'ri")
    return {"token": make_admin_token()}


dep = [Depends(require_admin)]


def inc_view(i: Incoming) -> dict:
    return {"id": i.id, "amount": i.amount, "source": i.source, "raw": i.raw_text, "status": i.status, "topup_id": i.topup_id,
            "created_at": i.created_at.isoformat() + "Z"}


@router.get("/dashboard", dependencies=dep)
async def dashboard(s: AsyncSession = Depends(get_session)):
    day = now().replace(hour=0, minute=0, second=0, microsecond=0)
    by = dict((await s.execute(select(Topup.status, func.count()).group_by(Topup.status))).all())
    paid_today = await s.scalar(select(func.coalesce(func.sum(Topup.requested_amount), 0)).where(Topup.status == "paid", Topup.paid_at >= day))
    unmatched = await s.scalar(select(func.count()).select_from(Incoming).where(Incoming.status == "unmatched"))
    failed = await s.scalar(select(func.count()).select_from(WebhookJob).where(WebhookJob.delivered.is_(False)))
    return {"by_status": by, "paid_today": int(paid_today or 0), "unmatched": unmatched or 0, "webhook_pending": failed or 0,
            "cards": len(await svc.active_cards(s)), "webhook_url": bool(settings.webhook_url)}


@router.get("/topups", dependencies=dep)
async def topups(status: str | None = None, q: str | None = None, limit: int = 100, s: AsyncSession = Depends(get_session)):
    stmt = select(Topup).order_by(Topup.id.desc()).limit(min(limit, 300))
    if status:
        stmt = stmt.where(Topup.status == status)
    if q:
        stmt = stmt.where(Topup.external_user_id == q.strip()) if not q.strip().isdigit() or len(q.strip()) > 7 else stmt.where(
            (Topup.id == int(q)) | (Topup.pay_amount == int(q)) | (Topup.external_user_id == q.strip()))
    return [svc.topup_view(t) for t in await s.scalars(stmt)]


@router.post("/topups/{tid}/confirm", dependencies=dep)
async def confirm(tid: int, s: AsyncSession = Depends(get_session)):
    async with LOCK:
        t = await svc.admin_confirm(s, tid)
        await s.commit()
    return svc.topup_view(t)


class Reject(BaseModel):
    reason: str | None = None


@router.post("/topups/{tid}/reject", dependencies=dep)
async def reject(tid: int, b: Reject, s: AsyncSession = Depends(get_session)):
    async with LOCK:
        t = await svc.admin_reject(s, tid, b.reason)
        await s.commit()
    return svc.topup_view(t)


@router.get("/incoming", dependencies=dep)
async def incoming(status: str | None = None, s: AsyncSession = Depends(get_session)):
    stmt = select(Incoming).order_by(Incoming.id.desc()).limit(100)
    if status:
        stmt = stmt.where(Incoming.status == status)
    return [inc_view(i) for i in await s.scalars(stmt)]


class Manual(BaseModel):
    amount: int
    note: str | None = None


@router.post("/incoming", dependencies=dep)
async def add_incoming(b: Manual, s: AsyncSession = Depends(get_session)):
    """Qo'lda kirim kiritish (SMS kelmagan bo'lsa) — mos so'rov bo'lsa avtomatik biriktiriladi."""
    if b.amount <= 0:
        raise HTTPException(400, "Summa noto'g'ri")
    async with LOCK:
        inc, _ = await svc.register_incoming(s, b.amount, "admin", b.note, external_id=f"admin:{now().isoformat()}:{b.amount}")
        await s.commit()
    return inc_view(inc)


class Assign(BaseModel):
    topup_id: int


@router.post("/incoming/{iid}/assign", dependencies=dep)
async def assign(iid: int, b: Assign, s: AsyncSession = Depends(get_session)):
    async with LOCK:
        t = await svc.assign_incoming(s, iid, b.topup_id)
        await s.commit()
    return svc.topup_view(t)


@router.post("/incoming/{iid}/ignore", dependencies=dep)
async def ignore(iid: int, s: AsyncSession = Depends(get_session)):
    async with LOCK:
        await svc.ignore_incoming(s, iid)
        await s.commit()
    return {"ok": True}


# ------------------------------------------------------------------ kartalar
class CardIn(BaseModel):
    number: str
    holder: str = ""


@router.get("/cards", dependencies=dep)
async def cards(s: AsyncSession = Depends(get_session)):
    rows = await s.scalars(select(Card).order_by(Card.sort, Card.id))
    return [{"id": c.id, "number": c.number, "holder": c.holder, "kind": c.kind, "active": c.active} for c in rows]


@router.post("/cards", dependencies=dep)
async def card_add(b: CardIn, s: AsyncSession = Depends(get_session)):
    c = await svc.add_card(s, b.number, b.holder)
    await s.commit()
    return {"id": c.id}


@router.post("/cards/{cid}/toggle", dependencies=dep)
async def card_toggle(cid: int, s: AsyncSession = Depends(get_session)):
    c = await s.get(Card, cid)
    if c is None:
        raise HTTPException(404, "Karta topilmadi")
    c.active = not c.active
    await s.commit()
    return {"active": c.active}


@router.delete("/cards/{cid}", dependencies=dep)
async def card_delete(cid: int, s: AsyncSession = Depends(get_session)):
    c = await s.get(Card, cid)
    if c is not None:
        await s.delete(c)
        await s.commit()
    return {"ok": True}


# ------------------------------------------------------------------ sozlamalar
@router.get("/settings", dependencies=dep)
async def get_settings(s: AsyncSession = Depends(get_session)):
    return [{"key": k, "label": v[0], "min": v[1], "max": v[2], "value": await svc.get_setting(s, k)} for k, v in svc.SETTING_KEYS.items()]


class SetIn(BaseModel):
    values: dict[str, int]


@router.post("/settings", dependencies=dep)
async def put_settings(b: SetIn, s: AsyncSession = Depends(get_session)):
    for k, v in b.values.items():
        await svc.set_setting(s, k, v)
    await s.commit()
    return {"ok": True}


@router.get("/sms-info", dependencies=dep)
async def sms_info():
    base = (settings.public_url or "https://SIZNING-DOMEN").rstrip("/")
    return {"configured": bool(settings.sms_secret), "url": f"{base}/api/sms?key=" + (settings.sms_secret or "SMS_SECRET"),
            "header_url": f"{base}/api/sms", "header": "X-P2P-Secret"}


# ------------------------------------------------------------------ Telegram bank botlari
@router.get("/tg", dependencies=dep)
async def tg_status():
    return await tg_bank.status()


class TgApi(BaseModel):
    api_id: str
    api_hash: str


@router.post("/tg/api", dependencies=dep)
async def tg_api(b: TgApi):
    await tg_bank.save_api(b.api_id, b.api_hash)
    return await tg_bank.status()


class TgPhone(BaseModel):
    phone: str


@router.post("/tg/code", dependencies=dep)
async def tg_code(b: TgPhone):
    await tg_bank.send_code(b.phone)
    return await tg_bank.status()


class TgSign(BaseModel):
    code: str | None = None
    password: str | None = None


@router.post("/tg/signin", dependencies=dep)
async def tg_signin(b: TgSign):
    return await tg_bank.sign_in(b.code, b.password)


@router.post("/tg/logout", dependencies=dep)
async def tg_logout():
    await tg_bank.logout()
    return await tg_bank.status()


class TgBots(BaseModel):
    bots: list[str]


@router.post("/tg/bots", dependencies=dep)
async def tg_bots(b: TgBots):
    await tg_bank.set_bots(b.bots)
    return await tg_bank.status()


# ------------------------------------------------------------------ webhooklar
@router.get("/webhooks", dependencies=dep)
async def webhooks(s: AsyncSession = Depends(get_session)):
    rows = await s.scalars(select(WebhookJob).order_by(WebhookJob.id.desc()).limit(100))
    return [{"id": w.id, "topup_id": w.topup_id, "event": w.event, "attempts": w.attempts, "delivered": w.delivered, "error": w.last_error,
             "next_at": w.next_at.isoformat() + "Z"} for w in rows]


@router.post("/webhooks/{wid}/retry", dependencies=dep)
async def webhook_retry(wid: int, s: AsyncSession = Depends(get_session)):
    w = await s.get(WebhookJob, wid)
    if w is None:
        raise HTTPException(404, "Topilmadi")
    w.delivered, w.attempts, w.next_at = False, 0, now()
    await s.commit()
    return {"ok": True}
