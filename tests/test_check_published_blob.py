"""Тесты скана опубликованной витрины (tools/check_published_blob.py).

Гейт проверяется мутациями, а не зелёным прогоном: на корректном снимке Pages
он молчит, а открытый адрес внутри «шифротекста», плоский дамп рядом и битый
state.json краснеют.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import check_published_blob as scan  # noqa: E402

GOOD = {"v": 1, "alg": "AES-256-GCM", "nonce": "ab" * 12, "ct": "cd" * 64}
ADDR = "0x1234567890abcdef1234567890abcdef12345678"


def _site(root: str, wallets=None, state=None, extra=None) -> None:
    """Кладёт в каталог то, что обычно лежит в корне gh-pages."""
    if wallets is not None:
        Path(root, "wallets.enc.json").write_text(json.dumps(wallets), encoding="utf-8")
    if state is not None:
        Path(root, "state.json").write_text(json.dumps(state), encoding="utf-8")
    for name, text in (extra or {}).items():
        Path(root, name).write_text(text, encoding="utf-8")


def _rc(**kwargs) -> int:
    with tempfile.TemporaryDirectory() as root:
        _site(root, **kwargs)
        with contextlib.redirect_stdout(io.StringIO()):
            return scan.main(root)


class TestCheckPublishedBlob(unittest.TestCase):
    def test_clean_site_passes(self):
        self.assertEqual(_rc(wallets=GOOD, state={"wallet_count": 1000, "pnl": {}}), 0)

    def test_no_wallets_blob_passes(self):
        """Без WALLETS_KEY блоба на витрине нет — это штатное состояние."""
        self.assertEqual(_rc(state={"wallet_count": 0}), 0)

    def test_plaintext_address_inside_blob_fails(self):
        self.assertEqual(_rc(wallets=dict(GOOD, top=[ADDR]), state={}), 1)

    def test_not_ciphertext_shape_fails(self):
        for bad in ({"wallets": [ADDR]}, dict(GOOD, alg="AES-256-CBC"), dict(GOOD, nonce="ab" * 11)):
            self.assertEqual(_rc(wallets=bad, state={}), 1, str(bad))

    def test_unexpected_json_next_to_blob_fails(self):
        """Плоский дамп в корне витрины — это уже не канал доставки."""
        self.assertEqual(_rc(wallets=GOOD, state={}, extra={"wallets_export.json": json.dumps([ADDR])}), 1)

    def test_address_in_state_fails(self):
        self.assertEqual(_rc(wallets=GOOD, state={"top": [ADDR]}), 1)

    def test_state_missing_fails(self):
        """Страница «Поле» читает state.json вживую: без него витрина пуста."""
        with tempfile.TemporaryDirectory() as root:
            _site(root, wallets=GOOD)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(scan.main(root), 1)

    def test_broken_json_fails(self):
        with tempfile.TemporaryDirectory() as root:
            _site(root, wallets=GOOD)
            Path(root, "state.json").write_text("{не json", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(scan.main(root), 1)

    def test_missing_directory_fails(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scan.main(os.path.join(tempfile.gettempdir(), "нет-такого-каталога")), 1)


if __name__ == "__main__":
    unittest.main()
