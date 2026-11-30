"""Форма блоба кошельков — единственное, что отличает шифротекст от адресной книги.

Кошельки уезжают в публичную ветку gh-pages как канал доставки для облачного
бота (`botforge/bot.py` читает WALLETS_URL). Ключ там не публикуется никогда,
но публикуется шифротекст, и пока файл лежит в интернете, цена ошибки —
не «битый канал», а раскрытая адресная книга. Поэтому и паблишер, и скан
опубликованной витрины требуют ровно то, что отдаёт
tools/sync_wallets_blob.encrypt_wallets, а не «похожий JSON».

    shape_reason(blob) -> str | None   — почему блоб нельзя публиковать (None — можно)
    file_reason(text) -> str | None    — то же для уже сериализованного JSON

Stdlib only: модуль читают CI-гейты, где зависимости проекта не установлены.
"""

from __future__ import annotations

import json
import re

BLOB_VERSION = 1
BLOB_ALG = "AES-256-GCM"
_HEX_DIGITS = set("0123456789abcdef")
_ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")  # адрес EVM в открытом виде


def shape_reason(blob: object) -> str | None:
    """Причина, по которой блоб нельзя класть на Pages. None — публиковать можно."""
    if not isinstance(blob, dict):
        return "блоб не словарь"
    if blob.get("v") != BLOB_VERSION or blob.get("alg") != BLOB_ALG:
        return f"не форма encrypt_wallets: v={blob.get('v')!r} alg={blob.get('alg')!r}"
    nonce, ct = blob.get("nonce"), blob.get("ct")
    if not isinstance(nonce, str) or len(nonce) != 24 or set(nonce) - _HEX_DIGITS:
        return "nonce не 12 байт hex"
    if not isinstance(ct, str) or len(ct) < 32 or len(ct) % 2 or set(ct) - _HEX_DIGITS:
        return "ct не hex-шифротекст"
    open_part = json.dumps({k: v for k, v in blob.items() if k not in ("nonce", "ct")},
                           ensure_ascii=False)
    if _ADDR_RE.search(open_part):
        return "открытый адрес вне шифротекста"
    return None


def file_reason(raw: str) -> str | None:
    """То же для текста файла: сначала JSON, потом форма."""
    try:
        blob = json.loads(raw)
    except ValueError as e:
        return f"не JSON: {e}"
    return shape_reason(blob)
