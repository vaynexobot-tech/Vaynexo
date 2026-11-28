"""Bank xabarini (SMS, Humo/Uzcard bot) tahlil qilish: kirim summasi va karta oxirgi 4 raqami."""

import re

_INCOME_WORDS = (
    "popolnen", "пополнен", "zachislen", "зачислен", "postuplen", "поступлен", "kirim", "tushdi",
    "perevod na kartu", "перевод на карту", "to'ldirildi", "toldirildi", "to'ldirish", "received", "credit", "➕",
)
_WEAK_INCOME = ("p2p", "o'tkazma", "otkazma", "perevod", "перевод")
_EXPENSE_WORDS = (
    "spisan", "списан", "oplata", "оплата", "pokupka", "покупка", "chiqim", "yechildi", "snyat", "снят",
    "perevod s kart", "перевод с карт", "platezh", "платеж", "платёж", "➖",
)
_AMOUNT_RE = re.compile(
    r"(?<![\d*•])([+]?\s?\d{1,3}(?:[  .,]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*(?:uzs|сум|so['ʻ’]?m|sum)(?!\w)",
    re.IGNORECASE,
)
_CARD_RE = re.compile(r"(?:\*{1,}|•+|x{2,}|X{2,}|\.{2,})\s?(\d{4})(?!\d)|\b\d{4,6}[*•xX]{2,}\d{0,4}?(\d{4})\b")


def parse_bank_message(raw: str) -> int | None:
    """Kirim summasi (so'mda). Kirim bo'lmasa (chiqim, to'lov) — None."""
    low = raw.lower()
    if "➖" in raw:
        return None
    strong = "➕" in raw or any(w in low for w in _INCOME_WORDS)
    if any(w in low for w in _EXPENSE_WORDS) and not strong:
        return None
    if not strong and "+" not in raw and not any(w in low for w in _WEAK_INCOME):
        return None
    m = _AMOUNT_RE.search(raw)
    if not m:
        return None
    whole = re.sub(r"[^\d]", "", m.group(1))
    return int(whole) if whole else None


def parse_card_last4(raw: str | None) -> str | None:
    """«*5276», «5614***5276», «••5276» → «5276»."""
    if not raw:
        return None
    m = _CARD_RE.search(raw)
    return (m.group(1) or m.group(2)) if m else None


def last4(number: str | None) -> str:
    return re.sub(r"\D", "", number or "")[-4:]


def card_kind(number: str) -> str:
    d = re.sub(r"\D", "", number)
    if d.startswith(("8600", "5614", "6262")):
        return "Uzcard"
    if d.startswith("9860"):
        return "Humo"
    if d.startswith("4"):
        return "Visa"
    if d[:2] in ("51", "52", "53", "54", "55"):
        return "Mastercard"
    return "Karta"


def clean_card(number: str) -> str:
    d = re.sub(r"\D", "", number or "")
    if len(d) != 16:
        raise ValueError("Karta raqami 16 ta raqam bo'lsin")
    return " ".join(d[i:i + 4] for i in range(0, 16, 4))
