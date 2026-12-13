"""Аутентификация портала: сессии (HMAC), мастер-ключ как пароль,
Google OAuth и валидация Telegram Mini App (WebAppInitData).

Всё, что можно — чистые функции без сети, покрыты тестами.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import parse_qsl

import aiohttp
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

_SESSION_TTL = 7 * 24 * 3600

# Короткоживущий WS-тикет (query): в access-логах/proxy оседает только он,
# а не долгоживущая сессия. Неймспейсы sub: "tma-confirm:*" (miniapp),
# "ws:*" (сокет). HTTP-сессией считаются только остальные sub.
WS_TICKET_TTL = 60

# Провайдеры id_token Google (защита от подмены issuer).
_GOOGLE_ISS = {"https://accounts.google.com", "accounts.google.com"}
_ID_TOKEN_LEEWAY = 60
_GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_MAX_JWKS_BYTES = 128 * 1024
_MAX_ID_TOKEN_BYTES = 16 * 1024
_MAX_JWKS_TTL = 300


# Допуск часового скоса для auth_date из будущего (Mini App, п.1 ТЗ этапа 3).
_TMA_FUTURE_LEEWAY = 60

# 64 hex-символа — формат мастер-ключа БД. Hex нечувствителен к регистру:
# именно для него сравниваем в нижнем регистре. Для всего остального (PIN) —
# строго case-sensitive, чтобы не урезать энтропию алфавитных паролей вдвое.
_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _parse_id_token(id_token: str, expected_aud: str, expected_nonce: str = "") -> dict | None:
    """Декодирует payload Google id_token.

    Проверки: формат JWT, aud == наш client_id, iss == Google, exp/nbf/iat в
    пределах допуска. Если в запрос авторизации был передан nonce — должен
    вернуться в id_token (иначе token переигран). Это только проверка claims;
    google_exchange отдельно обязательно проверяет криптографическую подпись.
    """
    if not id_token:
        return None
    try:
        _header, claims, _sig = id_token.split(".")
        payload = json.loads(_unb64url(claims).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("aud") != expected_aud:
        return None
    if not isinstance(payload.get("iss"), str) or payload["iss"] not in _GOOGLE_ISS:
        return None
    if expected_nonce and payload.get("nonce") != expected_nonce:
        return None
    now = time.time()
    try:
        exp = int(payload.get("exp", 0))
        nbf = int(payload.get("nbf", 0))
        iat = int(payload.get("iat", 0))
    except (TypeError, ValueError, OverflowError):
        return None
    if exp <= 0 or now > exp + _ID_TOKEN_LEEWAY:
        return None
    if nbf and now < nbf - _ID_TOKEN_LEEWAY:
        return None
    if iat and iat > now + _ID_TOKEN_LEEWAY:
        return None
    if payload.get("email_verified") is not True:
        return None
    return payload


def _strict_b64url(value: str) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid JWT segment")
    result = _unb64url(value)
    if _b64url(result) != value:
        raise ValueError("Non-canonical JWT segment")
    return result


def _verify_google_signature(token: str, jwks: object) -> bool:
    """Accept only a unique Google RSA signing key and an RS256 signature."""
    try:
        if len(token) > _MAX_ID_TOKEN_BYTES:
            return False
        header, claims, signature = token.split(".")
        metadata = json.loads(_strict_b64url(header))
        if (not isinstance(metadata, dict) or metadata.get("alg") != "RS256"
                or "crit" in metadata or metadata.get("b64", True) is not True):
            return False
        kid = metadata.get("kid")
        if not isinstance(kid, str) or not kid:
            return False
        if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
            return False
        keys = [key for key in jwks["keys"] if isinstance(key, dict) and key.get("kid") == kid]
        if len(keys) != 1:
            return False
        key = keys[0]
        if key.get("kty") != "RSA" or key.get("alg") != "RS256" or key.get("use") != "sig":
            return False
        n = int.from_bytes(_strict_b64url(key["n"]), "big")
        e = int.from_bytes(_strict_b64url(key["e"]), "big")
        if not 2048 <= n.bit_length() <= 4096 or e != 65537:
            return False
        _strict_b64url(claims)
        public_key = rsa.RSAPublicNumbers(e, n).public_key()
        public_key.verify(_strict_b64url(signature), f"{header}.{claims}".encode("ascii"),
                          padding.PKCS1v15(), hashes.SHA256())
        return True
    except Exception:  # malformed key, token or invalid signature; fail closed
        return False


def _jwks_ttl(headers) -> int:
    """Conservative HTTP freshness: no explicit lifetime means no cache."""
    directives = [part.strip().lower() for part in headers.get("Cache-Control", "").split(",")]
    if any(part.split("=", 1)[0] in {"no-cache", "no-store"} for part in directives):
        return 0
    ages = [part.split("=", 1)[1] for part in directives if part.startswith("max-age=")]
    if len(ages) != 1 or not re.fullmatch(r"[0-9]{1,10}", ages[0]):
        return 0
    age = headers.get("Age", "0")
    if not re.fullmatch(r"[0-9]{1,10}", age):
        return 0
    return max(0, min(_MAX_JWKS_TTL, int(ages[0]) - int(age)))


class _GoogleKeyCache:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.keys: dict | None = None
        self.expires = 0.0


# The portal runs on one event loop. Never reuse a lock across loops.
_google_cache_loop: asyncio.AbstractEventLoop | None = None
_google_cache: _GoogleKeyCache | None = None


async def _google_signature_valid(token: str, timeout_s: float) -> bool:
    global _google_cache_loop, _google_cache
    loop = asyncio.get_running_loop()
    if _google_cache_loop is not loop or _google_cache is None:
        _google_cache_loop = loop
        _google_cache = _GoogleKeyCache()
    cache = _google_cache
    async with cache.lock:
        if cache.keys is not None and time.monotonic() < cache.expires:
            # Unknown kid is rejected until freshness expires; untrusted tokens
            # cannot force repeated fetches during the short cache window.
            return _verify_google_signature(token, cache.keys)
        cache.keys = None
        cache.expires = 0.0
        # Fetch only the pinned HTTPS endpoint; never use a URL from a token.
        try:
            started = time.monotonic()
            timeout = aiohttp.ClientTimeout(total=min(10.0, max(1.0, timeout_s)))
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(_GOOGLE_JWKS_URL, allow_redirects=False) as resp:
                    if resp.status != 200:
                        return False
                    ttl = _jwks_ttl(resp.headers)
                    body = bytearray()
                    async for chunk in resp.content.iter_chunked(16384):
                        body.extend(chunk)
                        if len(body) > _MAX_JWKS_BYTES:
                            return False
            keys = json.loads(body)
            valid = _verify_google_signature(token, keys)
            if valid and ttl:
                cache.keys = keys
                cache.expires = started + ttl
            return valid
        except Exception:
            return False


def sign_token(secret: str, sub: str, name: str = "", ttl: int = _SESSION_TTL) -> str:
    """Подписанная сессия: payload.sub signed HMAC-SHA256(secret).

    jti — случайный идентификатор сессии: по нему logout-инвалидация
    (см. api._revoked) может аннулировать выдачу до истечения TTL.
    """
    payload = {
        "sub": sub,
        "name": name,
        "jti": secrets.token_hex(8),
        "exp": int(time.time()) + ttl,
    }
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64url(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_token(secret: str, token: str) -> dict | None:
    """Возвращает payload, если подпись верна и срок не истёк."""
    try:
        body, sig = token.rsplit(".", 1)
    except ValueError:
        return None
    if not body.isascii() or not sig.isascii():
        return None
    expected = _b64url(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_unb64url(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    try:
        exp = int(payload.get("exp", 0))
    except (TypeError, ValueError, OverflowError):
        return None
    if exp < time.time():
        return None
    return payload


def is_session_sub(sub: object) -> bool:
    """True, если sub — HTTP-сессия пользователя, а не технический токен.

    Технические неймспейсы тем же HMAC-ключом/форматом подписываются,
    но сессией не являются: "tma-confirm:*" (miniapp export), "ws:*" (сокет).
    Их принятие как сессии — privilege confusion (confirm-токен давал бы
    доступ ко всему web-API).
    """
    if not isinstance(sub, str) or not sub:
        return False
    return not (sub.startswith("tma-confirm:") or sub.startswith("ws:"))


def issue_ws_ticket(secret: str, sub: str, name: str = "") -> str:
    """Короткий (60с) тикет только для WS-handshake в query. Не сессия."""
    return sign_token(secret, f"ws:{sub}", name, ttl=WS_TICKET_TTL)


def check_master_key(actual: str, given: str) -> bool:
    """«Тот самый пароль» = мастер-ключ фармера. Сравнение в константное время.

    Для 64-hex мастер-ключа регистр не важен (hex case-insensitive). Для
    коротких PIN (разрешённая деградация веб-входа) сравнение строго
    case-sensitive: downcasing уполовинил бы пространство алфавитных паролей.
    """
    if not actual or not given:
        return False
    actual = actual.strip()
    given = given.strip()
    if _HEX64.match(actual) and _HEX64.match(given):
        return hmac.compare_digest(actual.lower(), given.lower())
    # compare_digest для str принимает только ASCII: кириллический/юникодный PIN
    # падал бы TypeError (500 вместо 401). Переводим в bytes (utf-8) — сравнение
    # остаётся константным по времени и корректным для любых символов.
    return hmac.compare_digest(actual.encode("utf-8"), given.encode("utf-8"))


# Fixed parameters: the verifier cannot request an unbounded memory cost.
_PASSWORD_HASH = re.compile(r"^scrypt-v1\$([0-9a-f]{32})\$([0-9a-f]{64})$")


def valid_password_hash(verifier: str) -> bool:
    return bool(_PASSWORD_HASH.fullmatch(verifier))


def _password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=3,
                          maxmem=64 * 1024 * 1024, dklen=32)


def make_password_hash(password: str) -> str:
    """Generate a salted verifier locally; the password itself is not stored."""
    if len(password) < 12:
        raise ValueError("Portal password must be at least 12 characters")
    salt = secrets.token_bytes(16)
    return f"scrypt-v1${salt.hex()}${_password_digest(password, salt).hex()}"


def verify_password_hash(verifier: str, password: str) -> bool:
    match = _PASSWORD_HASH.fullmatch(verifier)
    if match is None:
        return False
    return hmac.compare_digest(_password_digest(password, bytes.fromhex(match[1])), bytes.fromhex(match[2]))


def _hmac_sha256(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def validate_telegram_init_data(bot_token: str, init_data: str, max_age: int = 10 * 60) -> dict | None:
    """Проверка данных мини-аппа, подписанных Telegram секретом бота.

    Возвращает dict с user (json) при валидной подписи, иначе None.
    Отбрасывает устаревшие подписи (по auth_date) — защита от повторного
    воспроизведения старого initData. Окно по умолчанию — 10 минут
    (Telegram рекомендует отсекать старые подписи в пределах минут:
    проскочивший QQuery в чужие руки не должен жить сутки).
    """
    if not init_data:
        return None
    pairs = parse_qsl(init_data, keep_blank_values=True)
    items = dict(pairs)
    if len(items) != len(pairs):
        return None
    received_hash = items.pop("hash", None)
    if not received_hash or not re.fullmatch(r"[0-9a-f]{64}", received_hash):
        return None
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(items.items()))
    secret_key = _hmac_sha256(b"WebAppData", bot_token.encode("utf-8"))
    computed = _hmac_sha256(secret_key, check_string.encode("utf-8")).hex()
    if not hmac.compare_digest(computed, received_hash):
        return None
    try:
        auth_date = int(items.get("auth_date", "0"))
    except ValueError:
        return None
    now = time.time()
    if auth_date <= 0 or auth_date > now + _TMA_FUTURE_LEEWAY:
        # Подпись из будущего — тоже отказ (п.1 ТЗ этапа 3).
        return None
    if now - auth_date > max_age:
        return None
    user = items.get("user")
    try:
        decoded = json.loads(user) if user else {}
    except ValueError:
        return None
    return decoded if isinstance(decoded, dict) else None


async def google_exchange(
    code: str, client_id: str, client_secret: str, redirect_uri: str, code_verifier: str = "", nonce: str = "",
    breaker=None, timeout_s: float = 20.0,
) -> dict | None:
    """Обмен кода авторизации Google на данные профиля (email, name).

    Возвращает {"email": ..., "name": ..., "sub": ...} при успехе.
    Сетевой вызов идёт через CircuitBreaker (если передан) с ретраями
    и жёстким таймаутом: висящий Google не должен вешать хендлер.
    """
    from portal.shield.breaker import run_with_retry

    token_url = "https://oauth2.googleapis.com/token"
    data = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    if code_verifier:
        data["code_verifier"] = code_verifier

    async def _post():
        timeout = aiohttp.ClientTimeout(total=max(1.0, timeout_s))
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(token_url, data=data, allow_redirects=False) as resp:
                if resp.status != 200:
                    return None
                return await resp.json()

    try:
        tokens = await run_with_retry(_post, attempts=3, breaker=breaker)
    except Exception:  # noqa: BLE001 — брейкер открыт / сеть легла: тихий отказ
        return None
    if not isinstance(tokens, dict) or not tokens:
        return None
    id_token = tokens.get("id_token")
    if not isinstance(id_token, str) or not id_token or len(id_token) > _MAX_ID_TOKEN_BYTES:
        return None
    payload = _parse_id_token(id_token, client_id, expected_nonce=nonce)
    if payload is None:
        return None
    email, name, sub = payload.get("email"), payload.get("name", ""), payload.get("sub")
    if not all(isinstance(value, str) for value in (email, name, sub)) or not email or not sub:
        return None
    if not await _google_signature_valid(id_token, timeout_s):
        return None
    return {"email": email.lower(), "name": name, "sub": sub}


def csrf_state(secret: str) -> str:
    # HMAC-привязка к secret запуска: state = rand + sig(rand, secret).
    # Верификация сверяет подпись, а не только charset — подделка без secret не проходит.
    # Разделитель "~" (вне base64url и вне "." разделителя oauth-cookie).
    rand = secrets.token_urlsafe(18)
    sig = hmac.new(secret.encode("utf-8"), rand.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"{rand}~{sig_b64}"


def verify_csrf_state(secret: str, state: str) -> bool:
    if not state or len(state) < 16 or len(state) > 256:
        return False
    if "~" in state:
        if state.count("~") != 1:
            return False
        rand, sig_b64 = state.split("~", 1)
        if not rand or not sig_b64:
            return False
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        if not (set(rand) <= allowed and set(sig_b64) <= allowed):
            return False
        try:
            pad = "=" * (-len(sig_b64) % 4)
            sig = base64.urlsafe_b64decode(sig_b64 + pad)
        except Exception:  # noqa: BLE001
            return False
        exp = hmac.new(secret.encode("utf-8"), rand.encode("ascii"), hashlib.sha256).digest()
        return hmac.compare_digest(sig, exp)
    if "." in state:
        return False
    # Legacy-формат (только rand): принимаем по charset, итоговая привязка —
    # сравнение с cookie в хендлере. Новые state всегда с подписью.
    if set(state) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"):
        return len(state) >= 16
    return False


def pkce_pair() -> tuple[str, str]:
    """code_verifier / code_challenge (S256) для Google OAuth."""
    verifier = base64.urlsafe_b64encode(os.urandom(48)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge
