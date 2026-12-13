"""Тесты экспорта кошельков портала: FarmDaemon.export_wallets, /api/wallets/export, бот.

Покрывают:
  * FarmDaemon.export_wallets — CSV (utf-8-sig, формульные инъекции) и JSON;
  * wallet_count() в statistics() и напрямую;
  * /api/wallets/export — auth, HTTPS-гейт, format, 503 без БД;
  * send_wallets_file / _fmt_stats — кошельки в боте.
"""

import asyncio
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from yarl import URL

from portal import api, auth
from portal.api import create_app
from portal.config import PortalConfig
from portal.farm import FarmDaemon, _csv_safe


def _authed(client: TestClient, app: web.Application) -> None:
    cfg = app[api.KEY_CFG]
    token = auth.sign_token(cfg.secret, "master", "master")
    client.session.cookie_jar.update_cookies({api.COOKIE_NAME: token}, URL("http://127.0.0.1"))


def _make_cfg(
    public_base_url: str = "",
    *,
    allow_insecure: bool = True,
    allow_secret_export: bool = True,
    cookie_secure: bool = False,
) -> PortalConfig:
    prev = {
        k: os.environ.get(k)
        for k in ("PORTAL_SECRET", "FARMER_MASTER_KEY", "TELEGRAM_BOT_TOKEN", "GOOGLE_CLIENT_ID",
                  "GOOGLE_CLIENT_SECRET")
    }
    os.environ["PORTAL_SECRET"] = "s" * 32
    os.environ["FARMER_MASTER_KEY"] = "k" * 64
    for _k in ("TELEGRAM_BOT_TOKEN", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
        os.environ.pop(_k, None)
    try:
        cfg = PortalConfig()
        cfg.public_base_url = public_base_url
        cfg.allow_insecure_password = allow_insecure
        cfg.allow_secret_export = allow_secret_export
        cfg.password_hash = auth.make_password_hash("test-export-passphrase")
        cfg.cookie_secure = cookie_secure
        cfg.password_login = True
        return cfg
    finally:
        for k, v in prev.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class _ExportDaemon:
    running = False

    def run_state(self) -> dict:
        return {"running": False, "paused": False}

    async def export_wallets(self, fmt: str = "csv") -> tuple[str, str]:
        if fmt == "json":
            return json.dumps([{"address": "0x1", "private_key": "abc"}]), "wallets.json"
        return "address,private_key\n0x1,abc\n", "wallets.csv"

    async def statistics(self) -> dict:
        return {"running": False, "pool": {}, "health_factor": 1.0, "db": {}, "wallet_count": 1}

    async def top_wallets(self, limit=8) -> list:
        return [{"address": "0x1", "actions": 1}]

    async def cycle_history(self, limit=12) -> list:
        return []


class _RaiseDaemon(_ExportDaemon):
    async def export_wallets(self, fmt: str = "csv") -> tuple[str, str]:
        raise RuntimeError("БД фермы не подключена")


class PortalExportTestBase(unittest.TestCase):
    def setUp(self) -> None:
        api._login_fails.clear()
        api._global_login_fails.clear()
        api._choke_buckets.clear()
        api._global_choke.clear()
        self._td = tempfile.TemporaryDirectory()
        api.REVOKED_FILE = str(Path(self._td.name) / "revoked.json")
        api._revoked = None

    def tearDown(self) -> None:
        api._login_fails.clear()
        api._global_login_fails.clear()
        api._choke_buckets.clear()
        api._global_choke.clear()
        self._td.cleanup()
        api._revoked = None

    async def _client(self, daemon=None, base: str = "", **kwargs) -> tuple[TestClient, web.Application]:
        cfg = _make_cfg(base, **kwargs)
        app = create_app(cfg, cast(FarmDaemon, daemon or _ExportDaemon()))
        client = TestClient(TestServer(app))
        await client.start_server()
        return client, app


class TestFarmDaemonExport(unittest.TestCase):
    def test_export_wallets_csv(self):
        class _Db:
            async def get_all_wallets(self):
                return [
                    {"address": "0x1", "private_key": "aa", "mnemonic": "word", "total_actions": 3},
                    {"address": "0x2", "private_key": "=cmd", "mnemonic": "", "total_actions": 0},
                ]

        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        daemon.db = _Db()
        content, name = asyncio.run(daemon.export_wallets("csv"))
        self.assertEqual(name, "wallets.csv")
        rows = list(csv.reader(io.StringIO(content)))
        self.assertEqual(rows[0], ["address", "private_key", "mnemonic", "actions"])
        self.assertEqual(rows[1], ["0x1", "aa", "word", "3"])
        # формульная инъекция нейтрализована апострофом
        self.assertEqual(rows[2][1], "'=cmd")

    def test_export_wallets_json(self):
        class _Db:
            async def get_all_wallets(self):
                return [{"address": "0x1", "private_key": "aa"}]

        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        daemon.db = _Db()
        content, name = asyncio.run(daemon.export_wallets("json"))
        self.assertEqual(name, "wallets.json")
        data = json.loads(content)
        self.assertEqual(data[0]["private_key"], "aa")

    def test_export_wallets_without_db_raises(self):
        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        with self.assertRaises(RuntimeError):
            asyncio.run(daemon.export_wallets())

    def test_wallet_count(self):
        class _Db:
            async def count_wallets(self):
                return 42

        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        daemon.db = _Db()
        self.assertEqual(asyncio.run(daemon.wallet_count()), 42)

    def test_wallet_count_without_db(self):
        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        self.assertEqual(asyncio.run(daemon.wallet_count()), 0)

    def test_all_wallets(self):
        class _Db:
            async def get_wallet_summaries(self):
                return [{"address": "0x1", "total_actions": 3}]

            async def get_all_wallets(self):
                raise AssertionError("Metadata reads must not decrypt")

        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        daemon.db = _Db()
        got = asyncio.run(daemon.all_wallets())
        self.assertEqual(got, [{"address": "0x1", "total_actions": 3}])

    def test_all_wallets_without_db(self):
        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        self.assertEqual(asyncio.run(daemon.all_wallets()), [])

    def test_statistics_includes_wallet_count(self):
        class _Db:
            async def get_cycle_stats(self):
                return {"cycles": 1}

            async def count_wallets(self):
                return 7

            async def get_last_pnl_snapshot(self):
                return {"actions_ok": 4, "actions_fail": 1}

        class _Pool:
            network = mock.Mock()
            network.concurrency_factor.return_value = 0.9

            def live_stats(self):
                return {"actions": 1}

        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        daemon.pool = _Pool()
        daemon.db = _Db()
        stats = asyncio.run(daemon.statistics())
        self.assertEqual(stats["wallet_count"], 7)
        # PnL едет в статистику — веб-дашборд рисует блок по нему
        self.assertEqual(stats["pnl"], {"actions_ok": 4, "actions_fail": 1})

    def test_statistics_without_pnl_support(self):
        """Старый/заглушечный БД без метода — /api/stats не должен падать."""

        class _Db:
            async def get_cycle_stats(self):
                return {"cycles": 1}

            async def count_wallets(self):
                return 3

        class _Pool:
            network = mock.Mock()
            network.concurrency_factor.return_value = 1.0

            def live_stats(self):
                return {"actions": 1}

        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        daemon.pool = _Pool()
        daemon.db = _Db()
        stats = asyncio.run(daemon.statistics())
        self.assertIsNone(stats["pnl"])

    def test_pnl_snapshot_error_tolerated(self):
        """БД падает при чтении снапшота — PnL просто отсутствует."""

        class _Db:
            async def get_cycle_stats(self):
                return {"cycles": 1}

            async def count_wallets(self):
                return 2

            async def get_last_pnl_snapshot(self):
                raise RuntimeError("db boom")

        daemon = FarmDaemon("cfg.yaml", "db.sqlite")
        daemon.db = _Db()
        self.assertIsNone(asyncio.run(daemon.pnl_snapshot()))

    def test_csv_safe(self):
        self.assertEqual(_csv_safe("=SUM(1)"), "'=SUM(1)")
        self.assertEqual(_csv_safe("-x"), "'-x")
        self.assertEqual(_csv_safe("0x123"), "0x123")


class TestWalletsExportApi(PortalExportTestBase, unittest.IsolatedAsyncioTestCase):
    async def test_export_capability_matches_authorization_and_transport(self):
        client, app = await self._client(allow_insecure=False)
        async with client:
            anon = await (await client.get("/api/me")).json()
            self.assertFalse(anon["secret_export"])
            _authed(client, app)
            insecure = await (await client.get("/api/me")).json()
            self.assertFalse(insecure["secret_export"])
            cfg = app[api.KEY_CFG]
            cfg.trust_proxy = True
            headers = {"X-Forwarded-Proto": "https"}
            secure = await (await client.get("/api/me", headers=headers)).json()
            self.assertTrue(secure["secret_export"])
            cfg.allow_secret_export = False
            disabled = await (await client.get("/api/me", headers=headers)).json()
            self.assertFalse(disabled["secret_export"])

    async def test_export_requires_auth(self):
        client, _app = await self._client()
        async with client:
            self.assertEqual((await client.post("/api/wallets/export")).status, 401)
            # GET-метод удалён: только POST (защита от drive-by download).
            self.assertEqual((await client.get("/api/wallets/export")).status, 405)

    async def test_export_disabled_even_for_authenticated_session(self):
        client, app = await self._client(allow_secret_export=False)
        async with client:
            _authed(client, app)
            resp = await client.post("/api/wallets/export?format=json", json={"password": "test-export-passphrase"})
            self.assertEqual(resp.status, 403)
            self.assertNotIn("private_key", await resp.text())

    async def test_export_disabled_in_open_access(self):
        client, app = await self._client(allow_secret_export=True)
        async with client:
            _authed(client, app)
            app[api.KEY_CFG].open_access = True
            resp = await client.post("/api/wallets/export?format=json", json={"password": "test-export-passphrase"})
            self.assertEqual(resp.status, 403)

    async def test_export_csv_over_http_blocked_by_default(self):
        client, _app = await self._client(allow_insecure=False)
        async with client:
            _authed(client, _app)
            resp = await client.post("/api/wallets/export?format=csv", json={"password": "test-export-passphrase"})
            self.assertEqual(resp.status, 403)

    async def test_export_csv_over_https_allowed(self):
        client, _app = await self._client(allow_insecure=False)
        async with client:
            _authed(client, _app)
            cfg = _app[api.KEY_CFG]
            cfg.trust_proxy = True
            resp = await client.post("/api/wallets/export?format=csv", headers={"X-Forwarded-Proto": "https"},
                                     json={"password": "test-export-passphrase"})
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers["Content-Type"], "text/csv; charset=utf-8")
            self.assertIn("attachment", resp.headers["Content-Disposition"])
            self.assertEqual(resp.headers["Cache-Control"], "no-store, no-cache, must-revalidate")
            body = await resp.text()
            self.assertIn("0x1", body)

    async def test_export_json(self):
        client, _app = await self._client()
        async with client:
            _authed(client, _app)
            resp = await client.post("/api/wallets/export?format=json", json={"password": "test-export-passphrase"})
            self.assertEqual(resp.status, 200)
            self.assertTrue(resp.headers["Content-Type"].startswith("application/json"))
            data = await resp.json()
            self.assertEqual(data[0]["private_key"], "abc")

    async def test_export_bad_format(self):
        client, _app = await self._client()
        async with client:
            _authed(client, _app)
            resp = await client.post("/api/wallets/export?format=xml", json={"password": "test-export-passphrase"})
            self.assertEqual(resp.status, 400)

    async def test_export_requires_separate_verifier(self):
        client, app = await self._client()
        async with client:
            _authed(client, app)
            app[api.KEY_CFG].password_hash = ""
            self.assertFalse((await (await client.get("/api/me")).json())["secret_export"])
            response = await client.post("/api/wallets/export", json={"password": "k" * 64})
            self.assertEqual(response.status, 403)

    async def test_step_up_denies_missing_wrong_and_rate_limited_passwords(self):
        daemon = _ExportDaemon()
        daemon.export_wallets = mock.AsyncMock()
        client, app = await self._client(daemon=daemon)
        async with client:
            _authed(client, app)
            for payload in ({}, {"password": 1}, {"password": "x" * 513}):
                r = await client.post("/api/wallets/export", json=payload)
                self.assertEqual(r.status, 403)
            for _ in range(5):
                r = await client.post("/api/wallets/export", json={"password": "wrong"})
                self.assertEqual(r.status, 403)
                self.assertEqual((await r.json())["code"], "reauth_failed")
            r = await client.post("/api/wallets/export", json={"password": "test-export-passphrase"})
            self.assertEqual(r.status, 429)
            daemon.export_wallets.assert_not_awaited()

    async def test_malformed_json_and_surrogate_password(self):
        client, app = await self._client()
        async with client:
            _authed(client, app)
            r = await client.post("/api/wallets/export", data="invalid", headers={"Content-Type": "application/json"})
            self.assertEqual(r.status, 400)
            self.assertEqual((await client.post("/api/wallets/export", json=[])).status, 400)
            # JSON decodes this escape into an unpaired surrogate, not six literal characters.
            response = await client.post("/api/wallets/export", json={"password": chr(0xD800)})
            self.assertEqual(response.status, 403)
            self.assertEqual((await response.json())["code"], "reauth_failed")

    async def test_verifier_failure_denies_export(self):
        daemon = _ExportDaemon()
        daemon.export_wallets = mock.AsyncMock()
        client, app = await self._client(daemon=daemon)
        async with client:
            _authed(client, app)
            with mock.patch.object(auth, "verify_password_hash", side_effect=ValueError("fixture")):
                response = await client.post("/api/wallets/export", json={"password": "test-export-passphrase"})
            self.assertEqual(response.status, 403)
            self.assertEqual((await response.json())["code"], "reauth_failed")
            daemon.export_wallets.assert_not_awaited()

    async def test_revocation_during_reauthentication_denies_export(self):
        daemon = _ExportDaemon()
        daemon.export_wallets = mock.AsyncMock()
        client, app = await self._client(daemon=daemon)
        async with client:
            cfg = app[api.KEY_CFG]
            token = auth.sign_token(cfg.secret, "master", "master")
            user = auth.read_token(cfg.secret, token)
            client.session.cookie_jar.update_cookies({api.COOKIE_NAME: token}, URL("http://127.0.0.1"))

            async def revoke_while_verifying(*args):
                api._revoke(user["jti"], user["exp"])
                return True

            with mock.patch.object(api.asyncio, "to_thread", side_effect=revoke_while_verifying):
                r = await client.post("/api/wallets/export", json={"password": "test-export-passphrase"})
            self.assertEqual(r.status, 401)
            daemon.export_wallets.assert_not_awaited()

    async def test_export_without_db_returns_503(self):
        client, _app = await self._client(daemon=_RaiseDaemon())
        async with client:
            _authed(client, _app)
            resp = await client.post("/api/wallets/export?format=csv", json={"password": "test-export-passphrase"})
            self.assertEqual(resp.status, 503)


