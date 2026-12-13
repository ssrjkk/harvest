"""Тесты БД: инициализация, сохранение/чтение кошельков (шифрование), счётчики, бэкапы."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from eth_account import Account

    HAS_ETH = True
except ImportError:
    HAS_ETH = False

from core.crypto import MasterKeyError
from core.database import Database, _redact_rpc_url


def make_keyfile(td: Path) -> bytes:
    key = bytes(range(32))
    (td / "master.key").write_bytes(key)
    return key


class TestDatabase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.key = make_keyfile(self.dir)
        self.db = Database(str(self.dir / "state.db"), master_key=self.key)

    async def asyncTearDown(self):
        await self.db.close()

    def tearDown(self):
        self.td.cleanup()

    async def test_init_and_stats(self):
        await self.db.init()
        st = await self.db.get_stats()
        self.assertEqual(st["total_wallets"], 0)
        await self.db.close()

    async def test_wallet_roundtrip(self):
        if not HAS_ETH:
            self.skipTest("eth_account не установлена")
        await self.db.init()
        acc = Account.create()
        await self.db.save_wallets_batch(
            [
                (
                    acc.address,
                    acc.key.hex(),
                    "seed one two three",
                )
            ]
        )
        wallets = await self.db.get_all_wallets()
        self.assertEqual(len(wallets), 1)
        self.assertEqual(wallets[0]["address"], acc.address)
        self.assertEqual(wallets[0]["private_key"], acc.key.hex())
        self.assertEqual(wallets[0]["mnemonic"], "seed one two three")
        await self.db.close()

    async def test_wallet_summaries_do_not_decrypt_and_are_ordered(self):
        await self.db.init()
        await self.db.save_wallets_batch([("z", "fixture-z", "seed-z"), ("a", "fixture-a", "seed-a")])
        await self.db.update_wallet_health_batch({"a": (3, 2)})
        with mock.patch.object(self.db, "_decrypt", side_effect=AssertionError("no decryption")) as decrypt:
            summaries = await self.db.get_wallet_summaries()
            decrypt.assert_not_called()
        self.assertEqual(summaries, [
            {"address": "a", "total_actions": 2}, {"address": "z", "total_actions": 0},
        ])

    async def test_health_update_and_stats(self):
        if not HAS_ETH:
            self.skipTest("eth_account не установлена")
        await self.db.init()
        acc = Account.create()
        await self.db.save_wallets_batch(
            [
                (
                    acc.address,
                    acc.key.hex(),
                    "",
                )
            ]
        )
        await self.db.update_wallet_health_batch({acc.address: (3, 2)})
        st = await self.db.get_stats()
        # health-счётчик увеличивает total_actions (успеш = 2 из 3 попыток)
        self.assertEqual(st["total_actions"], 2)
        await self.db.close()

    async def test_reimport_preserves_accumulated_history(self):
        # Регрессия: повторный импорт того же адреса не должен «обнулять»
        # накопленную статистику (INSERT OR REPLACE удалял строку целиком).
        await self.db.init()
        await self.db.save_wallets_batch([("aa1", "k1", "m1")])
        await self.db.update_wallet_health_batch({"aa1": (3, 7)})
        # Переимпорт: новые seed-значения, но счётчики обязаны сохраниться.
        await self.db.save_wallets_batch([("aa1", "k1new", "m1new")])
        st = await self.db.get_stats()
        self.assertEqual(st["total_actions"], 7, "переимпорт стёр накопленные total_actions")
        wallets = await self.db.get_all_wallets()
        self.assertEqual(wallets[0]["private_key"], "k1new")
        self.assertEqual(wallets[0]["mnemonic"], "m1new")
        conn = await self.db._connect()
        async with conn.execute("SELECT total_attempts FROM wallets WHERE address = 'aa1'") as cur:
            row = await cur.fetchone()
        self.assertEqual(row[0], 3, "переимпорт стёр накопленные total_attempts")
        await self.db.close()

    async def test_backup_cycle(self):
        if not HAS_ETH:
            self.skipTest("eth_account не установлена")
        await self.db.init()
        acc = Account.create()
        await self.db.save_wallets_batch(
            [
                (
                    acc.address,
                    acc.key.hex(),
                    "",
                )
            ]
        )
        await self.db.backup_now()
        backups = self.db.list_backups()
        self.assertEqual(len(backups), 1)
        self.assertTrue(await self.db.restore_backup(0))
        self.assertTrue(await self.db.delete_backup(0))
        backups = self.db.list_backups()
        self.assertEqual(len(backups), 0)
        await self.db.close()

    async def test_restore_cleans_stale_wal(self):
        await self.db.init()
        await self.db.backup_now()
        # stale WAL/SHM к моменту restore — чистятся восстановлением.
        # Соединение закрываем: truncate живого mmap-шного -shm под Windows запрещён.
        await self.db.close()
        db_path = Path(self.db.path)
        (db_path.parent / (db_path.name + "-wal")).write_bytes(b"stale")
        (db_path.parent / (db_path.name + "-shm")).write_bytes(b"stale")
        self.assertTrue(await self.db.restore_backup(0))
        self.assertEqual(await self.db.count_wallets(), 0)
        await self.db.close()

    async def test_restore_refuses_live_farm(self):
        from core.single_instance import SingleInstance, default_lock_path

        await self.db.init()
        await self.db.backup_now()
        before = Path(self.db.path).read_bytes()
        guard = SingleInstance(default_lock_path(str(self.db.path)))
        self.assertTrue(guard.acquire())
        try:
            with self.assertLogs("core.database", level="ERROR") as cm:
                self.assertFalse(await self.db.restore_backup(0))
            self.assertTrue(any("останови ферму" in line for line in cm.output))
            self.assertEqual(Path(self.db.path).read_bytes(), before)
        finally:
            guard.release()
        # Лок свободен — восстановление идёт как раньше.
        self.assertTrue(await self.db.restore_backup(0))
        await self.db.close()

    async def test_restore_survives_lock_backend_failure(self):
        await self.db.init()
        await self.db.backup_now()
        with mock.patch(
            "core.single_instance.SingleInstance", side_effect=RuntimeError("no backend")
        ):
            self.assertTrue(await self.db.restore_backup(0))
        await self.db.close()

    async def test_wrong_key_fails_closed(self):
        # Чтение БД ключом, не подходящим к данным, происходит fail-closed:
        # кошельки не расшифровываются и пропускаются.
        if not HAS_ETH:
            self.skipTest("eth_account не установлена")
        await self.db.init()
        acc = Account.create()
        await self.db.save_wallets_batch(
            [
                (
                    acc.address,
                    acc.key.hex(),
                    "",
                )
            ]
        )
        await self.db.close()
        bad = Database(str(self.dir / "state.db"), master_key=bytes(range(1, 33)))
        wallets = await bad.get_all_wallets()
        self.assertEqual(len(wallets), 0)
        await bad.close()

    async def test_log_actions_batch_raises_to_caller(self):
        """Ошибка БД больше не глотается молча: BatchWriter должен видеть отказ."""
        from unittest.mock import AsyncMock, patch

        await self.db.init()
        conn = self.db._db
        with patch.object(conn, "executemany", new=AsyncMock(side_effect=RuntimeError("boom"))):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                await self.db.log_actions_batch([("0x1", "transfer", "h", 1, "")])
        # БД осталась рабочей: следующий вызов без сбоя проходит.
        ok = await self.db.save_wallets_batch([("0x3", "k3", "m3")])
        self.assertTrue(ok)

    async def test_health_batch_raises_to_caller(self):
        from unittest.mock import AsyncMock, patch

        await self.db.init()
        conn = self.db._db
        with patch.object(conn, "executemany", new=AsyncMock(side_effect=RuntimeError("boom"))):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                await self.db.update_wallet_health_batch({"0x1": (1, 1)})

    async def test_save_wallets_forces_full_sync_and_restores(self):
        """save_wallets_batch коммитит в synchronous=FULL и возвращает NORMAL."""
        await self.db.init()
        await self.db.save_wallets_batch([("0x1", "k1", "m1")])
        conn = self.db._db
        async with conn.execute("PRAGMA synchronous") as cur:
            row = await cur.fetchone()
        self.assertEqual(row[0], 1, "после сейва прагма снова NORMAL")

    async def test_save_wallets_restores_sync_after_error(self):
        from unittest.mock import AsyncMock, patch

        await self.db.init()
        conn = self.db._db
        with patch.object(conn, "executemany", new=AsyncMock(side_effect=RuntimeError("boom"))):
            ok = await self.db.save_wallets_batch([("0x2", "k2", "m2")])
        self.assertFalse(ok, "фейл сейва возвращается наружу")
        # Прагма восстановлена даже после ошибки — БД снова боевая.
        ok2 = await self.db.save_wallets_batch([("0x4", "k4", "m4")])
        self.assertTrue(ok2)
        async with conn.execute("PRAGMA synchronous") as cur:
            row = await cur.fetchone()
        self.assertEqual(row[0], 1)

    async def test_cycle_history_record_and_read(self):
        await self.db.init()
        await self.db.record_cycle(
            mode="cycle",
            wallets=10,
            wallets_ok=8,
            actions_ok=33,
            errors=2,
            duration_s=12.5,
            rpc_url="http://rpc.test",
            rpc_calls=312,
            rpc_errors=7,
            rpc_latency_ms=180,
        )
        hist = await self.db.get_cycle_history(5)
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["actions_ok"], 33)
        self.assertEqual(hist[0]["wallets"], 10)
        self.assertEqual(hist[0]["errors"], 2)
        self.assertEqual(hist[0]["rpc_url"], "http://rpc.test")
        self.assertEqual(hist[0]["rpc_calls"], 312)
        self.assertEqual(hist[0]["rpc_errors"], 7)
        self.assertEqual(hist[0]["rpc_latency_ms"], 180)
        st = await self.db.get_cycle_stats()
        self.assertEqual(st["cycles"], 1)
        self.assertEqual(st["wallets"], 10)
        self.assertEqual(st["actions"], 33)
        await self.db.close()

    async def test_cycle_history_telemetry_defaults(self):
        """Запись без телеметрии (старые вызовы) даёт нули, не ломая чтение."""
        await self.db.init()
        await self.db.record_cycle(wallets=3, actions_ok=5)
        hist = await self.db.get_cycle_history(5)
        self.assertEqual(hist[0]["rpc_calls"], 0)
        self.assertEqual(hist[0]["rpc_errors"], 0)
        self.assertEqual(hist[0]["rpc_latency_ms"], 0)
        await self.db.close()

    async def test_cycle_history_migrates_old_schema(self):
        """БД со старой схемой (без колонок телеметрии) -> _ensure_schema добавляет их."""
        db_conn = await self.db._connect()
        await db_conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cycle_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                mode TEXT NOT NULL DEFAULT 'cycle',
                duration_s REAL DEFAULT 0,
                wallets INTEGER DEFAULT 0,
                wallets_ok INTEGER DEFAULT 0,
                actions_ok INTEGER DEFAULT 0,
                errors INTEGER DEFAULT 0,
                rpc_url TEXT DEFAULT ''
            )
            """
        )
        await db_conn.commit()
        await self.db._ensure_schema(db_conn)
        await db_conn.commit()
        async with db_conn.execute("PRAGMA table_info(cycle_history)") as cursor:
            cols = {row[1] for row in await cursor.fetchall()}
        for col in ("rpc_calls", "rpc_errors", "rpc_latency_ms"):
            self.assertIn(col, cols)
        await self.db.close()

    async def test_cycle_history_prune_keeps_latest(self):
        await self.db.init()
        for i in range(7):
            await self.db.record_cycle(wallets=i, actions_ok=i, keep=5)
        hist = await self.db.get_cycle_history(50)
        self.assertEqual(len(hist), 5)
        # Свежие первыми: последний записанный цикл с actions_ok=6
        self.assertEqual(hist[0]["actions_ok"], 6)
        st = await self.db.get_cycle_stats()
        self.assertEqual(st["cycles"], 5)
        await self.db.close()

    async def test_cycle_history_empty(self):
        await self.db.init()
        self.assertEqual(await self.db.get_cycle_history(10), [])
        st = await self.db.get_cycle_stats()
        self.assertEqual(st["cycles"], 0)
        await self.db.close()

    async def test_top_wallets_no_keys(self):
        await self.db.init()
        await self.db.save_wallets_batch([("aa1", "k1", "m1"), ("aa2", "k2", "m2"), ("aa3", "k3", "m3")])
        await self.db.update_wallet_health_batch({"aa1": (1, 5), "aa2": (1, 2), "aa3": (1, 7)})
        top = await self.db.get_top_wallets(2)
        self.assertEqual([w["address"] for w in top], ["aa3", "aa1"])
        self.assertEqual(len(top), 2)
        self.assertNotIn("private_key", top[0])
        all_top = await self.db.get_top_wallets()
        self.assertEqual(len(all_top), 3)
        self.assertEqual(all_top[-1]["total_actions"], 2)
        await self.db.close()

    async def test_all_addresses_no_key_decrypt(self):
        await self.db.init()
        await self.db.save_wallets_batch([("aa1", "k1", "m1"), ("aa2", "k2", "m2"), ("aa3", "k3", "m3")])
        addrs = await self.db.get_all_addresses()
        self.assertEqual(addrs, ["aa1", "aa2", "aa3"])
        limited = await self.db.get_all_addresses(limit=2)
        self.assertEqual(len(limited), 2)
        await self.db.close()

    async def test_any_seed_encrypted_states(self):
        # Fail-closed: БД без master-ключа ОТКАЗЫВАЕТСЯ писать seed-данные
        # (раньше молча хранила открытым текстом — см. security-аудит).
        plain_db = Database(str(self.dir / "plain.db"))
        await plain_db.init()
        with self.assertRaises(MasterKeyError):
            await plain_db.save_wallets_batch([("aa1", "k1", "m1")])
        self.assertFalse(await plain_db.any_seed_encrypted())
        self.assertEqual(await plain_db.count_wallets(), 0)
        await plain_db.close()
        # с ключом — значения получают префикс шифрования
        await self.db.init()
        await self.db.save_wallets_batch([("aa2", "k2", "m2")])
        self.assertTrue(await self.db.any_seed_encrypted())
        self.assertEqual(await self.db.count_wallets(), 1)

    async def test_count_wallets_counts_unreadable_with_wrong_key(self):
        # count_wallets учитывает СТРОКИ, а не расшифрованные кошельки: при
        # неверном master-ключе get_all_wallets() вернёт [], а счётчик укажет,
        # что кошельки есть — это признак подмены ключа (auto.py на нём
        # отменяет молчаливую генерацию нового флота).
        await self.db.init()
        await self.db.save_wallets_batch([("aa2", "k2", "m2")])
        wrong_db = Database(str(self.dir / "wrong.db"), master_key=b"\x00" * 32)
        await wrong_db.init()
        # init() открыл своё соединение на wrong.db; ниже оно перезаписывается,
        # поэтому закрываем именно его — иначе на Windows файл остаётся
        # заблокированным и cleanup() временной папки падает с PermissionError.
        own_conn = wrong_db._db
        wrong_db._db = self.db._db  # та же БД, другой ключ
        await own_conn.close()
        self.assertGreaterEqual(await wrong_db.count_wallets(), 1)
        self.assertEqual(await wrong_db.get_all_wallets(), [])
        await wrong_db.close()

    async def test_cycle_history_redacts_rpc_url(self):
        # RPC URL с API-ключом/credentials не должен попадать в БД и историю.
        await self.db.init()
        dirty = "https://user:pass@rpc.example/rpc/v1?api_key=SECRET&foo=bar#frag"
        await self.db.record_cycle(wallets=1, actions_ok=1, rpc_url=dirty, keep=3)
        hist = await self.db.get_cycle_history(5)
        self.assertEqual(hist[0]["rpc_url"], "https://rpc.example/rpc/v1")
        self.assertNotIn("SECRET", hist[0]["rpc_url"])
        self.assertNotIn("pass", hist[0]["rpc_url"])
        await self.db.close()


