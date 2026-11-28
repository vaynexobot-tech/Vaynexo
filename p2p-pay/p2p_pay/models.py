from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def now() -> datetime:
    """Hamma joyda UTC, soat mintaqasiz (SQLite va Postgres bir xil ishlashi uchun)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Card(Base):
    __tablename__ = "cards"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[str] = mapped_column(String(32))
    holder: Mapped[str] = mapped_column(String(64), default="")
    kind: Mapped[str] = mapped_column(String(16), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Topup(Base):
    __tablename__ = "topups"
    __table_args__ = (Index("ix_topups_amount_status", "pay_amount", "status"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_user_id: Mapped[str] = mapped_column(String(64), index=True)  # sizning botingizdagi foydalanuvchi ID'si
    requested_amount: Mapped[int] = mapped_column(BigInteger)
    pay_amount: Mapped[int] = mapped_column(BigInteger)  # noyob summa, masalan 50 034
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending|checking|paid|rejected|expired|cancelled
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime)
    review_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    card_number: Mapped[str | None] = mapped_column(String(32))
    card_holder: Mapped[str | None] = mapped_column(String(64))
    card_last4: Mapped[str | None] = mapped_column(String(4), index=True)
    incoming_id: Mapped[int | None] = mapped_column(Integer)
    reject_reason: Mapped[str | None] = mapped_column(String(300))
    meta: Mapped[str | None] = mapped_column(String(200))  # botingiz uchun ixtiyoriy belgi (qaytarib beriladi)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class Incoming(Base):
    """Kartaga tushgan kirim (SMS, Telegram bank boti yoki admin kiritgan)."""

    __tablename__ = "incoming"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    amount: Mapped[int] = mapped_column(BigInteger, index=True)
    source: Mapped[str] = mapped_column(String(32))  # sms | telegram | admin
    raw_text: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="unmatched", index=True)  # matched|unmatched|ignored
    topup_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class WebhookJob(Base):
    """Botingizga yuboriladigan xabarlar navbati (yetib bormasa qayta uriniladi)."""

    __tablename__ = "webhook_jobs"
    __table_args__ = (UniqueConstraint("topup_id", "event", name="uq_webhook_topup_event"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topup_id: Mapped[int] = mapped_column(Integer, index=True)
    event: Mapped[str] = mapped_column(String(24))  # topup.paid | topup.rejected | topup.expired
    payload: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
