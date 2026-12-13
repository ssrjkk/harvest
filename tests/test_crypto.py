"""Тесты крипто-слоя: шифрование/дешифрование и fail-closed master-ключ."""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core.crypto as crypto_mod
from core.crypto import MasterKeyError, decrypt_seed, encrypt_seed, resolve_master_key


class HasKeyConfigMixin:
    def make_config(self, key_file):
        return {"database": {"master_key": str(key_file)}}


class TestCryptoRoundtrip(unittest.TestCase):
    def test_roundtrip(self):
        key = bytes(range(32))
        plain = "0x" + "ab" * 32
        enc = encrypt_seed(key, plain)
        assert isinstance(enc, str)
        self.assertTrue(enc.startswith("enc:"))
        self.assertEqual(decrypt_seed(key, enc), plain)

    def test_null_handling(self):
        self.assertIsNone(encrypt_seed(None, None))
        self.assertIsNone(decrypt_seed(None, None))
        self.assertIsNone(decrypt_seed(bytes(range(32)), None))

    def test_encrypt_without_key_raises_fail_closed(self):
        from core.crypto import MasterKeyError

        with self.assertRaises(MasterKeyError):
            encrypt_seed(None, "0xsecret")

    def test_wrong_key_fails(self):
        enc = encrypt_seed(bytes(range(32)), "0x" + "aa" * 32)
        with self.assertRaises(ValueError):
            decrypt_seed(bytes(range(1, 33)), enc)

    def test_decrypt_legacy_passthrough(self):
        # Значение без префикса enc: — legacy/plaintext, возвращается как есть
        self.assertEqual(decrypt_seed(bytes(range(32)), "0xplain"), "0xplain")

    def test_encrypt_without_cryptography_fails_closed(self):
        with mock.patch.object(crypto_mod, "_aesgcm", return_value=None):
            with self.assertRaises(MasterKeyError):
                encrypt_seed(bytes(range(32)), "secret")

    def test_decrypt_without_cryptography_fails(self):
        with mock.patch.object(crypto_mod, "_aesgcm", return_value=None):
            with self.assertRaises(ValueError):
                decrypt_seed(bytes(range(32)), "enc:" + "00" * 40)

    def test_require_crypto_raises_without_lib(self):
        with mock.patch.object(crypto_mod, "_aesgcm", return_value=None):
            with self.assertRaises(MasterKeyError):
                crypto_mod._require_crypto()

    def test_aesgcm_import_failure_cached(self):
        old = (crypto_mod._AESGCM, crypto_mod._AESGCM_IMPORT_FAILED)
        crypto_mod._AESGCM = None
        crypto_mod._AESGCM_IMPORT_FAILED = False
        try:
            with mock.patch.dict(sys.modules, {"cryptography.hazmat.primitives.ciphers.aead": None}):
                self.assertIsNone(crypto_mod._aesgcm())
            self.assertTrue(crypto_mod._AESGCM_IMPORT_FAILED)
        finally:
            crypto_mod._AESGCM, crypto_mod._AESGCM_IMPORT_FAILED = old

    def test_encrypt_error_wrapped_as_master_key_error(self):
        fake = mock.MagicMock()
        fake.return_value.encrypt.side_effect = RuntimeError("boom")
        with mock.patch.object(crypto_mod, "_aesgcm", return_value=fake):
            with self.assertRaises(MasterKeyError):
                encrypt_seed(bytes(range(32)), "secret")


