"""Verify actual CLI transport with offline response fixtures."""

import asyncio
import json
from unittest.mock import MagicMock, patch

import pytest

from tools import run_rpc_scenario as cli

CONFIG = {"network": {"chain_id": 46630, "rpc_url": "https://rpc.example/?key=hidden"}}


class Response:
    def __init__(self, data, status=200):
        self.status = status
        self.content = self
        self.raw = data if isinstance(data, bytes) else json.dumps(data).encode()

    async def iter_chunked(self, size):
        for i in range(0, len(self.raw), size):
            yield self.raw[i:i + size]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def envelope(result):
    return {"jsonrpc": "2.0", "id": 1, "result": result}


def run_with_responses(responses, config=CONFIG):
    session = MagicMock()
    session.__aenter__.return_value = session
    session.post.side_effect = responses
    with patch.object(cli.aiohttp, "ClientSession", return_value=session):
        result = asyncio.run(cli.execute(config, 1))
    return result, session


def test_success_transport_and_no_redirects():
    report, session = run_with_responses([
        Response(envelope(hex(46630))),
        Response(envelope("0x1")),
        Response(envelope({"number": "0x1", "hash": "0x" + "ab" * 32})),
    ])
    assert report["status"] == "pass"
    assert session.post.call_count == 3
    assert all(call.kwargs["allow_redirects"] is False for call in session.post.call_args_list)
    assert "hidden" not in json.dumps(report)


@pytest.mark.parametrize("response", [
    Response(envelope("0x1"), 302),
    Response(b"not JSON"),
    Response(b"x" * (cli.MAX_RESPONSE + 1)),
    Response([]),
    Response({"jsonrpc": "1.0", "id": 1, "result": "0x1"}),
    Response({"jsonrpc": "2.0", "id": True, "result": "0x1"}),
    Response({"jsonrpc": "2.0", "id": 2, "result": "0x1"}),
    Response({"jsonrpc": "2.0", "id": 1, "error": {"message": "hidden"}}),
    Response({"jsonrpc": "2.0", "id": 1}),
])
def test_transport_errors_are_inconclusive(response):
    report, session = run_with_responses([response])
    assert report["status"] == "inconclusive"
    assert session.post.call_count == 1
    assert "hidden" not in json.dumps(report)


@pytest.mark.parametrize("url", [
    "http://rpc.example", "https://u:p@rpc.example", "https:///missing", "https://@rpc.example",
    "https://:@rpc.example", "https://rpc.example:99999", "https://rpc.example/#fragment", 123,
])
def test_invalid_urls_rejected(url):
    with patch.object(cli.aiohttp, "ClientSession") as session:
        with pytest.raises(ValueError):
            asyncio.run(cli.execute({"network": {"chain_id": 46630, "rpc_url": url}}, 1))
        session.assert_not_called()


def test_unapproved_chain_no_http_requests():
    report, session = run_with_responses([], {"network": {"chain_id": 1, "rpc_url": "https://rpc.example"}})
    assert report["status"] == "blocked"
    session.post.assert_not_called()


