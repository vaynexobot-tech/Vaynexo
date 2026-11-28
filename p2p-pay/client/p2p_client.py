"""Botingizga qo'shiladigan kichik mijoz + webhook imzosini tekshirish. Faqat `httpx` kerak."""

import hashlib
import hmac

import httpx


class P2PPay:
    def __init__(self, base_url: str, api_key: str, timeout: float = 15):
        self.http = httpx.AsyncClient(base_url=base_url.rstrip("/"), headers={"X-API-Key": api_key}, timeout=timeout)

    async def _req(self, method: str, url: str, **kw) -> dict | list:
        r = await self.http.request(method, url, **kw)
        if r.status_code >= 400:
            try:
                msg = r.json().get("message")
            except ValueError:
                msg = None
            raise P2PError(msg or f"HTTP {r.status_code}", r.status_code)
        return r.json()

    async def create_topup(self, user_id: int | str, amount: int, meta: str | None = None) -> dict:
        """-> {id, pay_amount, card_number, card_holder, expires_at, ...} — foydalanuvchiga pay_amount ni AYNAN shunday to'lashni ayting."""
        return await self._req("POST", "/api/v1/topups", json={"user_id": str(user_id), "amount": amount, "meta": meta})

    async def get_topup(self, topup_id: int) -> dict:
        return await self._req("GET", f"/api/v1/topups/{topup_id}")

    async def claim(self, topup_id: int) -> dict:
        """Foydalanuvchi «To'ladim» bosganda."""
        return await self._req("POST", f"/api/v1/topups/{topup_id}/claim")

    async def cancel(self, topup_id: int) -> dict:
        return await self._req("POST", f"/api/v1/topups/{topup_id}/cancel")

    async def config(self) -> dict:
        return await self._req("GET", "/api/v1/config")

    async def close(self) -> None:
        await self.http.aclose()


class P2PError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def verify_webhook(secret: str, body: bytes, signature: str | None) -> bool:
    """X-Signature: sha256=<hmac> sarlavhasini tekshiradi. Tekshirmasdan balansga yozmang!"""
    if not secret or not signature:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
