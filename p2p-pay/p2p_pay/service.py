"""To'lov mantig'i: noyob summa, kartalar, kirimni moslash, tasdiqlash. Hamma o'zgartiruvchi funksiya LOCK ichida chaqiriladi."""

import hashlib
import json
import random
from datetime import timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .models import Card, Incoming, Setting, Topup, WebhookJob, now
from .parsing import card_kind, clean_card, last4, parse_card_last4

STEPS = 9  # hamma kartada band bo'lsa: +100 … +900 so'm


class PayError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")


# ------------------------------------------------------------------ sozlamalar (admin paneldan o'zgaradi)
SETTING_KEYS = {
    "topup_min": ("Eng kam summa (so'm)", 1000, 100_000_000),
    "topup_max": ("Eng ko'p summa (so'm)", 1000, 1_000_000_000),
    "topup_ttl_minutes": ("To'lov taymeri (daqiqa)", 3, 240),
    "late_match_hours": ("Kech to'lov qancha vaqt topiladi (soat)", 1, 168),
    "review_after_minutes": ("«To'ladim»dan keyin bank xabari kelmasa adminga xabar (daqiqa)", 1, 1440),
}


async def get_setting(session: AsyncSession, key: str) -> int:
    row = await session.get(Setting, key)
    if row is not None:
        try:
            return int(row.value)
        except ValueError:
            pass
    return int(getattr(settings, key))


async def set_setting(session: AsyncSession, key: str, value: int) -> None:
    if key not in SETTING_KEYS:
        raise PayError("bad_setting", "Noma'lum sozlama")
    lo, hi = SETTING_KEYS[key][1:]
    if not lo <= value <= hi:
        raise PayError("bad_setting", f"Qiymat {lo} dan {hi} gacha bo'lsin")
    row = await session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=str(value)))
    else:
        row.value = str(value)


async def get_text(session: AsyncSession, key: str) -> str | None:
    row = await session.get(Setting, key)
    return row.value if row else None


async def set_text(session: AsyncSession, key: str, value: str | None) -> None:
    row = await session.get(Setting, key)
    if value is None:
        if row is not None:
            await session.delete(row)
    elif row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


# ------------------------------------------------------------------ kartalar
async def active_cards(session: AsyncSession) -> list[dict]:
    rows = list(await session.scalars(select(Card).where(Card.active.is_(True)).order_by(Card.sort, Card.id)))
    if rows:
        return [{"id": c.id, "number": c.number, "holder": c.holder, "kind": c.kind} for c in rows]
    if settings.card_number:
        return [{"id": 0, "number": settings.card_number, "holder": settings.card_holder, "kind": card_kind(settings.card_number)}]
    return []


async def add_card(session: AsyncSession, number: str, holder: str) -> Card:
    try:
        num = clean_card(number)
    except ValueError as e:
        raise PayError("bad_card", str(e)) from None
    c = Card(number=num, holder=(holder or "").strip()[:64], kind=card_kind(num), active=True, sort=0)
    session.add(c)
    await session.flush()
    return c


# ------------------------------------------------------------------ webhook navbati
def topup_view(t: Topup) -> dict:
    iso = lambda d: (d.isoformat() + "Z") if d else None  # noqa: E731
    return {"id": t.id, "user_id": t.external_user_id, "requested_amount": t.requested_amount, "pay_amount": t.pay_amount, "status": t.status,
            "expires_at": iso(t.expires_at), "paid_at": iso(t.paid_at), "card_number": t.card_number, "card_holder": t.card_holder,
            "reject_reason": t.reject_reason, "meta": t.meta, "created_at": iso(t.created_at)}


def queue_event(session: AsyncSession, t: Topup, event: str) -> None:
    """Holat o'zgarishi haqida botingizga xabar (har topup+hodisa uchun bir marta)."""
    payload = json.dumps({"event": event, "topup": topup_view(t)}, ensure_ascii=False)
    session.add(WebhookJob(topup_id=t.id, event=event, payload=payload, next_at=now()))