def test_cli_archive_and_history(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.yaml"
    config.write_text("network: {}")
    store = tmp_path / "qa-runs.db"
    monkeypatch.setattr("sys.argv", ["rpc", "--config", str(config), "--store", str(store)])
    assert cli.main() == 2
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["status"] == "blocked"
    assert blocked["run_id"]
    monkeypatch.setattr("sys.argv", ["rpc", "--history", "--store", str(store), "--limit", "1"])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["runs"] == [blocked]


def test_cli_storage_error_does_not_hide_report(tmp_path, monkeypatch, capsys):
    store = tmp_path / "missing-parent" / "qa-runs.db"
    monkeypatch.setattr("sys.argv", ["rpc", "--config", str(tmp_path / "absent"), "--store", str(store)])
    assert cli.main() == 3
    output = capsys.readouterr()
    assert json.loads(output.out)["status"] == "blocked"
    assert "write failed" in output.err
    assert str(store) not in output.err


def test_cli_corrupt_history_is_not_empty(tmp_path, monkeypatch, capsys):
    store = tmp_path / "qa-runs.db"
    store.write_text("not a database")
    monkeypatch.setattr("sys.argv", ["rpc", "--history", "--store", str(store)])
    assert cli.main() == 3
    assert "read failed" in capsys.readouterr().err


def test_cli_selects_soak(tmp_path, monkeypatch, capsys):
    from unittest.mock import AsyncMock

    config = tmp_path / "config.yaml"
    config.write_text("network: {}")
    runner = AsyncMock(return_value={"status": "pass", "scenario": "rpc-soak-v1"})
    monkeypatch.setattr(cli, "execute", runner)
    monkeypatch.setattr("sys.argv", [
        "rpc", "--config", str(config), "--scenario", "soak", "--samples", "4", "--interval", "5",
    ])
    assert cli.main() == 0
    runner.assert_awaited_once_with({"network": {}}, 8.0, scenario="soak", samples=4, interval_s=5.0)
    assert json.loads(capsys.readouterr().out)["scenario"] == "rpc-soak-v1"


def test_soak_uses_same_bounded_http_transport():
    from unittest.mock import AsyncMock

    session = MagicMock()
    session.__aenter__.return_value = session
    responses = []
    for height in (1, 2):
        responses += [Response(envelope(hex(46630))), Response(envelope(hex(height))),
                      Response(envelope({"number": hex(height), "hash": "0x" + "ab" * 32}))]
    session.post.side_effect = responses
    with patch.object(cli.aiohttp, "ClientSession", return_value=session), \
            patch("core.soak.asyncio.sleep", new_callable=AsyncMock):
        result = asyncio.run(cli.execute(CONFIG, 1, scenario="soak", samples=2, interval_s=5))
    assert result["status"] == "pass"
    assert session.post.call_count == 6
    assert all(call.kwargs["allow_redirects"] is False for call in session.post.call_args_list)


def test_offline_chaos_cli_no_network(tmp_path, monkeypatch, capsys):
    store = tmp_path / "qa.db"
    monkeypatch.setattr("sys.argv", ["rpc", "--chaos-offline", "--store", str(store)])
    with patch.object(cli.aiohttp, "ClientSession") as session:
        assert cli.main() == 0
        session.assert_not_called()
    report = json.loads(capsys.readouterr().out)
    assert report["execution_mode"] == "synthetic"
    assert cli.recent_runs(store) == [report]


def test_offline_load_cli_no_network(tmp_path, monkeypatch, capsys):
    store = tmp_path / "qa.db"
    monkeypatch.setattr("sys.argv", [
        "rpc", "--load-offline", "--runs", "4", "--concurrency", "2", "--store", str(store),
    ])
    with patch.object(cli.aiohttp, "ClientSession") as session:
        assert cli.main() == 0
        session.assert_not_called()
    report = json.loads(capsys.readouterr().out)
    assert report["execution_mode"] == "synthetic"
    assert report["metrics"]["peak_fixture_calls"] == 2
    assert cli.recent_runs(store) == [report]


def test_shared_transport_rejects_non_read_method_before_http():
    from core.rpc_read import read_rpc

    session = MagicMock()
    with pytest.raises(ValueError, match="not approved"):
        asyncio.run(read_rpc(session, "https://rpc.example", "eth_sendRawTransaction", [], max_bytes=1024))
    session.post.assert_not_called()


def test_discovery_transport_bounded_and_checks_envelope():
    from core import netdiscovery

    session = MagicMock()
    session.post.side_effect = [
        Response({"jsonrpc": "2.0", "id": 987, "result": "0x1"}),
        Response(envelope("0x1")),
        Response(b"x" * 65),
    ]

    async def run():
        with patch.object(netdiscovery, "_MAX_DISCOVERY_RESPONSE", 64):
            assert await netdiscovery._rpc("eth_chainId", "https://rpc.example", session=session) == "0x1"
            with pytest.raises(RuntimeError, match="Invalid JSON-RPC"):
                await netdiscovery._rpc("eth_chainId", "https://rpc.example", session=session)
            with pytest.raises(RuntimeError, match="too large"):
                await netdiscovery._rpc("eth_chainId", "https://rpc.example", session=session)

    asyncio.run(run())
    assert all(call.kwargs["allow_redirects"] is False for call in session.post.call_args_list)
