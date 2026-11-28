# P2P-Pay — kartaga o'tkazma orqali to'lov qabul qilish moduli

Istalgan Telegram botga (yoki saytga) qo'shiladi. Foydalanuvchi **noyob summa**ni kartangizga o'tkazadi →
bank xabari (SMS yoki Telegram bank boti) o'qiladi → to'lov **avtomatik** tasdiqlanadi → botingizga **imzolangan webhook** boradi.
Admin panel: `http://SERVER:8080/admin`.

## Qanday ishlaydi
1. Botingiz `POST /api/v1/topups` → `pay_amount` (masalan 50 100), karta raqami, muddat oladi.
2. Foydalanuvchiga: «kartaga aynan shu summani o'tkazing». Bir xil summa ikki odamga berilmaydi (band bo'lsa +100 so'm yoki boshqa karta).
3. Bank xabari kelsa (SMS yoki Telegram bank bot) — summa + karta oxirgi 4 raqami bo'yicha so'rov topiladi → `paid`.
4. Modul botingizga `topup.paid` webhook yuboradi. Siz balansni shu paytda to'ldirasiz.
5. Xabar kelmasa: foydalanuvchi «To'ladim» (`/claim`) bosadi → `checking`; N daqiqadan so'ng adminga xabar; admin panelda tasdiqlaydi/rad etadi.
6. Muddati o'tgan so'rovga ham 24 soat ichida kelgan to'lov topiladi (kech to'lagan foydalanuvchi yo'qolmaydi).

## O'rnatish (5 daqiqa)
```bash
cp .env.example .env      # API_KEY, ADMIN_PASSWORD, WEBHOOK_URL, WEBHOOK_SECRET, CARD_NUMBER ... ni to'ldiring
docker compose up -d      # yoki: pip install -r requirements.txt && uvicorn p2p_pay.main:app --port 8080
```
Tasodifiy kalitlar: `python -c "import secrets;print(secrets.token_urlsafe(32))"`.
`ENCRYPTION_KEY` (Telegram sessiyasi uchun): `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"` — **yo'qotmang**.
Internetga **HTTPS** orqali chiqaring (Caddy/nginx). **Faqat 1 worker** ishlating.

## Botga ulash
`client/p2p_client.py` ni botingizga nusxalang (faqat `httpx` kerak). To'liq aiogram misoli: `client/aiogram_example.py`.
```python
pay = P2PPay("https://pay.example.uz", API_KEY)
t = await pay.create_topup(user_id, 50000)      # t["pay_amount"], t["card_number"], t["expires_at"]
await pay.claim(t["id"])                         # «To'ladim» bosilganda
```
Webhook (sizning botingizda qabul qilinadi): `POST WEBHOOK_URL`, tana — JSON `{"event": "topup.paid|topup.rejected|topup.expired", "topup": {...}}`.
Sarlavhalar: `X-Signature: sha256=<HMAC-SHA256(WEBHOOK_SECRET, tana)>`, `X-Idempotency-Key: topup-<id>-<event>`.
**Imzoni tekshiring** (`verify_webhook`) va `topup.id` bo'yicha takroriy bajarishdan himoyalaning. 2xx qaytarmasangiz — qayta uriniladi (10 s … 1 soat oraliq, 20 marta); admin panelda «Webhook» bo'limida ko'rinadi.

## API (`X-API-Key` sarlavhasi)
| Usul | Manzil | Vazifa |
|---|---|---|
| POST | `/api/v1/topups` `{user_id, amount, meta?}` | so'rov yaratish (foydalanuvchining eski kutayotgan so'rovi bekor bo'ladi) |
| GET | `/api/v1/topups/{id}` | holat |
| GET | `/api/v1/topups?user_id=…` | foydalanuvchi tarixi |
| POST | `/api/v1/topups/{id}/claim` | «To'ladim» |
| POST | `/api/v1/topups/{id}/cancel` | bekor qilish (faqat `pending`) |
| GET | `/api/v1/config` | min/max/muddat |
| POST | `/api/sms?key=SMS_SECRET` | SMS-yo'naltirgich uchun |

Holatlar: `pending → checking → paid | rejected`, `expired`, `cancelled`. Xatolar: `{"error": kod, "message": matn}`.

## Bank xabarini olish (ikki yo'l, ikkalasi ham ishlaydi)
**A) Telegram bank botlari — to'liq avtomatik, telefon kerak emas.** Admin panel → «Telegram bank»: my.telegram.org dan API ID/hash → telefon → kod.
Akkauntingiz @HUMOcardbot / @CardXabarBot ga ulangan bo'lsin (kartangiz bildirishnomasi). Faqat shu botlar o'qiladi, hech narsa yuborilmaydi.
**B) SMS-yo'naltirgich** (Android): «SMS Forwarder» kabi ilovada bank SMS'larini `https://DOMEN/api/sms?key=SMS_SECRET` ga POST qiling (admin panel → «SMS» da tayyor manzil bor). Telefon doim yoniq va internetda bo'lishi kerak.
Qo'lda holat: admin panel → «Kirimlar» → qo'lda kirim qo'shish yoki biriktirish.

## Admin panel
Bosh (statistika) · To'lovlar (tasdiq/rad) · Kirimlar (biriktirish/qo'lda qo'shish) · Kartalar (bir nechta, taqsimlanadi) · SMS · Telegram bank · Webhook (qayta yuborish) · Sozlamalar (min/max, taymer, kech to'lov, eslatma).
Adminga Telegram ogohlantirishi: `NOTIFY_BOT_TOKEN` + `NOTIFY_CHAT_ID` (biriktirilmagan kirim, javobsiz «To'ladim»).

## Xavfsizlik
- API kalit va admin parol faqat `.env` da; admin token 12 soat; SMS manzili maxfiy kalit bilan.
- Webhook HMAC bilan imzolanadi; takroriy yuborish xavfsiz (idempotent).
- Takroriy bank xabari ikki marta hisoblanmaydi (dedupe).
- Telegram sessiya va API hash bazada shifrlangan.
- Bu modul to'lov **tasdiqlaydi**, pulni saqlamaydi — balans sizning botingizda.

## Cheklovlar
- Bitta worker (ichki qulf — bitta jarayon uchun). Bazani SQLite yoki Postgres (`DATABASE_URL=postgresql+asyncpg://...`) qilish mumkin.
- Bank xabari formati o'zgarsa `p2p_pay/parsing.py` ni moslang.

## Testlar
`pip install -r requirements-dev.txt && pytest`