# ------------------------------------------------------------------ so'rov yaratish
async def create_topup(session: AsyncSession, user_id: str, amount: int, meta: str | None = None) -> Topup:
    user_id = str(user_id).strip()
    if not user_id or len(user_id) > 64:
        raise PayError("bad_user", "user_id bo'sh yoki juda uzun")
    lo, hi = await get_setting(session, "topup_min"), await get_setting(session, "topup_max")
    if amount < lo or amount > hi:
        raise PayError("bad_amount", f"Summa {fmt(lo)} dan {fmt(hi)} gacha bo'lishi kerak")
    await session.execute(update(Topup).where(Topup.external_user_id == user_id, Topup.status == "pending").values(status="cancelled"))
    checking = await session.scalar(select(func.count()).select_from(Topup).where(Topup.external_user_id == user_id, Topup.status == "checking"))
    if (checking or 0) >= 2:
        raise PayError("too_many", "Oldingi to'lovlar tekshirilmoqda. Natijani kuting", 409)
    cards = await active_cards(session)
    if not cards:
        raise PayError("no_card", "To'lov kartasi sozlanmagan", 503)
    late = await get_setting(session, "late_match_hours")
    busy = set((await session.execute(
        select(Topup.card_last4, Topup.pay_amount).where(
            Topup.pay_amount.between(amount, amount + 100 * STEPS),
            Topup.status.in_(("pending", "checking", "expired", "cancelled")),
            Topup.created_at >= now() - timedelta(hours=late)))).all())
    random.shuffle(cards)
    pick = None
    for k in range(STEPS + 1):
        pay = amount + 100 * k
        card = next((c for c in cards if (last4(c["number"]), pay) not in busy), None)
        if card:
            pick = (card, pay)
            break
    if pick is None:
        raise PayError("busy", "Hozir bu summa band, birozdan so'ng urining yoki boshqa summa tanlang", 409)
    card, pay_amount = pick
    ttl = await get_setting(session, "topup_ttl_minutes")
    t = Topup(external_user_id=user_id, requested_amount=amount, pay_amount=pay_amount, status="pending", expires_at=now() + timedelta(minutes=ttl),
              card_number=card["number"], card_holder=card["holder"], card_last4=last4(card["number"]), meta=(meta or None) and meta[:200])
    session.add(t)
    await session.flush()
    return t


async def get_topup(session: AsyncSession, topup_id: int, user_id: str | None = None) -> Topup:
    t = await session.get(Topup, topup_id)
    if t is None or (user_id is not None and t.external_user_id != str(user_id)):
        raise PayError("not_found", "To'lov so'rovi topilmadi", 404)
    return t


async def cancel_topup(session: AsyncSession, topup_id: int) -> Topup:
    t = await get_topup(session, topup_id)
    if t.status == "pending":
        t.status = "cancelled"
    return t


async def claim_paid(session: AsyncSession, topup_id: int) -> Topup:
    """Foydalanuvchi «To'ladim» bosdi: so'rov tekshiruvga o'tadi (bank xabari kelsa — o'zi tasdiqlanadi)."""
    t = await get_topup(session, topup_id)
    if t.status == "paid":
        return t
    late_ok = t.status == "expired" and t.expires_at > now() - timedelta(minutes=30)
    if t.status != "pending" and not late_ok:
        raise PayError("closed", "Bu so'rov yopilgan. Yangi so'rov yarating", 409)
    t.status, t.claimed_at = "checking", now()
    return t


# ------------------------------------------------------------------ kirim va moslash
def dedupe_key_for(source: str, raw: str | None, external_id: str | None, amount: int) -> str:
    base = external_id or f"{amount}|{(raw or '').strip()}"
    return f"{source}:" + hashlib.sha256(base.encode()).hexdigest()[:64]


def credit_topup(session: AsyncSession, t: Topup, incoming: Incoming | None) -> None:
    t.status, t.paid_at = "paid", now()
    if incoming is not None:
        t.incoming_id, incoming.status, incoming.topup_id = incoming.id, "matched", t.id
    queue_event(session, t, "topup.paid")