class TestMasterKey(unittest.TestCase, HasKeyConfigMixin):
    def tearDown(self):
        os.environ.pop("FARMER_MASTER_KEY", None)

    def test_file_key(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".key") as f:
            f.write(bytes.fromhex("ab" * 32))
            path = f.name
        try:
            cfg = {"database": {"master_key": path}}
            self.assertEqual(resolve_master_key(cfg), bytes.fromhex("ab" * 32))
        finally:
            os.unlink(path)

    def test_missing_key_fails_closed(self):
        with self.assertRaises(MasterKeyError):
            resolve_master_key({"database": {"master_key": "/nonexistent/definitely/not/here"}})

    def test_create_key_atomic_no_leftovers(self):
        # Создание ключа должно быть атомарным: после успеха нет .tmp,
        # а файл содержит ровно тот ключ, что вернула функция.
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "master.key"
            cfg = self.make_config(path)
            key = resolve_master_key(cfg)
            self.assertEqual(len(key), 32)
            self.assertTrue(path.exists())
            self.assertEqual(path.read_bytes(), key)
            self.assertEqual(list(Path(d).glob("*.tmp")), [])
            # Повторный вызов возвращает тот же сохранённый ключ
            self.assertEqual(resolve_master_key(cfg), key)

    def test_concurrent_key_creation_preserves_winner(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "master.key"
            cfg = self.make_config(path)
            winner = bytes(range(32))
            real_link = os.link

            def competing_link(src, dst):
                path.write_bytes(winner)
                return real_link(src, dst)

            with mock.patch.object(crypto_mod.os, "link", side_effect=competing_link):
                self.assertEqual(resolve_master_key(cfg), winner)
            self.assertEqual(path.read_bytes(), winner)
            self.assertEqual(list(Path(d).glob("*.tmp")), [])

    def test_concurrent_invalid_key_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "master.key"
            cfg = self.make_config(path)
            real_link = os.link

            def competing_link(src, dst):
                path.write_bytes(b"invalid")
                return real_link(src, dst)

            with mock.patch.object(crypto_mod.os, "link", side_effect=competing_link):
                with self.assertRaisesRegex(MasterKeyError, "Concurrent master key"):
                    resolve_master_key(cfg)
            self.assertEqual(path.read_bytes(), b"invalid")
            self.assertEqual(list(Path(d).glob("*.tmp")), [])

    def test_failed_publish_cleans_temp_key(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "master.key"
            with mock.patch.object(crypto_mod.os, "link", side_effect=OSError("denied")):
                with self.assertRaises(MasterKeyError):
                    resolve_master_key(self.make_config(path))
            self.assertFalse(path.exists())
            self.assertEqual(list(Path(d).glob("*.tmp")), [])

    def test_env_key(self):
        os.environ["FARMER_MASTER_KEY"] = "cd" * 32
        cfg = {"database": {"master_key": ""}}
        self.assertEqual(resolve_master_key(cfg), bytes.fromhex("cd" * 32))

    def test_env_key_with_0x_prefix(self):
        os.environ["FARMER_MASTER_KEY"] = "0x" + "cd" * 32
        self.assertEqual(resolve_master_key({"database": {"master_key": ""}}), bytes.fromhex("cd" * 32))

    def test_env_key_wrong_length_fails_closed(self):
        os.environ["FARMER_MASTER_KEY"] = "ab" * 16  # 32 hex = 16 байт, нужно 32
        with self.assertRaises(MasterKeyError):
            resolve_master_key({"database": {"master_key": ""}})

    def test_corrupted_key_file_fails_closed(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".key") as f:
            f.write(b"short")
            path = f.name
        try:
            with self.assertRaises(MasterKeyError):
                resolve_master_key({"database": {"master_key": path}})
        finally:
            os.unlink(path)

    def test_restrict_permissions_failure_does_not_break_read(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".key") as f:
            f.write(bytes.fromhex("ab" * 32))
            path = f.name
        try:
            with mock.patch("core.crypto.restrict_file_permissions", side_effect=OSError("denied")):
                self.assertEqual(
                    resolve_master_key({"database": {"master_key": path}}), bytes.fromhex("ab" * 32)
                )
        finally:
            os.unlink(path)

    def test_bad_env_fails_closed(self):
        os.environ["FARMER_MASTER_KEY"] = "nothex!"
        with self.assertRaises(MasterKeyError):
            resolve_master_key({"database": {"master_key": ""}})

    def test_ignore_env_skips_env_and_reads_file(self):
        os.environ["FARMER_MASTER_KEY"] = "cd" * 32
        with tempfile.NamedTemporaryFile(delete=False, suffix=".key") as f:
            f.write(bytes.fromhex("ab" * 32))
            path = f.name
        try:
            cfg = {"database": {"master_key": path}}
            # ignore_env=True игнорирует даже валидный env — читаем файл
            self.assertEqual(resolve_master_key(cfg, ignore_env=True), bytes.fromhex("ab" * 32))
        finally:
            os.unlink(path)

    def test_key_next_to_db_used_when_cwd_has_none(self):
        """Ключ рядом с БД находится, даже если в CWD его нет."""
        from core.crypto import encrypt_seed

        with tempfile.TemporaryDirectory() as d:
            dbdir = Path(d) / "data"
            dbdir.mkdir()
            db = dbdir / "farming.db"
            con = sqlite3.connect(str(db))
            con.execute(
                "CREATE TABLE wallets (address TEXT PRIMARY KEY, private_key TEXT, "
                "mnemonic TEXT, total_actions INTEGER DEFAULT 0)"
            )
            key = bytes.fromhex("11" * 32)
            con.execute(
                "INSERT INTO wallets VALUES (?,?,?,?)",
                ("0x" + "ab" * 20, encrypt_seed(key, "0xsecret"), None, 0),
            )
            con.commit()
            con.close()
            (dbdir / "master.key").write_bytes(key)

            cwd = Path(d) / "elsewhere"
            cwd.mkdir()
            prev = os.getcwd()
            os.chdir(cwd)
            try:
                cfg = {"database": {"master_key": "master.key", "path": str(db)}}
                got = resolve_master_key(cfg, ignore_env=True, db_path=str(db))
            finally:
                os.chdir(prev)
            self.assertEqual(got, key)

    def test_wrong_cwd_key_skipped_for_working_db_key(self):
        """Ключ из CWD, не подходящий к БД, уступает рабочему ключу рядом с БД."""
        from core.crypto import encrypt_seed

        with tempfile.TemporaryDirectory() as d:
            dbdir = Path(d) / "data"
            dbdir.mkdir()
            db = dbdir / "farming.db"
            con = sqlite3.connect(str(db))
            con.execute(
                "CREATE TABLE wallets (address TEXT PRIMARY KEY, private_key TEXT, "
                "mnemonic TEXT, total_actions INTEGER DEFAULT 0)"
            )
            good = bytes.fromhex("22" * 32)
            con.execute(
                "INSERT INTO wallets VALUES (?,?,?,?)",
                ("0x" + "ab" * 20, encrypt_seed(good, "0xsecret"), None, 0),
            )
            con.commit()
            con.close()
            (dbdir / "master.key").write_bytes(good)

            cwd = Path(d) / "elsewhere"
            cwd.mkdir()
            (cwd / "master.key").write_bytes(bytes.fromhex("33" * 32))  # чужой
            prev = os.getcwd()
            os.chdir(cwd)
            try:
                cfg = {"database": {"master_key": "master.key", "path": str(db)}}
                got = resolve_master_key(cfg, ignore_env=True, db_path=str(db))
            finally:
                os.chdir(prev)
            self.assertEqual(got, good)

    def test_no_working_key_refuses_to_open_database(self):
        """Do not silently select an invalid key for an encrypted database."""
        with tempfile.TemporaryDirectory() as d:
            dbdir = Path(d) / "data"
            dbdir.mkdir()
            db = dbdir / "farming.db"
            con = sqlite3.connect(str(db))
            con.execute(
                "CREATE TABLE wallets (address TEXT PRIMARY KEY, private_key TEXT, "
                "mnemonic TEXT, total_actions INTEGER DEFAULT 0)"
            )
            con.execute(
                "INSERT INTO wallets VALUES (?,?,?,?)",
                ("0x" + "ab" * 20, "enc:" + "00" * 40, None, 0),
            )
            con.commit()
            con.close()
            first = bytes.fromhex("44" * 32)
            (dbdir / "master.key").write_bytes(first)
            cfg = {"database": {"master_key": str(dbdir / "master.key"), "path": str(db)}}
            with self.assertRaisesRegex(MasterKeyError, "No available key"):
                resolve_master_key(cfg, ignore_env=True, db_path=str(db))
            self.assertEqual((dbdir / "master.key").read_bytes(), first)
            (dbdir / "master.key").unlink()
            with self.assertRaisesRegex(MasterKeyError, "Encryption key missing"):
                resolve_master_key(cfg, ignore_env=True, db_path=str(db))
            self.assertFalse((dbdir / "master.key").exists())
            with mock.patch.dict(os.environ, {"HARVEST_DB_MASTER_KEY": "ab" * 32}):
                with self.assertRaisesRegex(MasterKeyError, "cannot be opened"):
                    resolve_master_key(cfg, db_path=str(db))

    def test_sample_seed_missing_or_empty_db(self):
        import sqlite3

        from core import crypto

        self.assertIsNone(crypto._sample_encrypted_seed("/nonexistent/x.db"))
        self.assertIsNone(crypto._sample_encrypted_seed("postgres://u:p@h/db"))
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "empty.db"
            with sqlite3.connect(db) as con:
                con.execute("CREATE TABLE unrelated (id INTEGER)")
            con.close()
            self.assertIsNone(crypto._sample_encrypted_seed(str(db)))

    def test_existing_unreadable_database_prevents_new_key(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "broken.db"
            db.write_bytes(b"not a database")
            key = Path(d) / "master.key"
            cfg = {"database": {"master_key": str(key)}}
            with self.assertRaisesRegex(MasterKeyError, "Cannot inspect existing SQLite"):
                resolve_master_key(cfg, ignore_env=True, db_path=str(db))
            self.assertFalse(key.exists())
            self.assertEqual(db.read_bytes(), b"not a database")

    def test_separated_db_key_has_precedence(self):
        from unittest.mock import patch

        with patch.dict(os.environ, {"FARMER_MASTER_KEY": "ab" * 32, "HARVEST_DB_MASTER_KEY": "cd" * 32}):
            self.assertEqual(resolve_master_key({}), bytes.fromhex("cd" * 32))

    def test_ignore_env_rescues_from_bad_env(self):
        os.environ["FARMER_MASTER_KEY"] = "nothex!"
        with tempfile.NamedTemporaryFile(delete=False, suffix=".key") as f:
            f.write(bytes.fromhex("ef" * 32))
            path = f.name
        try:
            cfg = {"database": {"master_key": path}}
            # Обычный путь fail-closed
            with self.assertRaises(MasterKeyError):
                resolve_master_key(cfg)
            # ignore_env=True — работает от файла, не трогая env
            self.assertEqual(resolve_master_key(cfg, ignore_env=True), bytes.fromhex("ef" * 32))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
