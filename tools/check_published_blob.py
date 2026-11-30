"""Скан опубликованной витрины: python tools/check_published_blob.py <каталог gh-pages>.

Смотрит на то, что реально лежит в ветке gh-pages, а не на исходники main:
витрину правят и паблишером, и прямо руками (так уже случилось с head-тегами),
и именно там живут state.json и wallets.enc.json. В CI ветка предварительно
чекаутится в подкаталог, сети и зависимостей проекта тут нет — только stdlib.

- wallets.enc.json, если он есть, — строго форма encrypt_wallets (тот же
  tools/wallets_blob_shape.py, что и у publish_dash.py) и ни одного адреса
  EVM вне шифротекста;
- state.json — метрики, адреса в нём не появляются никогда;
- других .json в корне нет: канал доставки один, и плоский дамп вроде
  wallets.json или wallets_export.json не должен оказаться рядом с шифротекстом.

exit 0 — чисто, 1 — есть хотя бы один FAIL.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.wallets_blob_shape import file_reason  # noqa: E402

_ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")
ALLOWED_JSON = {"state.json", "wallets.enc.json"}
fails: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'} {name} {detail}")
    if not cond:
        fails.append(name)


def main(root: str) -> int:
    fails.clear()  # модуль вызывают несколько раз подряд (тесты, CI-обёртки)
    if not os.path.isdir(root):
        print(f"FAIL каталог витрины не найден: {root}")
        return 1

    entries = sorted(os.listdir(root))
    extra_json = [n for n in entries if n.endswith(".json") and n not in ALLOWED_JSON]
    check("root: только разрешённые .json", not extra_json, f"лишние={extra_json}")

    wallets = os.path.join(root, "wallets.enc.json")
    if os.path.exists(wallets):
        raw = open(wallets, encoding="utf-8", errors="replace").read()
        reason = file_reason(raw)
        check("wallets.enc.json: форма шифротекста", reason is None, f"reason={reason}")
        try:
            blob = json.loads(raw)
        except ValueError:
            blob = {}
        ct = blob.get("ct") if isinstance(blob, dict) else None
        # Открытый адрес мог остаться только вне ct: ct сам по себе hex и
        # совпасть с шаблоном адреса не может.
        leak = _ADDR_RE.findall(raw.replace(ct, "", 1) if isinstance(ct, str) else raw)
        check("wallets.enc.json: адресов вне ct нет", not leak, f"найдено={len(leak)}")
    else:
        print("PASS wallets.enc.json: на витрине его нет (бот работает без кошельков)")

    state = os.path.join(root, "state.json")
    if os.path.exists(state):
        raw = open(state, encoding="utf-8", errors="replace").read()
        check("state.json: адресов нет", not _ADDR_RE.search(raw),
              f"найдено={len(_ADDR_RE.findall(raw))}")
        try:
            json.loads(raw)
            check("state.json: читается как JSON", True)
        except ValueError as e:
            check("state.json: читается как JSON", False, str(e))
    else:
        check("state.json: есть на витрине", False, "страница «Поле» читает его вживую")

    return 1 if fails else 0


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "."
    raise SystemExit(main(arg))
