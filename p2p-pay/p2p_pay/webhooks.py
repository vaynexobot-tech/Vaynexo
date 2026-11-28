"""Botingizga hodisalarni yuborish: imzolangan POST, yetib bormasa eksponensial qayta urinish (jami ~1 sutka)."""

import logging
from datetime import timedelta

import httpx
from sqlalchemy import select

from .config import settings
from .crypto import sign
from .db import SessionLocal
from .models import WebhookJob, now

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 20


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(3600, 10 * 2 ** min(attempts, 9)))


async def deliver_job(client: httpx.AsyncClient, job: WebhookJob) -> bool:
    body = job.payload.encode()
    headers = {"Content-Type": "application/json", "X-Event": job.event, "X-Idempotency-Key": f"topup-{job.topup_id}-{job.event}",
               "X-Signature": sign(settings.webhook_secret, body)}
    try:
        r = await client.post(settings.webhook_url, content=body, headers=headers, timeout=15)
        if 200 <= r.status_code < 300:
            return True
        job.last_error = f"HTTP {r.status_code}"
    except httpx.HTTPError as e:
        job.last_error = f"{type(e).__name__}: {str(e)[:200]}"
    return False


async def run_once(client: httpx.AsyncClient | None = None) -> int:
    """Muddati kelgan xabarlarni yuboradi. Yuborilganlar sonini qaytaradi."""
    if not settings.webhook_url:
        return 0
    own = client is None
    client = client or httpx.AsyncClient()
    sent = 0
    try:
        async with SessionLocal() as s:
            jobs = list(await s.scalars(select(WebhookJob).where(WebhookJob.delivered.is_(False), WebhookJob.next_at <= now(),
                                                                  WebhookJob.attempts < MAX_ATTEMPTS).order_by(WebhookJob.id).limit(50)))
            for job in jobs:
                ok = await deliver_job(client, job)
                job.attempts += 1
                if ok:
                    job.delivered, job.last_error = True, None
                    sent += 1
                else:
                    job.next_at = now() + backoff(job.attempts)
            await s.commit()
    finally:
        if own:
            await client.aclose()
    return sent
