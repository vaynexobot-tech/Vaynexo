"""Telegram bank botlari (@HUMOcardbot, @CardXabarBot) xabarlarini o'qib, kirimlarni avtomatik biriktiradi.

Admin ulagan Telegram akkaunt nomidan faqat ro'yxatdagi bank botlari o'qiladi; hech narsa yuborilmaydi.
Sessiya va API hash bazada shifrlangan saqlanadi. Faqat BITTA jarayon (worker) ishlatilsin.
"""

import asyncio
import logging

from sqlalchemy import func, select

from .config import settings
from .crypto import decrypt, encrypt
from .db import LOCK, SessionLocal
from .models import Setting, Topup, now
from .notify import notify_admin
from .parsing import parse_bank_message
from .service import PayError, register_incoming, get_text, set_text

log = logging.getLogger(__name__)

DEFAULT_BOTS = ["HUMOcardbot", "CardXabarBot"]
K_SESSION, K_API_ID, K_API_HASH, K_ACCOUNT, K_BOTS = "_tg_session", "_tg_api_id", "_tg_api_hash", "_tg_account", "_tg_bots"
K_LAST, K_SEEN = "_tg_last:", "_tg_seen:"

_wake = asyncio.Event()
_state: dict = {"connected": False, "error": None, "generation": 0}
_login: dict = {}


def wake() -> None:
    _wake.set()


async def _get(keys: list[str]) -> dict[str, str]:
    async with SessionLocal() as s:
        rows = (await s.execute(select(Setting.key, Setting.value).where(Setting.key.in_(keys)))).all()
    return dict(rows)


async def _set(values: dict[str, str | None]) -> None:
    async with SessionLocal() as s:
        for k, v in values.items():
            await set_text(s, k, v)
        await s.commit()


def _clean_bot(name: str) -> str:
    name = name.strip().lstrip("@").split("/")[-1]
    if not name or not all(c.isalnum() or c == "_" for c in name) or len(name) > 64:
        raise PayError("bad_bot", f"Bot nomi noto'g'ri: {name or '—'}")
    return name


async def get_bots() -> list[str]:
    v = (await _get([K_BOTS])).get(K_BOTS)
    return [b for b in v.split(",") if b] if v is not None else list(DEFAULT_BOTS)


async def set_bots(bots: list[str]) -> list[str]:
    clean = list(dict.fromkeys(_clean_bot(b) for b in bots if b.strip()))[:10]
    await _set({K_BOTS: ",".join(clean)})
    wake()
    return clean


async def _api() -> tuple[int, str] | None:
    d = await _get([K_API_ID, K_API_HASH])
    api_id = d.get(K_API_ID) or (str(settings.tg_api_id) if settings.tg_api_id else "")
    api_hash = decrypt(d.get(K_API_HASH)) if d.get(K_API_HASH) else settings.tg_api_hash
    return (int(api_id), api_hash) if api_id.isdigit() and api_hash else None


async def status() -> dict:
    bots = await get_bots()
    d = await _get([K_SESSION, K_ACCOUNT, *(K_SEEN + b for b in bots)])
    seen = {}
    for b in bots:
        if v := d.get(K_SEEN + b):
            at, _, amount = v.partition("|")
            seen[b] = {"at": at, "amount": int(amount or 0)}
    return {"api_ready": await _api() is not None, "logged_in": bool(d.get(K_SESSION)), "account": d.get(K_ACCOUNT),
            "connected": _state["connected"], "error": _state["error"], "bots": bots, "seen": seen, "login_step": _login.get("step")}


def _client(session_str: str, api: tuple[int, str]):
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    return TelegramClient(StringSession(session_str), api[0], api[1], receive_updates=False, device_model="P2P-Pay server", app_version="1.0")


async def save_api(api_id: str, api_hash: str) -> None:
    api_id, api_hash = api_id.strip(), api_hash.strip()
    if not api_id.isdigit() or len(api_hash) != 32:
        raise PayError("bad_api", "API ID raqam, API hash 32 belgili bo'lishi kerak (my.telegram.org)")
    await _set({K_API_ID: api_id, K_API_HASH: encrypt(api_hash)})


def _tg_err(e: Exception) -> str:
    name = type(e).__name__
    return {"PhoneNumberInvalidError": "telefon raqami noto'g'ri", "PhoneCodeInvalidError": "kod noto'g'ri",
            "PhoneCodeExpiredError": "kod eskirgan, qayta so'rang", "PasswordHashInvalidError": "ikki bosqichli parol noto'g'ri",
            "FloodWaitError": f"juda ko'p urinish, {getattr(e, 'seconds', 60)} soniyadan keyin",
            "ApiIdInvalidError": "API ID / hash noto'g'ri", "PhoneNumberBannedError": "raqam bloklangan"}.get(name, name)


async def _drop_login() -> None:
    c = _login.pop("client", None)
    _login.clear()
    if c:
        try:
            await c.disconnect()
        except Exception:  # noqa: BLE001
            pass


