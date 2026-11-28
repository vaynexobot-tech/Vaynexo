"""Adminga Telegram orqali ogohlantirish (ixtiyoriy: NOTIFY_BOT_TOKEN + NOTIFY_CHAT_ID)."""

import logging

import httpx

from .config import settings

log = logging.getLogger(__name__)


async def notify_admin(text: str) -> None:
    if not (settings.notify_bot_token and settings.notify_chat_id):
        return
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            await c.post(f"https://api.telegram.org/bot{settings.notify_bot_token}/sendMessage",
                         json={"chat_id": settings.notify_chat_id, "text": text[:3900]})
    except httpx.HTTPError as e:
        log.warning("Admin xabari yuborilmadi: %s", type(e).__name__)
