import base64
import hashlib
import hmac
import time

from cryptography.fernet import Fernet, InvalidToken

from .config import settings


def _fernet() -> Fernet:
    key = settings.encryption_key
    if not key:  # kalit berilmasa — admin parolidan barqaror kalit (tavsiya: ENCRYPTION_KEY ni o'zingiz bering)
        key = base64.urlsafe_b64encode(hashlib.sha256(("p2p-pay:" + settings.admin_password).encode()).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def safe_eq(a: str | None, b: str | None) -> bool:
    """Doimiy vaqtda taqqoslash. Bo'sh kalit hech qachon mos kelmaydi."""
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode(), b.encode())


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# ---- admin sessiya tokeni (parol bilan imzolangan, 12 soat)
def make_admin_token(ttl: int = 12 * 3600) -> str:
    exp = str(int(time.time()) + ttl)
    sig = hmac.new(("admin:" + settings.admin_password).encode(), exp.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def check_admin_token(token: str | None) -> bool:
    if not token or not settings.admin_password or "." not in token:
        return False
    exp, _, sig = token.partition(".")
    good = hmac.new(("admin:" + settings.admin_password).encode(), exp.encode(), hashlib.sha256).hexdigest()
    return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, good)