class TestDatabaseBackupMigrate(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.key = make_keyfile(self.dir)
        self.db = Database(str(self.dir / "state.db"), master_key=self.key)

    def tearDown(self):
        self.td.cleanup()

    async def test_migrate_legacy_seeds_encrypts_plaintext(self):
        # Legacy-строки (открытый текст) имитируем прямой SQL-вставкой:
        # save_wallets_batch без ключа теперь отказывает (fail-closed).
        plain = Database(str(self.dir / "legacy.db"))
        await plain.init()
        conn = await plain._connect()
        await conn.execute(
            "INSERT INTO wallets (address, private_key, mnemonic) VALUES (?, ?, ?)",
            ("0xaa", "0xkey", "seed words"),
        )
        await conn.commit()
        self.assertFalse(await plain.any_seed_encrypted())
        await plain.close()
        # Открытие с ключом мигрирует открытые значения в зашифрованные
        keyed = Database(str(self.dir / "legacy.db"), master_key=self.key)
        await keyed.init()
        self.assertTrue(await keyed.any_seed_encrypted())
        wallets = await keyed.get_all_wallets()
        self.assertEqual(wallets[0]["private_key"], "0xkey")
        self.assertEqual(wallets[0]["mnemonic"], "seed words")
        await keyed.close()

    async def test_save_without_key_raises_fail_closed(self):
        # Явный контракт fail-closed: запись seed-данных без master-ключа
        # запрещена громким исключением, а не тихим plaintext.
        keyless = Database(str(self.dir / "nokey.db"))
        await keyless.init()
        with self.assertRaises(MasterKeyError):
            await keyless.save_wallets_batch([("aa9", "k9", "m9")])
        self.assertEqual(await keyless.count_wallets(), 0)
        await keyless.close()

    async def test_backup_file_owner_only(self):
        # Бэкап с приватными ключами: файл доступен только владельцу.
        # Права выставляются ДО replace (окна с широким доступом нет).
        await self.db.init()
        await self.db.save_wallets_batch([("aa1", "k1", "m1")])
        path = await self.db.backup_now()
        self.assertIsNotNone(path)
        self.assertTrue(Path(path).exists())
        if os.name != "nt":
            import stat

            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600, f"бэкап доступен не только владельцу: {oct(mode)}")
        await self.db.close()

    async def test_backup_now_postgres_returns_none(self):
        self.db.is_postgres = True
        self.assertIsNone(await self.db.backup_now())
        self.assertEqual(self.db.list_backups(), [])
        self.assertFalse(await self.db.delete_backup(0))

    async def test_restore_backup_without_backups(self):
        await self.db.init()
        self.assertFalse(await self.db.restore_backup(0))
        await self.db.close()

    async def test_restore_backup_index_out_of_range(self):
        await self.db.init()
        await self.db.backup_now()
        self.assertFalse(await self.db.restore_backup(99))
        await self.db.close()

    async def test_list_backups_empty_initially(self):
        await self.db.init()
        self.assertEqual(self.db.list_backups(), [])
        await self.db.close()

    async def test_purge_backups_removes_files(self):
        backup_dir = self.dir / ".backup"
        backup_dir.mkdir()
        stale = backup_dir / "state.db.bak"
        stale.write_text("old")
        self.db._purge_backups()
        self.assertFalse(stale.exists())

    async def test_restrict_db_files_no_crash(self):
        await self.db.init()
        await self.db._restrict_db_files()
        await self.db.close()

    async def test_save_empty_batch_returns_true(self):
        await self.db.init()
        self.assertTrue(await self.db.save_wallets_batch([]))
        await self.db.close()

    async def test_get_group_manager(self):
        gm = self.db.get_group_manager()
        self.assertEqual(gm.db_path, self.db.path)


class TestRedactRpcUrl(unittest.TestCase):
    def test_query_and_credentials_stripped(self):
        self.assertEqual(
            _redact_rpc_url("https://user:pass@rpc.example/x?api_key=abc&d=1#frag"),
            "https://rpc.example/x",
        )

    def test_plain_url_unchanged(self):
        url = "https://rpc.example/rpc"
        self.assertEqual(_redact_rpc_url(url), url)

    def test_http_loopback_unchanged(self):
        url = "http://127.0.0.1:8545"
        self.assertEqual(_redact_rpc_url(url), url)

    def test_empty(self):
        self.assertEqual(_redact_rpc_url(""), "")
        self.assertIsNone(_redact_rpc_url(None))

    def test_list_redacted_elementwise(self):
        urls = [
            "https://user:pass@rpc.example/x?api_key=abc",
            "http://127.0.0.1:8545",
        ]
        out = _redact_rpc_url(urls)
        assert isinstance(out, list)
        self.assertEqual(out, ["https://rpc.example/x", "http://127.0.0.1:8545"])
        self.assertNotIn("abc", " ".join(out))
        self.assertNotIn("user", " ".join(out))


if __name__ == "__main__":
    unittest.main(verbosity=2)