class TestBotExport(unittest.TestCase):
    def test_fmt_stats_shows_wallet_count(self):
        try:
            from portal.bot_telegram import _fmt_stats
        except Exception:  # noqa: BLE001
            self.skipTest("aiogram не установлен")
        s = _fmt_stats(
            {"running": True, "wallet_count": 55, "pool": {"dyn_workers": 4, "health": 1.0}, "db": {"cycles": 1}}
        )
        self.assertIn("55", s)

    def test_fmt_stats_escapes_wallet_count(self):
        try:
            from portal.bot_telegram import _fmt_stats
        except Exception:  # noqa: BLE001
            self.skipTest("aiogram не установлен")
        s = _fmt_stats(
            {"running": True, "wallet_count": "<b>x</b>", "pool": {}, "db": {}}
        )
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", s)

    def test_send_wallets_file(self):
        try:
            import portal.bot_telegram as bt
            from portal.bot_telegram import send_wallets_file
        except Exception:  # noqa: BLE001
            self.skipTest("aiogram не установлен")

        class _Bot:
            def __init__(self):
                self.sent = []
                self.deleted = []
                self.delete_message = mock.AsyncMock(
                    side_effect=self._del
                )

            async def _del(self, chat_id, message_id):
                self.deleted.append((chat_id, message_id))

            async def send_document(self, chat_id, document, caption, **kwargs):
                self.sent.append((chat_id, document.filename, caption, kwargs))
                return mock.Mock(message_id=777)

        class _Daemon:
            async def export_wallets(self, fmt):
                return "address,private_key\n0x1,aa\n", f"wallets.{fmt}"

        async def scenario():
            bot = _Bot()
            daemon = _Daemon()
            old, bt._EXPORT_AUTODELETE_S = bt._EXPORT_AUTODELETE_S, 0
            try:
                await send_wallets_file(bot, 123, daemon, "csv")
                await asyncio.sleep(0.05)
            finally:
                bt._EXPORT_AUTODELETE_S = old
            return bot

        bot = asyncio.run(scenario())
        self.assertEqual(bot.sent[0][0], 123)
        self.assertEqual(bot.sent[0][1], "wallets.csv")
        # protect_content запрещает пересылку ключей, файл best-effort удаляется.
        self.assertTrue(bot.sent[0][3].get("protect_content"))
        self.assertEqual(bot.deleted, [(123, 777)])


