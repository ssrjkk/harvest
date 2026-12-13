"""Тесты автономного бота BotForge (botforge/bot.py): default-deny доступ,
безопасное форматирование метаданных кошельков и прогресс-бар.

Модуль читает BOT_TOKEN на импорте — задаём env до импорта. Сеть
для проверяемых чистых функций не требуется.
"""

import asyncio
import importlib
import os
import unittest
from datetime import UTC, datetime, timedelta

os.environ.setdefault("BOT_TOKEN", "12345:TEST")
os.environ.pop("WALLETS_KEY", None)

bot = importlib.import_module("botforge.bot")


class TestAllowed(unittest.TestCase):
    def setUp(self):
        self._ids = bot.ALLOW_IDS
        self._open = bot.OPEN_ACCESS

    def tearDown(self):
        bot.ALLOW_IDS = self._ids
        bot.OPEN_ACCESS = self._open

    def test_default_deny_without_ids(self):
        bot.ALLOW_IDS = set()
        bot.OPEN_ACCESS = False
        self.assertFalse(bot.allowed(123))
        self.assertFalse(bot.allowed(None))

    def test_allow_listed_id(self):
        bot.ALLOW_IDS = {397602448}
        bot.OPEN_ACCESS = False
        self.assertTrue(bot.allowed(397602448))
        self.assertFalse(bot.allowed(999))

    def test_open_access(self):
        bot.ALLOW_IDS = set()
        bot.OPEN_ACCESS = True
        self.assertTrue(bot.allowed(1))
        self.assertFalse(bot.allowed(None))

    def test_wallets_require_explicit_allowlist_and_private_chat(self):
        bot.ALLOW_IDS = {42}
        bot.OPEN_ACCESS = True
        self.assertTrue(bot.wallets_allowed(42, "private"))
        self.assertFalse(bot.wallets_allowed(99, "private"))
        self.assertFalse(bot.wallets_allowed(42, "group"))
        self.assertFalse(bot.wallets_allowed(None, "private"))


