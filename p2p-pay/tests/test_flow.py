import json

import httpx
from sqlalchemy import select

from conftest import H
from p2p_pay import webhooks
from p2p_pay.crypto import sign
from p2p_pay.db import SessionLocal
from p2p_pay.main import housekeeping_once
from p2p_pay.models import Topup, WebhookJob, now

SMS = "Kirim: 50 034.00 UZS karta ***1234 Qoldiq: 1 000 000"


async def mk(client, uid="u1", amount=50000):
    r = await client.post("/api/v1/topups", json={"user_id": uid, "amount": amount}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


async def test_auth(client):
    assert (await client.post("/api/v1/topups", json={"user_id": "1", "amount": 5000})).status_code == 401


async def test_unique_amounts(client):
    a, b = await mk(client, "a"), await mk(client, "b")
    assert a["pay_amount"] == 50000 and b["pay_amount"] == 50100  # bitta karta — summa +100


async def test_bad_amount(client):
    r = await client.post("/api/v1/topups", json={"user_id": "1", "amount": 10}, headers=H)
    assert r.status_code == 400 and r.json()["error"] == "bad_amount"


async def test_new_request_cancels_old_pending(client):
    a = await mk(client)
    b = await mk(client)
    assert (await client.get(f"/api/v1/topups/{a['id']}", headers=H)).json()["status"] == "cancelled"
    assert b["pay_amount"] == 50100  # eski bekor qilingan, lekin kech to'lov uchun band turadi


async def test_sms_matches_and_queues_webhook(client):
    t = await mk(client, amount=50000)
    r = await client.post("/api/sms?key=smskey", content="Kirim: 50 000.00 UZS karta ***1234")
    assert r.json()["matched"] is True
    assert (await client.get(f"/api/v1/topups/{t['id']}", headers=H)).json()["status"] == "paid"
    async with SessionLocal() as s:
        jobs = list(await s.scalars(select(WebhookJob)))
    assert [j.event for j in jobs] == ["topup.paid"]


async def test_sms_duplicate_ignored_and_secret(client):
    await mk(client)
    assert (await client.post("/api/sms?key=bad", content="x")).status_code == 401
    body = "Kirim: 50 000.00 UZS karta ***1234"
    assert (await client.post("/api/sms", content=body, headers={"X-P2P-Secret": "smskey"})).json()["matched"] is True
    assert (await client.post("/api/sms", content=body, headers={"X-P2P-Secret": "smskey"})).json()["duplicate"] is True


async def test_sms_json_and_other_card_ignored_digits(client):
    await mk(client)
    r = await client.post("/api/sms?key=smskey", json={"message": "Kirim: 50 000.00 UZS karta ***1234"})
    assert r.json()["matched"] is True


async def test_unmatched_then_admin_assign(client):
    inc = await client.post("/api/sms?key=smskey", content="Kirim: 77 000.00 UZS karta ***1234")
    assert inc.json()["matched"] is False
    tok = (await client.post("/admin/api/login", json={"password": "pw"})).json()["token"]
    A = {"Authorization": f"Bearer {tok}"}
    t = await mk(client, amount=50000)
    rows = (await client.get("/admin/api/incoming?status=unmatched", headers=A)).json()
    assert len(rows) == 1
    r = await client.post(f"/admin/api/incoming/{rows[0]['id']}/assign", json={"topup_id": t["id"]}, headers=A)
    assert r.json()["status"] == "paid"
    assert (await client.post(f"/admin/api/incoming/{rows[0]['id']}/assign", json={"topup_id": t["id"]}, headers=A)).status_code == 409


async def test_claim_confirm_reject(client):
    tok = (await client.post("/admin/api/login", json={"password": "pw"})).json()["token"]
    A = {"Authorization": f"Bearer {tok}"}
    t = await mk(client)
    assert (await client.post(f"/api/v1/topups/{t['id']}/claim", headers=H)).json()["status"] == "checking"
    r = await client.post(f"/admin/api/topups/{t['id']}/reject", json={"reason": "tushmagan"}, headers=A)
    assert r.json()["status"] == "rejected"
    assert (await client.post(f"/admin/api/topups/{t['id']}/confirm", headers=A)).status_code == 409
    t2 = await mk(client, "u2", 20000)
    assert (await client.post(f"/admin/api/topups/{t2['id']}/confirm", headers=A)).json()["status"] == "paid"
    assert (await client.post(f"/admin/api/topups/{t2['id']}/confirm", headers=A)).status_code == 409


async def test_expiry_and_late_match(client):
    t = await mk(client)
    async with SessionLocal() as s:
        row = await s.get(Topup, t["id"])
        row.expires_at = now().replace(year=2000)
        await s.commit()
    await housekeeping_once()
    assert (await client.get(f"/api/v1/topups/{t['id']}", headers=H)).json()["status"] == "expired"
    r = await client.post("/api/sms?key=smskey", content="Kirim: 50 000.00 UZS karta ***1234")
    assert r.json()["matched"] is True  # kech to'lov ham topiladi
    assert (await client.get(f"/api/v1/topups/{t['id']}", headers=H)).json()["status"] == "paid"


async def test_webhook_delivery_signature_and_retry(client, monkeypatch):
    await mk(client)
    await client.post("/api/sms?key=smskey", content="Kirim: 50 000.00 UZS karta ***1234")
    got = []

    def handler(req: httpx.Request):
        got.append(req)
        return httpx.Response(500 if len(got) == 1 else 200)

    monkeypatch.setattr(webhooks.settings, "webhook_url", "http://bot/hook")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        assert await webhooks.run_once(c) == 0  # birinchi urinish muvaffaqiyatsiz
        async with SessionLocal() as s:
            j = (await s.scalars(select(WebhookJob))).one()
            assert j.attempts == 1 and not j.delivered
            j.next_at = now()
            await s.commit()
        assert await webhooks.run_once(c) == 1
    req = got[-1]
    assert req.headers["X-Signature"] == sign("whsec", req.content)
    assert json.loads(req.content)["event"] == "topup.paid"


async def test_cards_admin_and_busy_split(client):
    tok = (await client.post("/admin/api/login", json={"password": "pw"})).json()["token"]
    A = {"Authorization": f"Bearer {tok}"}
    assert (await client.post("/admin/api/cards", json={"number": "9860 1111 2222 3333", "holder": "X"}, headers=A)).status_code == 200
    assert (await client.post("/admin/api/cards", json={"number": "8600 4444 5555 6666", "holder": "Y"}, headers=A)).status_code == 200
    a, b = await mk(client, "a"), await mk(client, "b")
    assert a["pay_amount"] == b["pay_amount"] == 50000 and a["card_number"] != b["card_number"]


async def test_admin_requires_token(client):
    assert (await client.get("/admin/api/dashboard")).status_code == 401
    assert (await client.post("/admin/api/login", json={"password": "x"})).status_code == 401
    tok = (await client.post("/admin/api/login", json={"password": "pw"})).json()["token"]
    assert (await client.get("/admin/api/dashboard", headers={"Authorization": f"Bearer {tok}"})).status_code == 200