class TestBotDispatchExport(unittest.IsolatedAsyncioTestCase):
    """Прямые ветки dispatcher'а: /export команда и export:* callback."""

    def setUp(self):
        import portal.bot_telegram as bt

        bt._flood_last.clear()

    def _cfg(self):
        prev = {
            k: os.environ.get(k)
            for k in ("PORTAL_SECRET", "FARMER_MASTER_KEY", "TELEGRAM_BOT_TOKEN", "GOOGLE_CLIENT_ID",
                      "GOOGLE_CLIENT_SECRET")
        }
        os.environ["PORTAL_SECRET"] = "s" * 32
        os.environ["FARMER_MASTER_KEY"] = "k" * 64
        for _k in ("TELEGRAM_BOT_TOKEN", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
            os.environ.pop(_k, None)
        try:
            cfg = PortalConfig()
            cfg.telegram_allow_ids = [123]
            cfg.telegram_owner_id = 123
            cfg.allow_telegram_secret_export = True
            return cfg
        finally:
            for k, v in prev.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def _dispatch(self):
        try:
            from portal.bot_telegram import build_dispatcher
        except Exception:  # noqa: BLE001
            self.skipTest("aiogram не установлен")
        cfg = self._cfg()
        daemon = mock.Mock()
        daemon.export_wallets = mock.AsyncMock(return_value=("a,b\n1,2\n", "wallets.csv"))
        return build_dispatcher(cfg, daemon), daemon

    async def test_secret_export_disabled_by_default_and_open_access(self):
        cfg = self._cfg()
        cfg.allow_telegram_secret_export = False
        self.assertFalse(cfg.telegram_secret_export_allowed(123))
        cfg.allow_telegram_secret_export = True
        self.assertTrue(cfg.telegram_secret_export_allowed(123))
        self.assertFalse(cfg.telegram_secret_export_allowed(124))
        cfg.open_access = True
        self.assertFalse(cfg.telegram_secret_export_allowed(123))

    async def test_export_command_sends_file(self):
        dp, daemon = self._dispatch()
        msg = mock.Mock()
        msg.from_user.id = 123
        msg.text = "/export"
        msg.document = None
        msg.bot = mock.Mock()
        msg.answer = mock.AsyncMock()
        with mock.patch("portal.bot_telegram.send_wallets_file", new=mock.AsyncMock()) as swf:
            await dp.message.handlers[1].callback(msg)
        swf.assert_awaited_once()
        self.assertEqual(swf.await_args.args[3], "csv")

    async def test_export_command_json_format(self):
        dp, daemon = self._dispatch()
        msg = mock.Mock()
        msg.from_user.id = 123
        msg.text = "/export json"
        msg.document = None
        msg.bot = mock.Mock()
        msg.answer = mock.AsyncMock()
        with mock.patch("portal.bot_telegram.send_wallets_file", new=mock.AsyncMock()) as swf:
            await dp.message.handlers[1].callback(msg)
        self.assertEqual(swf.await_args.args[3], "json")

    async def test_export_command_failure_answered(self):
        dp, daemon = self._dispatch()
        msg = mock.Mock()
        msg.from_user.id = 123
        msg.text = "/export"
        msg.document = None
        msg.bot = mock.Mock()
        msg.answer = mock.AsyncMock()
        with mock.patch(
            "portal.bot_telegram.send_wallets_file", new=mock.AsyncMock(side_effect=RuntimeError("boom"))
        ):
            await dp.message.handlers[1].callback(msg)
        msg.answer.assert_awaited_once()
        self.assertIn("Не удалось", msg.answer.await_args.args[0])

    async def test_export_callback_csv(self):
        """Новый флоу: export:csv/json — только подтверждение, файл шлёт export:yes:*."""
        dp, daemon = self._dispatch()
        call = mock.Mock()
        call.from_user.id = 123
        call.data = "export:csv"
        call.message.bot = mock.Mock()
        call.message.answer = mock.AsyncMock()
        call.message.edit_text = mock.AsyncMock()
        call.answer = mock.AsyncMock()
        with mock.patch("portal.bot_telegram.send_wallets_file", new=mock.AsyncMock()) as swf:
            await dp.callback_query.handlers[0].callback(call)
        swf.assert_not_awaited()
        call.message.edit_text.assert_awaited_once()
        text = call.message.edit_text.await_args.args[0]
        self.assertIn("подтверждение", text)
        kb = call.message.edit_text.await_args.kwargs["reply_markup"]
        payloads = [b.callback_data for row in kb.inline_keyboard for b in row]
        self.assertIn("export:yes:csv", payloads)
        self.assertIn("menu:home", payloads)

    async def test_export_callback_json_confirm(self):
        dp, daemon = self._dispatch()
        call = mock.Mock()
        call.from_user.id = 123
        call.data = "export:json"
        call.message.bot = mock.Mock()
        call.message.answer = mock.AsyncMock()
        call.message.edit_text = mock.AsyncMock()
        call.answer = mock.AsyncMock()
        with mock.patch("portal.bot_telegram.send_wallets_file", new=mock.AsyncMock()) as swf:
            await dp.callback_query.handlers[0].callback(call)
        swf.assert_not_awaited()
        text = call.message.edit_text.await_args.args[0]
        self.assertIn("JSON", text)

    async def test_export_yes_sends_file(self):
        dp, daemon = self._dispatch()
        call = mock.Mock()
        call.from_user.id = 123
        call.data = "export:yes:csv"
        call.message.bot = mock.Mock()
        call.message.answer = mock.AsyncMock()
        call.message.edit_text = mock.AsyncMock()
        call.answer = mock.AsyncMock()
        with mock.patch("portal.bot_telegram.send_wallets_file", new=mock.AsyncMock()) as swf:
            await dp.callback_query.handlers[0].callback(call)
        swf.assert_awaited_once()
        self.assertEqual(swf.await_args.args[3], "csv")

    async def test_export_callback_failure(self):
        dp, daemon = self._dispatch()
        call = mock.Mock()
        call.from_user.id = 123
        call.data = "export:yes:json"
        call.message.bot = mock.Mock()
        call.message.answer = mock.AsyncMock()
        call.message.edit_text = mock.AsyncMock()
        call.answer = mock.AsyncMock()
        with mock.patch(
            "portal.bot_telegram.send_wallets_file", new=mock.AsyncMock(side_effect=RuntimeError("boom"))
        ):
            await dp.callback_query.handlers[0].callback(call)
        call.message.answer.assert_awaited()


if __name__ == "__main__":
    unittest.main()
