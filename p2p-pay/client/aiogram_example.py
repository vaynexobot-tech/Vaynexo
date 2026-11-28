"""aiogram 3 + FastAPI misoli: /pay 50000 → karta va noyob summa → «To'ladim» → webhook orqali balans.

Ishga tushirish: uvicorn client.aiogram_example:app --port 8081  (botingizning o'z jarayoni)
"""

import asyncio
import json
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from fastapi import FastAPI, HTTPException, Request

from p2p_client import P2PPay, P2PError, verify_webhook

bot = Bot(os.environ["BOT_TOKEN"])
dp = Dispatcher()
pay = P2PPay(os.environ.get("P2P_URL", "http://localhost:8080"), os.environ["P2P_API_KEY"])
WEBHOOK_SECRET = os.environ["P2P_WEBHOOK_SECRET"]
BALANCES: dict[int, int] = {}  # NAMUNA: o'zingizning bazangizga almashtiring
DONE: set[int] = set()  # NAMUNA: takroriy webhookdan himoya (bazada saqlang)


@dp.message(Command("pay"))
async def cmd_pay(m: Message):
    try:
        amount = int((m.text or "").split()[1].replace(" ", ""))
        t = await pay.create_topup(m.from_user.id, amount)
    except (IndexError, ValueError):
        return await m.answer("Misol: /pay 50000")
    except P2PError as e:
        return await m.answer(f"❌ {e}")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ To'ladim", callback_data=f"paid:{t['id']}")]])
    await m.answer(f"💳 Kartaga aynan <b>{t['pay_amount']:,}</b> so'm o'tkazing:\n<code>{t['card_number']}</code>\n{t['card_holder']}\n"
                   f"Muddat: 10 daqiqa. To'lagach «To'ladim» bosing.", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("paid:"))
async def cb_paid(c: CallbackQuery):
    try:
        await pay.claim(int(c.data.split(":")[1]))
    except P2PError as e:
        return await c.answer(str(e), show_alert=True)
    await c.answer("Tekshirilmoqda…")


app = FastAPI()


@app.on_event("startup")
async def _start():
    asyncio.create_task(dp.start_polling(bot))


@app.post("/p2p/webhook")
async def webhook(request: Request):
    body = await request.body()
    if not verify_webhook(WEBHOOK_SECRET, body, request.headers.get("X-Signature")):
        raise HTTPException(401)
    ev = json.loads(body)
    t = ev["topup"]
    uid = int(t["user_id"])
    if ev["event"] == "topup.paid" and t["id"] not in DONE:  # idempotent
        DONE.add(t["id"])
        BALANCES[uid] = BALANCES.get(uid, 0) + t["requested_amount"]  # yoki pay_amount — o'zingiz hal qilasiz
        await bot.send_message(uid, f"✅ Balansingiz {t['requested_amount']:,} so'mga to'ldirildi")
    elif ev["event"] == "topup.rejected":
        await bot.send_message(uid, f"❌ To'lov rad etildi: {t['reject_reason']}")
    return {"ok": True}