async def send_code(phone: str) -> None:
    api = await _api()
    if not api:
        raise PayError("no_api", "Avval API ID va API hash kiriting")
    phone = "+" + "".join(c for c in phone if c.isdigit())
    if len(phone) < 10:
        raise PayError("bad_phone", "Telefon raqamini to'liq kiriting: +998 90 123 45 67")
    await _drop_login()
    client = _client("", api)
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
    except Exception as e:  # noqa: BLE001
        await client.disconnect()
        raise PayError("tg_code", f"Kod yuborilmadi: {_tg_err(e)}") from None
    _login.update(step="code", phone=phone, hash=sent.phone_code_hash, client=client)


async def sign_in(code: str | None, password: str | None) -> dict:
    from telethon.errors import SessionPasswordNeededError

    client = _login.get("client")
    if not client:
        raise PayError("no_login", "Avval kod so'rang")
    try:
        if _login["step"] == "code":
            try:
                await client.sign_in(_login["phone"], (code or "").strip().replace(" ", ""), phone_code_hash=_login["hash"])
            except SessionPasswordNeededError:
                _login["step"] = "password"
                return {"need_password": True}
        else:
            await client.sign_in(password=password or "")
        me = await client.get_me()
        session_str = client.session.save()
    except PayError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PayError("tg_login", f"Kirish bo'lmadi: {_tg_err(e)}") from None
    account = f"@{me.username}" if me.username else f"{me.first_name or ''} ···{(me.phone or '')[-4:]}".strip()
    await _drop_login()
    await _set({K_SESSION: encrypt(session_str), K_ACCOUNT: account})
    _state["generation"] += 1
    wake()
    return {"ok": True, "account": account}


async def logout() -> None:
    await _drop_login()
    sess = decrypt((await _get([K_SESSION])).get(K_SESSION))
    api = await _api()
    await _set({K_SESSION: None, K_ACCOUNT: None})
    _state["generation"] += 1
    wake()
    if sess and api:
        try:
            await asyncio.sleep(2)
            c = _client(sess, api)
            await c.connect()
            await c.log_out()
        except Exception:  # noqa: BLE001
            log.warning("Telegram sessiyasi yopilmadi (allaqachon yopilgan bo'lishi mumkin)")


async def process_messages(bot: str, messages: list) -> int:
    """Bank botidan kelgan yangi xabarlar (eskidan yangiga). Avtomatik biriktirilganlar sonini qaytaradi."""
    matched = 0
    for m in messages:
        raw = getattr(m, "message", None) or ""
        if getattr(m, "out", False) or not raw:
            continue
        amount = parse_bank_message(raw)
        if not amount:
            continue
        async with LOCK, SessionLocal() as s:
            inc, warn = await register_incoming(s, amount, "telegram", raw[:1000], external_id=f"tg:{bot}:{m.id}")
            await s.commit()
        if warn:
            await notify_admin(warn)
        if inc is not None and inc.status == "matched":
            matched += 1
        await _set({K_SEEN + bot: f"{now().isoformat()}|{amount}"})
    return matched


async def _active_topups() -> bool:
    async with SessionLocal() as s:
        n = await s.scalar(select(func.count()).select_from(Topup).where(Topup.status.in_(("pending", "checking"))))
    return bool(n)


async def _poll(client) -> None:
    bots = await get_bots()
    d = await _get([K_LAST + b for b in bots])
    for bot in bots:
        try:
            last = int(d.get(K_LAST + bot) or 0)
            if last == 0:  # birinchi ulanish: eski tarix hisoblanmaydi
                msgs = await client.get_messages(bot, limit=1)
                if msgs:
                    await _set({K_LAST + bot: str(msgs[0].id)})
                continue
            msgs = list(reversed(await client.get_messages(bot, min_id=last, limit=50)))
            if msgs:
                await process_messages(bot, msgs)
                await _set({K_LAST + bot: str(max(m.id for m in msgs))})
        except Exception as e:  # noqa: BLE001
            log.warning("Bank boti o'qilmadi (%s): %s", bot, e)
            _state["error"] = f"@{bot}: {_tg_err(e)}"


async def _sleep(seconds: float) -> None:
    try:
        await asyncio.wait_for(_wake.wait(), seconds)
    except asyncio.TimeoutError:
        pass
    _wake.clear()


async def run_forever() -> None:
    while True:
        try:
            api = await _api()
            sess = decrypt((await _get([K_SESSION])).get(K_SESSION))
            if not (api and sess):
                _state.update(connected=False, error=None)
                await _sleep(60)
                continue
            await _run_client(sess, api)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("Telegram bank kuzatuvi xatosi")
            _state.update(connected=False, error=_tg_err(e))
            await _sleep(60)


async def _run_client(sess: str, api: tuple[int, str]) -> None:
    gen = _state["generation"]
    client = _client(sess, api)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            _state.update(connected=False, error="Sessiya yopilgan — akkauntni qaytadan ulang")
            await _set({K_SESSION: None})
            return
        _state.update(connected=True, error=None)
        while _state["generation"] == gen:
            _state["error"] = None
            await _poll(client)
            await _sleep(8 if await _active_topups() else 45)
    finally:
        _state["connected"] = False
        await client.disconnect()