async def register_incoming(session: AsyncSession, amount: int, source: str, raw_text: str | None = None,
                            external_id: str | None = None) -> tuple[Incoming | None, str | None]:
    """Kirimni yozadi va mos so'rovni topadi. (kirim, adminga xabar matni). Takroriy xabar bo'lsa — (None, None)."""
    key = dedupe_key_for(source, raw_text, external_id, amount)
    if await session.scalar(select(Incoming.id).where(Incoming.dedupe_key == key)):
        return None, None
    inc = Incoming(amount=amount, source=source, raw_text=raw_text, dedupe_key=key)
    session.add(inc)
    await session.flush()
    card4 = parse_card_last4(raw_text)
    if card4 and card4 not in {last4(c["number"]) for c in await active_cards(session)}:
        card4 = None  # xabardagi karta bizniki emas — faqat summa bo'yicha
    by_card = (or_(Topup.card_last4 == card4, Topup.card_last4.is_(None)),) if card4 else ()
    cands = list(await session.scalars(select(Topup).where(
        Topup.pay_amount == amount, *by_card, or_(and_(Topup.status == "pending", Topup.expires_at > now()), Topup.status == "checking"))))
    if not cands:
        late = await get_setting(session, "late_match_hours")
        cands = list(await session.scalars(select(Topup).where(
            Topup.pay_amount == amount, *by_card, Topup.status.in_(("pending", "checking", "expired", "cancelled")),
            Topup.created_at >= now() - timedelta(hours=late))))
    if len(cands) == 1:
        credit_topup(session, cands[0], inc)
        return inc, None
    reason = "mos so'rov topilmadi" if not cands else f"{len(cands)} ta so'rov mos keldi"
    return inc, f"⚠️ Kirim avtomatik biriktirilmadi ({reason}).\nSumma: {fmt(amount)}\nManba: {source}\nID: {inc.id}\nAdmin paneldan qo'lda biriktiring."


async def admin_confirm(session: AsyncSession, topup_id: int) -> Topup:
    t = await get_topup(session, topup_id)
    if t.status == "paid":
        raise PayError("already", "Bu to'lov allaqachon tasdiqlangan", 409)
    if t.status == "rejected":
        raise PayError("rejected", "Bu to'lov rad etilgan", 409)
    credit_topup(session, t, None)
    return t


async def admin_reject(session: AsyncSession, topup_id: int, reason: str | None) -> Topup:
    t = await get_topup(session, topup_id)
    if t.status != "checking":
        raise PayError("bad_state", "Bu so'rov tekshiruvda emas", 409)
    t.status, t.reject_reason = "rejected", (reason or "To'lov kartaga tushmagan").strip()[:300]
    queue_event(session, t, "topup.rejected")
    return t


async def assign_incoming(session: AsyncSession, incoming_id: int, topup_id: int) -> Topup:
    inc = await session.get(Incoming, incoming_id)
    t = await session.get(Topup, topup_id)
    if inc is None or t is None:
        raise PayError("not_found", "Topilmadi", 404)
    if inc.status != "unmatched" or t.status == "paid":
        raise PayError("used", "Kirim yoki so'rov allaqachon ishlatilgan", 409)
    if inc.amount != t.pay_amount:
        t.pay_amount = inc.amount  # foydalanuvchi aslida qancha o'tkazgan bo'lsa, shuncha hisoblanadi
    credit_topup(session, t, inc)
    return t


async def ignore_incoming(session: AsyncSession, incoming_id: int) -> None:
    inc = await session.get(Incoming, incoming_id)
    if inc is None or inc.status != "unmatched":
        raise PayError("used", "Kirim ishlatilgan yoki topilmadi", 409)
    inc.status = "ignored"


async def expire_topups(session: AsyncSession) -> int:
    rows = list(await session.scalars(select(Topup).where(Topup.status == "pending", Topup.expires_at <= now())))
    for t in rows:
        t.status = "expired"
        queue_event(session, t, "topup.expired")
    return len(rows)


async def review_due(session: AsyncSession) -> list[str]:
    """«To'ladim» bosilgan, lekin bank xabari kelmagan to'lovlar — adminga bir martalik xabar matnlari."""
    mins = await get_setting(session, "review_after_minutes")
    rows = list(await session.scalars(select(Topup).where(
        Topup.status == "checking", Topup.review_sent.is_(False), Topup.claimed_at <= now() - timedelta(minutes=mins)).limit(50)))
    out = []
    for t in rows:
        t.review_sent = True
        out.append(f"⏳ {mins} daqiqada bank xabari kelmadi — #{t.id}\nFoydalanuvchi: {t.external_user_id}\nSumma: {fmt(t.pay_amount)}\n"
                   "Bank ilovasida aynan shu summa kartaga tushganini tekshirib, admin paneldan tasdiqlang yoki rad eting.")
    return out
