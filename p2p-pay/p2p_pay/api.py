"""Botingiz uchun ochiq API (X-API-Key) va SMS-yo'naltirgich uchun /api/sms."""

import json
import re
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import service as svc
from . import tg_bank
from .config import settings
from .crypto import safe_eq
from .db import LOCK, get_session
from .models import Topup
from .notify import notify_admin
from .parsing import parse_bank_message

router = APIRouter()


def require_key(x_api_key: str | None = Header(default=None)) -> None:
    if not settings.api_key or not safe_eq(x_api_key, settings.api_key):
        raise HTTPException(401, "API kalit noto'g'ri")


class TopupIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    amount: int = Field(gt=0)
    meta: str | None = Field(default=None, max_length=200)


@router.get("/health")
async def health():
    return {"ok": True}


@router.get("/api/v1/config", dependencies=[Depends(require_key)])
async def config(s: AsyncSession = Depends(get_session)):
    return {"min": await svc.get_setting(s, "topup_min"), "max": await svc.get_setting(s, "topup_max"),
            "ttl_minutes": await svc.get_setting(s, "topup_ttl_minutes"), "cards": len(await svc.active_cards(s))}


@router.post("/api/v1/topups", dependencies=[Depends(require_key)])
async def create(body: TopupIn, s: AsyncSession = Depends(get_session)):
    async with LOCK:
        t = await svc.create_topup(s, body.user_id, body.amount, body.meta)
        await s.commit()
    return svc.topup_view(t)


@router.get("/api/v1/topups/{topup_id}", dependencies=[Depends(require_key)])
async def get_one(topup_id: int, s: AsyncSession = Depends(get_session)):
    return svc.topup_view(await svc.get_topup(s, topup_id))


@router.get("/api/v1/topups", dependencies=[Depends(require_key)])
async def list_user(user_id: str = Query(min_length=1), limit: int = Query(20, le=100), s: AsyncSession = Depends(get_session)):
    rows = await s.scalars(select(Topup).where(Topup.external_user_id == user_id).order_by(Topup.id.desc()).limit(limit))
    return [svc.topup_view(t) for t in rows]


@router.post("/api/v1/topups/{topup_id}/claim", dependencies=[Depends(require_key)])
async def claim(topup_id: int, s: AsyncSession = Depends(get_session)):
    async with LOCK:
        t = await svc.claim_paid(s, topup_id)
        await s.commit()
    tg_bank.wake()
    return svc.topup_view(t)


@router.post("/api/v1/topups/{topup_id}/cancel", dependencies=[Depends(require_key)])
async def cancel(topup_id: int, s: AsyncSession = Depends(get_session)):
    async with LOCK:
        t = await svc.cancel_topup(s, topup_id)
        await s.commit()
    return svc.topup_view(t)


# ------------------------------------------------------------------ SMS-yo'naltirgich
async def incoming_body(request: Request) -> str:
    """JSON, forma yoki oddiy matn — qaysi SMS ilovasi yuborsa ham o'qiladi."""
    raw = (await request.body())[:20000].decode("utf-8", "ignore")
    ctype = request.headers.get("content-type", "")
    try:
        if "json" in ctype or raw.lstrip().startswith("{"):
            d = json.loads(raw)
            if isinstance(d, dict):
                return " ".join(str(d[k]) for k in ("message", "text", "body", "sms", "content") if d.get(k)) or raw
        if "x-www-form-urlencoded" in ctype:
            q = parse_qs(raw)
            return " ".join(v[0] for k, v in q.items() if k in ("message", "text", "body", "sms", "content") and v) or raw
    except (ValueError, TypeError):
        pass
    return raw


@router.post("/api/sms")
async def sms_incoming(request: Request, key: str | None = Query(default=None), x_p2p_secret: str | None = Header(default=None)):
    secret = settings.sms_secret
    if not secret or not (safe_eq(x_p2p_secret, secret) or safe_eq(key, secret)):
        raise HTTPException(401, "Kalit noto'g'ri")
    text = (await incoming_body(request)).strip()
    amount = parse_bank_message(text)
    if not amount:
        return {"ok": True, "parsed": False}
    from .db import SessionLocal

    async with LOCK, SessionLocal() as s:
        inc, warn = await svc.register_incoming(s, amount, "sms", re.sub(r"\s+", " ", text)[:1000])
        await s.commit()
    if warn:
        await notify_admin(warn)
    return {"ok": True, "parsed": True, "amount": amount, "matched": bool(inc and inc.status == "matched"), "duplicate": inc is None}
