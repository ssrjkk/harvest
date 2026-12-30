"""Тесты ops-логики бота (portal/bot_ops.py): конструкторы /cmd и /cfg,
проверка YAML /check, справочник и форматирование в стиле сайта."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from portal import bot_ops as ops


class TestParseHelpers(unittest.TestCase):
    def test_ref_bounds_match_docs(self):
        """Границы в /ref, на сайте и в доке — одни и те же цифры.

        Три витрины одного набора ограничений: разъехались — правим все три.
        Дока разбита: DOCUMENTATION.md — хаб (§1–2), остальное — devdocs/*.md.
        """
        root = Path(__file__).resolve().parent.parent
        demo = (root / "docs" / "demo.html").read_text(encoding="utf-8")
        doc = (root / "DOCUMENTATION.md").read_text(encoding="utf-8")
        for part in sorted((root / "devdocs").glob("*.md")):
            doc += "\n" + part.read_text(encoding="utf-8")
        for token in ("50000", "0.05", "1..1000", "99999", "7 дней"):
            with self.subTest(token=token):
                self.assertIn(token, ops.REF_TEXT)
                self.assertIn(token, demo)
                self.assertIn(token, doc)

    def test_status_health_none_shows_dash(self):
        # Протухший снимок: health_factor=None — раньше float(None) ронял /status.
        txt = ops.fmt_status({"pool": {}, "db": {}, "health_factor": None, "running": False})
        self.assertIn("—", txt)

    def test_parse_count(self):
        self.assertEqual(ops.parse_count("50"), 50)
        for bad in ["", "xx", "0", "-1", "5001", "1.5", None]:
            self.assertIsNone(ops.parse_count(bad))  # type: ignore[arg-type]

    def test_parse_cycles(self):
        self.assertEqual(ops.parse_cycles("0"), 0)
        self.assertEqual(ops.parse_cycles("100000"), 100000)
        for bad in ["", "xx", "-1", "100001", None]:
            self.assertIsNone(ops.parse_cycles(bad))  # type: ignore[arg-type]

    def test_known_slug(self):
        self.assertTrue(ops.known_slug("vibe"))
        self.assertTrue(ops.known_slug("ARC"))
        self.assertFalse(ops.known_slug("nope"))
        self.assertFalse(ops.known_slug(""))


class TestBuildCommand(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(
            ops.build_command("vibevibe"),
            "python auto.py --config config_vibevibe.yaml --wallets 50 --cycles 5",
        )

    def test_full_args_and_alias(self):
        self.assertEqual(
            ops.build_command("vibe", 10, 2, True),
            "python auto.py --config config_vibevibe.yaml --wallets 10 --cycles 2 --skip-faucet",
        )
        self.assertIn("config.simple.yaml", ops.build_command("simple", 1, 0))

    def test_bad_args_raise(self):
        for args in [("nope", 50, 5), ("vibe", 0, 5), ("vibe", 5001, 5), ("vibe", 50, -1)]:
            with self.assertRaises(ValueError, msg=str(args)):
                ops.build_command(*args)

    def test_parse_usage_and_errors(self):
        self.assertIn("/cmd", ops.parse_cmd_args("/cmd"))
        out = ops.parse_cmd_args("/cmd vibe 50 5")
        self.assertIn("python auto.py", out)
        self.assertIn("config_vibevibe.yaml", out)
        self.assertIn("[err]", ops.parse_cmd_args("/cmd vibe xx 5"))
        self.assertIn("[err]", ops.parse_cmd_args("/cmd nope 1 1"))


class TestBuildConfigYaml(unittest.TestCase):
    def test_patches_count_and_validates(self):
        name, text = ops.build_config_yaml("arc", 7)
        self.assertEqual(name, "config_arc.yaml")
        self.assertIn("count: 7", text)
        self.assertIn("chain_id: 5042002", text)

    def test_unknown_and_range(self):
        with self.assertRaises(ValueError):
            ops.build_config_yaml("nope", 10)
        with self.assertRaises(ValueError):
            ops.build_config_yaml("vibe", 0)

    def test_missing_and_broken_files(self):
        import unittest.mock as mock

        with mock.patch.dict(ops._CMD_NETS, {"ghost": "ghost.yaml"}):
            with self.assertRaises(ValueError):
                ops.build_config_yaml("ghost", 5)
        with tempfile.TemporaryDirectory() as td:
            bad = os.path.join(td, "bad.yaml")
            Path(bad).write_text("- just\n- a list\n", encoding="utf-8")
            with mock.patch.dict(ops._CMD_NETS, {"bad": "bad.yaml"}):
                with mock.patch.object(ops, "_ROOT", td):
                    with self.assertRaises(ValueError):
                        ops.build_config_yaml("bad", 5)
            fail = os.path.join(td, "fail.yaml")
            Path(fail).write_text(
                "network:\n  rpc_url: https://x.example/\n  chain_id: 1\n"
                "wallets:\n  count: 5\n",
                encoding="utf-8",
            )
            with mock.patch.dict(ops._CMD_NETS, {"fail": "fail.yaml"}):
                with mock.patch.object(ops, "_ROOT", td):
                    with self.assertRaises(ValueError):
                        ops.build_config_yaml("fail", 5)
            nowal = os.path.join(td, "nowal.yaml")
            Path(nowal).write_text(
                "network:\n  rpc_url: https://x.example/\n  chain_id: 1\n",
                encoding="utf-8",
            )
            with mock.patch.dict(ops._CMD_NETS, {"nowal": "nowal.yaml"}):
                with mock.patch.object(ops, "_ROOT", td):
                    with self.assertRaises(ValueError):
                        ops.build_config_yaml("nowal", 5)


class TestCheckConfig(unittest.TestCase):
    GOOD = (
        "network:\n  rpc_url: https://rpc.testnet.chain.robinhood.com\n  chain_id: 46630\n"
        "wallets:\n  count: 5\nfaucet:\n  enabled: true\n  min_balance: 0.005\n"
        "  target_balance: 0.05\nactions:\n  - type: transfer\n    target: random_wallet\n"
        "farming:\n  actions_per_cycle: [3, 8]\nthreading:\n  max_workers: 20\n"
        "database:\n  path: farming_state.db\nadvanced:\n  gas_limit: 100000\n"
    )

    def test_good_config_ok(self):
        ok, lines = ops.check_config_text(self.GOOD)
        self.assertTrue(ok)
        self.assertTrue(any("[ok]" in line for line in lines))

    def test_bad_config_reports_without_echo(self):
        bad = self.GOOD.replace("chain_id: 46630", "chain_id: 0")
        ok, lines = ops.check_config_text(bad)
        self.assertFalse(ok)
        self.assertTrue(any("[err]" in line for line in lines))
        # Входной текст не цитируется обратно.
        self.assertNotIn("target_balance", "\n".join(lines))

    def test_malformed_and_huge(self):
        ok, _ = ops.check_config_text("network: [unclosed")
        self.assertFalse(ok)
        ok, _ = ops.check_config_text("- just\n- a\n- list\n")
        self.assertFalse(ok)
        ok, lines = ops.check_config_text("x" * (16 * 1024 + 1))
        self.assertFalse(ok)
        self.assertIn("16", lines[0])

    def test_secrets_redacted(self):
        evil = self.GOOD.replace(
            "https://rpc.testnet.chain.robinhood.com",
            "http://user:pass@evil.example/rpc?api_key=SECRET",
        )
        ok, lines = ops.check_config_text(evil)
        self.assertFalse(ok)
        blob = "\n".join(lines)
        self.assertNotIn("SECRET", blob)
        self.assertNotIn("user:pass", blob)


class TestOpsFormat(unittest.TestCase):
    def _data(self, **kw):
        d = {
            "running": True, "wallet_count": 12, "health_factor": 0.9,
            "pool": {"actions": 80, "errors": 20, "cycles": 4, "processed": 12,
                     "dropped": 0, "dyn_workers": 6, "paused": False},
            "db": {"cycles": 4},
        }
        d.update(kw)
        return d

    def test_status_markers_and_escape(self):
        s = ops.fmt_status(self._data())
        self.assertIn("[RUN]", s)
        self.assertIn("80.0%", s)
        self.assertIn("harvest //", s)
        evil = self._data(wallet_count="<b>x</b>")
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", ops.fmt_status(evil))

    def test_malformed_status_and_pnl_do_not_crash(self):
        broken = {"running": True, "health_factor": "bad", "wallet_count": float("inf"),
                  "pool": {"actions": float("inf"), "errors": float("nan"), "cycles": -1},
                  "db": "damaged"}
        self.assertIn("действия  — · ошибки —", ops.fmt_status(broken))
        self.assertIn("health: —", ops.fmt_doctor(broken))
        for text in (ops.fmt_status(broken), ops.fmt_stats(broken), ops.fmt_doctor(broken)):
            self.assertNotIn("inf", text)
            self.assertNotIn("nan", text)
        self.assertIn("[RUN]", ops.fmt_stats({"running": True, "pool": "damaged"}))
        pnl = ops.fmt_pnl({"actions_ok": float("inf"), "actions_fail": float("nan"),
                           "farm_delta": float("inf"), "by_reason": 17})
        self.assertIn("Δ прогона: —", pnl)
        self.assertNotIn("+inf", pnl)
        self.assertEqual(ops.snapshot_count(10**30), 0)
        self.assertEqual(ops.snapshot_count("12"), 12)

    def test_partial_report_does_not_pretend_missing_metrics_are_zero(self):
        self.assertIn("действия  80 · ошибки —", ops.fmt_status(self._data(
            pool={"actions": 80, "errors": float("nan"), "cycles": 4})))
        self.assertIn("успех     —", ops.fmt_status(self._data(
            pool={"actions": 80, "errors": None, "cycles": 4})))
        self.assertIn("0.0%", ops.fmt_status(self._data(pool={"actions": 0, "errors": 5, "cycles": 1})))
        self.assertIn("успех     —", ops.fmt_status(self._data(pool={"actions": 0, "errors": 0, "cycles": 0})))
        self.assertIn("отказов: — (—)", ops.fmt_pnl({"actions_ok": 1, "actions_fail": None}))
        self.assertIn("отказов: 0 (100.0%)", ops.fmt_pnl({"actions_ok": 1, "actions_fail": 0}))
        self.assertIn("отказов: 0 (—)", ops.fmt_pnl({"actions_ok": 0, "actions_fail": 0}))
        self.assertIn("health: —", ops.fmt_doctor(self._data(health_factor=None)))
        self.assertIn("health 0.00", ops.fmt_doctor(self._data(health_factor=0.0)))
        self.assertIn("счётчики действий или ошибок недоступны",
                      ops.fmt_doctor(self._data(pool={"actions": 1, "errors": None})))
        self.assertIn("накоплено много ошибок",
                      ops.fmt_doctor(self._data(pool={"actions": 1, "errors": 100})))
        self.assertIn("— (2/—)", ops._progress_bar(2, None))
        self.assertIn("— (—/2)", ops._progress_bar(None, 2))
        self.assertIn("—", ops.fmt_stats(self._data(pool={"actions": 1.5, "errors": True})))

    def test_progress_bar_stays_bounded_for_inconsistent_counts(self):
        text = ops._progress_bar(200, 2)
        self.assertEqual(text.count("▱"), 10)
        self.assertIn("— (200/2)", text)
        self.assertIn("— (—/—)", ops._progress_bar(float("inf"), float("nan")))
        self.assertIn("0% (0/0)", ops._progress_bar(0, 0))

    def test_status_stopped(self):
        s = ops.fmt_status(self._data(running=False, pool={}))
        self.assertIn("[STOP]", s)
        self.assertIn("—", s)

    def test_status_running_paused(self):
        d = self._data()
        d["pool"]["paused"] = True
        self.assertIn("[RUN+PAUSE]", ops.fmt_status(d))

    def test_stats_doctor_history(self):
        self.assertIn("[RUN]", ops.fmt_stats(self._data()))
        d = ops.fmt_doctor(self._data(network="vibevibe", chain_id=46630))
        self.assertIn("[ok]", d)
        self.assertIn("vibevibe", d)
        self.assertIn("46630", d)
        d2 = ops.fmt_doctor({"running": False, "pool": {}, "db": {}})
        self.assertIn("[err]", d2)
        self.assertIn("chain_id", d2)
        h = ops.fmt_history([{"id": 1, "errors": 0, "started_at": "2026-01-01",
                              "duration_s": 9, "wallets": 3, "actions_ok": 5}])
        self.assertIn("[ok] #1", h)
        self.assertIn("Пусто", ops.fmt_history([]))

    def test_malformed_cycle_history_keeps_valid_rows_and_unknown_metrics(self):
        rows = [
            {"id": 1, "errors": float("inf"), "duration_s": float("nan"),
             "wallets": -2, "actions_ok": 2**60},
            None,
            {"id": 2, "errors": "bad", "duration_s": -1, "wallets": 1.5,
             "actions_ok": True},
            {"id": 3, "errors": 2, "duration_s": 9, "wallets": 3, "actions_ok": 5},
        ]
        text = ops.fmt_history(rows)
        self.assertIn("[warn] #1", text)
        self.assertIn("[warn] #2", text)
        self.assertIn("[err 2] #3", text)
        self.assertIn("9с · кошельков 3 · действий 5 · ошибок 2", text)
        self.assertNotIn("inf", text)
        self.assertNotIn("nan", text)
        self.assertNotIn("[ok] #1", text)
        self.assertIn("кошельков — · действий — · ошибок —", text)
        self.assertIn("Пусто", ops.fmt_history("damaged"))

    def test_fmt_pnl(self):
        # пусто — прогона ещё не было
        self.assertIn("Пусто", ops.fmt_pnl(None))
        self.assertIn("Пусто", ops.fmt_pnl({}))
        snap = {
            "actions_ok": 9, "actions_fail": 3,
            "farm_delta": -0.25, "faucet_delta": 0.5,
            "measured": 25, "total_wallets": 1000, "window_actions": 12,
            "created_at": "2026-01-01 10:00:00",
            "by_reason": [{"reason": "reverted", "count": 3}, "мусор", {"ok": 1}],
        }
        out = ops.fmt_pnl(snap)
        self.assertIn("75.0%", out)
        self.assertIn("-0.250000", out)
        self.assertIn("+0.500000", out)
        self.assertIn("reverted", out)
        self.assertIn("25/1000", out)
        # битые значения дельты не должны ломать вывод
        out2 = ops.fmt_pnl({"actions_ok": 1, "actions_fail": 0,
                             "farm_delta": "не число", "faucet_delta": None})
        self.assertIn("—", out2)

    def test_balance_report_marks_invalid_and_partial_values(self):
        rows = [
            {"address": "sample", "balance": "1.5"},
            {"address": "<bad>", "balance": "bad"},
            {"address": "negative", "balance": -1},
            {"address": "nonfinite", "balance": float("inf")},
            {"address": "nan", "balance": float("nan")},
            {"address": "boolean", "balance": True},
            {"address": "unknown", "balance": None},
            None,
        ]
        text = ops.fmt_balances(rows)
        self.assertIn("Итого: 1.5000 ETH (только известные)", text)
        self.assertIn("7 — данные недоступны или некорректны", text)
        self.assertIn("&lt;bad&gt;", text)
        self.assertNotIn("<bad>", text)
        self.assertNotIn("inf ETH", text)
        self.assertNotIn("nan ETH", text)
        self.assertIn("запись недоступна", text)
        self.assertIn("Итого: —", ops.fmt_balances([{"balance": None}]))
        self.assertIn("Итого: 0.0000 ETH", ops.fmt_balances([{"balance": 0}]))
        self.assertIn("Итого: —", ops.fmt_balances([{"balance": 1e308}, {"balance": 1e308}]))
        self.assertIn("Данные баланса недоступны", ops.fmt_balances({"balance": 1}))
        self.assertIn("Кошельков пока нет", ops.fmt_balances([]))

    def test_networks_marks(self):
        s = ops.fmt_networks([
            {"slug": "a", "name": "A", "running": True, "tagline": "t"},
            {"slug": "b", "name": "B", "current": True},
            {"slug": "c", "name": "C"},
        ])
        self.assertIn("[RUN]", s)
        self.assertIn("[CUR]", s)
        self.assertIn("[···]", s)

    def test_wallets_spoiler_and_escape(self):
        w = [{"address": "0xabc", "total_actions": 2,
              "private_key": "<key>", "mnemonic": "<m>"}]
        public, pages = ops._fmt_wallets_page(w, 1)
        self.assertEqual(pages, 1)
        self.assertNotIn("&lt;key&gt;", public)
        self.assertNotIn("&lt;m&gt;", public)
        self.assertNotIn("<spoiler>", public)
        s, pages = ops._fmt_wallets_page(w, 1, include_secrets=True)
        self.assertEqual(pages, 1)
        self.assertIn("<spoiler>", s)
        self.assertIn("&lt;key&gt;", s)

    def test_ref_text(self):
        self.assertIn("harvest // СПРАВКА", ops.REF_TEXT)
        self.assertLess(len(ops.REF_TEXT), 4000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