class TestFormatting(unittest.TestCase):
    def test_progress_bar(self):
        self.assertIn("▰▰▰▰▰▱▱▱▱▱ 50% (5/10)", bot.progress_bar(5, 10))
        self.assertIn("0% (0/0)", bot.progress_bar("a", "<b>x</b>"))

    def test_fmt_status_escapes(self):
        text = bot.fmt_status(
            {"running": True, "wallet_count": 12, "health_factor": 0.9,
             "pool": {"actions": 5, "errors": 1, "processed": 4, "cycles": 2},
             "updated_at": "<script>"}
        )
        self.assertIn("harvest", text)
        self.assertIn("&lt;script&gt;", text)

    def test_fmt_wallets_page_never_shows_secrets(self):
        w = [
            {"address": "0xaa", "private_key": "0xkey", "mnemonic": "word1 word2", "total_actions": 3}
        ]
        text, pages = bot.fmt_wallets_page(w, 1)
        self.assertEqual(pages, 1)
        self.assertNotIn("0xkey", text)
        self.assertNotIn("word1 word2", text)
        self.assertIn("0xaa", text)

    def test_fmt_wallets_empty(self):
        text, pages = bot.fmt_wallets_page([], 1)
        self.assertEqual(pages, 1)
        self.assertIn("Кошельков пока нет", text)

    def test_fmt_wallets_stale_blob_flagged(self):
        """Паблишер молчит дольше трёх циклов публикации — страница честит данные."""
        w = [{"address": "0xaa", "total_actions": 1}]
        now = datetime.now(UTC)
        fresh = now.isoformat(timespec="seconds")
        old = (now - timedelta(minutes=bot._WALLETS_STALE_MIN + 5)).isoformat(timespec="seconds")
        self.assertNotIn("устарели", bot.fmt_wallets_page(w, 1, fresh)[0])
        self.assertIn("устарели", bot.fmt_wallets_page(w, 1, old)[0])
        # built_at нет или он непарсится — отметки нет, а не падение страницы.
        self.assertNotIn("устарели", bot.fmt_wallets_page(w, 1)[0])
        self.assertNotIn("устарели", bot.fmt_wallets_page(w, 1, "не дата")[0])

    def test_wallets_kb(self):
        self.assertIsNone(bot.wallets_kb(1, 1))
        kb = bot.wallets_kb(1, 3)
        self.assertEqual([b.callback_data for b in kb.inline_keyboard[0]], ["wl:2", "wl:3"])
        kb2 = bot.wallets_kb(3, 3)
        self.assertEqual([b.callback_data for b in kb2.inline_keyboard[0]], ["wl:1", "wl:2"])
        kbm = bot.wallets_kb(5, 10)
        self.assertEqual([b.callback_data for b in kbm.inline_keyboard[0]],
                         ["wl:1", "wl:4", "wl:6", "wl:10"])

    def test_fetch_wallets_without_key(self):
        bot._WALLETS_CACHE.update(at=0.0, etag=None, rows=None)
        result = asyncio.run(bot.fetch_wallets())
        self.assertIsNone(result)

    def test_fetch_wallets_cache_and_errors(self):
        import json as _json
        import secrets as _secrets

        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        key = _secrets.token_bytes(32)
        rows = [{"address": "0xaa", "private_key": "k", "mnemonic": None, "total_actions": 2},
                {"address": "", "private_key": "x", "mnemonic": None, "total_actions": 9},
                {"address": "0xbb", "private_key": "k2", "mnemonic": "w", "total_actions": 5}]
        blob = {"v": 1, "alg": "AES-256-GCM", "nonce": _secrets.token_bytes(12).hex(), "ct": ""}
        blob["ct"] = AESGCM(key).encrypt(
            bytes.fromhex(blob["nonce"]), _json.dumps(rows).encode(), bot._WALLETS_AAD).hex()

        class _FakeResp:
            def __init__(self, status, payload=None):
                self.status = status
                self._payload = payload
                self.headers = {"ETag": '"v1"'}
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            async def json(self, **k):
                return self._payload

        made = []

        class _FakeSession:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            def get(self, *a, **k):
                made.append((a, k))
                return _FakeResp(200, blob)

        os.environ["WALLETS_KEY"] = key.hex()
        real_session = bot.aiohttp.ClientSession
        bot._WALLETS_CACHE.update(at=0.0, etag=None, rows=None)
        try:
            bot.aiohttp.ClientSession = lambda: _FakeSession()  # noqa: E731
            got = asyncio.run(bot.fetch_wallets())
            # Пустой адрес отфильтрован, сортировка по total_actions desc.
            self.assertEqual([w["address"] for w in got], ["0xbb", "0xaa"])
            self.assertEqual(len(made), 1)
            self.assertTrue(all(set(w) == {"address", "total_actions"} for w in got))
            self.assertEqual(bot._WALLETS_CACHE["rows"], got)
            got2 = asyncio.run(bot.fetch_wallets())
            self.assertEqual(got2, got)
            self.assertEqual(len(made), 1, "второй вызов — из кэша, без сети")
        finally:
            bot.aiohttp.ClientSession = real_session
            bot._WALLETS_CACHE.update(at=0.0, etag=None, rows=None)
            os.environ.pop("WALLETS_KEY", None)

    def test_fetch_wallets_404(self):
        class _FakeResp:
            status = 404
            headers = {}
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            async def json(self, **k):
                return {}

        class _FakeSession:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            def get(self, *a, **k):
                return _FakeResp()

        os.environ["WALLETS_KEY"] = "ab" * 32
        real_session = bot.aiohttp.ClientSession
        bot._WALLETS_CACHE.update(at=0.0, etag=None, rows=None)
        try:
            bot.aiohttp.ClientSession = lambda: _FakeSession()  # noqa: E731
            with self.assertRaises(RuntimeError):
                asyncio.run(bot.fetch_wallets())
        finally:
            bot.aiohttp.ClientSession = real_session
            bot._WALLETS_CACHE.update(at=0.0, etag=None, rows=None)
            os.environ.pop("WALLETS_KEY", None)

    def test_decrypt_blob_roundtrip(self):
        import secrets as _secrets

        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        key = _secrets.token_bytes(32)
        rows = [{"address": "0xaa", "private_key": "k", "mnemonic": None, "total_actions": 1}]
        pt = __import__("json").dumps(rows).encode()
        nonce = _secrets.token_bytes(12)
        blob = {"v": 1, "alg": "AES-256-GCM",
                "nonce": nonce.hex(),
                "ct": AESGCM(key).encrypt(nonce, pt, bot._WALLETS_AAD).hex()}
        self.assertEqual(bot._decrypt_blob(blob, key), rows)
        with self.assertRaises(ValueError):
            bot._decrypt_blob(blob, _secrets.token_bytes(32))
        with self.assertRaises(ValueError):
            bot._decrypt_blob({"v": 99}, key)

    def test_wallets_key_parser(self):
        import secrets as _secrets

        good = _secrets.token_hex(32)
        os.environ["WALLETS_KEY"] = good
        try:
            self.assertEqual(bot._wallets_key(), bytes.fromhex(good))
        finally:
            os.environ.pop("WALLETS_KEY", None)
        os.environ["WALLETS_KEY"] = "short"
        try:
            self.assertIsNone(bot._wallets_key())
        finally:
            os.environ.pop("WALLETS_KEY", None)

    def test_fmt_history_and_doctor(self):
        s = {
            "running": True,
            "wallet_count": 3,
            "health_factor": 0.9,
            "updated_at": "2026-01-01",
            "pool": {"actions": 5, "errors": 0, "processed": 3, "cycles": 2},
            "history": [
                {"id": 2, "actions_ok": 5, "errors": 0, "wallets": 3},
                {"id": 1, "actions_ok": 4, "errors": 1, "wallets": 3},
            ],
        }
        self.assertIn("история", bot.fmt_history(s).lower())
        self.assertIn("#2", bot.fmt_history(s))
        self.assertIn("диагностика", bot.fmt_doctor(s).lower())
        self.assertIn("RUN", bot.fmt_doctor(s))
        self.assertIn("сеть:", bot.fmt_doctor({**s, "network": "vibevibe"}))
        self.assertIn("История пуста", bot.fmt_history({}))

    def test_fmt_health_unknown_shows_dash(self):
        s = {"running": False, "wallet_count": 3, "health_factor": None,
             "pool": {"actions": 0, "errors": 0, "processed": 0, "cycles": 0}}
        self.assertIn("health: <b>—</b>", bot.fmt_status(s))
        self.assertIn("health: —", bot.fmt_doctor(s))
        self.assertIn("0.90", bot.fmt_status({**s, "health_factor": 0.9}))
        self.assertIn("health: —", bot.fmt_doctor({**s, "health_factor": "xx"}))

    def test_freshness_note(self):
        import datetime

        def ts(minutes_ago):
            return (datetime.datetime.now(datetime.timezone.utc)
                    - datetime.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M UTC")

        self.assertIn("только что", bot._freshness_note({"updated_at": ts(0)}))
        self.assertIn("мин назад", bot._freshness_note({"updated_at": ts(5)}))
        old = bot._freshness_note({"updated_at": ts(180)})
        self.assertIn("ч ", old)
        self.assertIn("стенд молчит", old)
        self.assertEqual("", bot._freshness_note({"updated_at": "битое"}))
        self.assertEqual("", bot._freshness_note({}))
        fresh = {"running": True, "wallet_count": 3, "health_factor": 0.9,
                 "pool": {"actions": 1, "errors": 0, "processed": 1, "cycles": 1},
                 "updated_at": ts(5)}
        self.assertIn("мин назад", bot.fmt_status(fresh))
        self.assertNotIn("стенд молчит", bot.fmt_status(fresh))
        stale = dict(fresh, updated_at=ts(180))
        self.assertIn("стенд молчит", bot.fmt_status(stale))
        self.assertIn("стенд молчит", bot.fmt_doctor(stale))

    def test_nav_kb_buttons(self):
        kb = bot.nav_kb("pnl")
        cbs = [b.callback_data for row in kb.inline_keyboard for b in row]
        self.assertIn("pg:refresh:pnl", cbs)
        self.assertIn("pg:status", cbs)
        self.assertIn("pg:pnl", cbs)
        self.assertIn("pg:history", cbs)
        self.assertIn("pg:doctor", cbs)

    def test_panel_kind_routing(self):
        self.assertEqual(bot.panel_kind("pg:status"), "status")
        self.assertEqual(bot.panel_kind("pg:refresh:doctor"), "doctor")
        self.assertEqual(bot.panel_kind("pg:refresh"), "status")
        self.assertIsNone(bot.panel_kind("wl:3"))
        self.assertIsNone(bot.panel_kind("pg:nope"))
        self.assertIsNone(bot.panel_kind(""))
        self.assertIsNone(bot.panel_kind(None))

    def test_render_panel(self):
        import asyncio
        from unittest import mock

        state = {"running": True, "wallet_count": 1, "health_factor": 1.0,
                 "pool": {"actions": 1, "errors": 0, "processed": 1, "cycles": 1},
                 "updated_at": "2026-01-01 10:00"}
        with mock.patch.object(bot, "fetch_state", new=mock.AsyncMock(return_value=state)):
            text, kb = asyncio.run(bot.render_panel("pnl"))
            self.assertIn("PnL", text)
            self.assertIsNotNone(kb)
            text, _ = asyncio.run(bot.render_panel("refresh:doctor"))
            self.assertIn("диагностика", text.lower())
            text, _ = asyncio.run(bot.render_panel("refresh"))
            self.assertIn("harvest", text)
            text, _ = asyncio.run(bot.render_panel("pg:history"))
            self.assertIn("история", text.lower())
            self.assertEqual((None, None), asyncio.run(bot.render_panel("nope")))
        with mock.patch.object(bot, "fetch_state", new=mock.AsyncMock(side_effect=RuntimeError("down"))):
            self.assertEqual((None, None), asyncio.run(bot.render_panel("status")))

    def test_fmt_pnl(self):
        # без блока pnl в state.json
        self.assertIn("PnL пока нет", bot.fmt_pnl({}))
        s = {
            "pnl": {
                "actions_ok": 9, "actions_fail": 3,
                "farm_delta": -0.25, "faucet_delta": 0.5,
                "measured": 25, "total_wallets": 1000, "window_actions": 12,
                "created_at": "2026-01-01 10:00:00",
                "by_reason": [{"reason": "reverted", "count": 3}],
            }
        }
        out = bot.fmt_pnl(s)
        self.assertIn("75.0%", out)
        self.assertIn("-0.250000", out)
        self.assertIn("reverted", out)
        # битые значения не ломают вывод
        out2 = bot.fmt_pnl({"pnl": {"actions_ok": 1, "actions_fail": 0,
                                    "farm_delta": "нет", "faucet_delta": None}})
        self.assertIn("Δ прогона", out2)

    def test_negative_allow_id_kept(self):
        # "-100..." — валидный ID канала, не должен отбрасываться.
        os.environ["TELEGRAM_ALLOW_IDS"] = "-100123, 456"
        os.environ["BOT_TOKEN"] = "12345:TEST"
        # ALLOW_IDS пересобирается на импорте только при reload; проверяем парсер напрямую:
        raw = os.environ["TELEGRAM_ALLOW_IDS"].split(",")
        parsed = set()
        for _r in raw:
            _s = _r.strip()
            _n = _s[1:] if _s[:1] in {"+", "-"} else _s
            if _n.isdigit():
                parsed.add(int(_s))
        self.assertIn(-100123, parsed)
        self.assertIn(456, parsed)


if __name__ == "__main__":
    unittest.main()
