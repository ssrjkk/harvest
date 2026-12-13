"""Run a bounded read-only RPC smoke scenario and emit JSON to stdout.

Run from the repository: python tools/run_rpc_scenario.py --config config_arc.yaml
No transactions or wallet operations. The config path is local operator input.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import aiohttp
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.run_store import MAX_HISTORY, recent_runs, save_run  # noqa: E402
from core.scenario import run_rpc_smoke  # noqa: E402

MAX_RESPONSE = 1024 * 1024


async def execute(config: dict, timeout_s: float) -> dict:
    net = config["network"]
    url = net["rpc_url"]
    if isinstance(url, list):
        url = url[0]
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("RPC must be an HTTPS URL without embedded credentials")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as session:
        async def rpc(method: str, params: list):
            body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            async with session.post(url, json=body, allow_redirects=False) as response:
                if response.status != 200:
                    raise RuntimeError("RPC HTTP failure")
                data = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE:
                        raise ValueError("RPC response too large")
                payload = json.loads(data)
                if (not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0"
                        or type(payload.get("id")) is not int or payload["id"] != 1
                        or payload.get("error") is not None or "result" not in payload):
                    raise ValueError("Invalid JSON-RPC response")
                return payload["result"]

        return await run_rpc_smoke(net["chain_id"], rpc, timeout_s=timeout_s)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--config", type=Path)
    action.add_argument("--history", action="store_true")
    parser.add_argument("--store", type=Path, help="Separate local QA SQLite archive")
    parser.add_argument("--limit", type=int, default=20, help="History size, 1–100")
    parser.add_argument("--timeout", type=float, default=8.0)
    args = parser.parse_args()
    if not 1 <= args.limit <= MAX_HISTORY:
        parser.error("--limit must be in [1, 100]")
    if args.history:
        try:
            reports = recent_runs(args.store or Path("qa-runs.db"), args.limit)
        except Exception:
            print("QA archive read failed", file=sys.stderr)
            return 3
        print(json.dumps({"schema_version": 1, "runs": reports}, ensure_ascii=False, indent=2))
        return 0
    if not 0 < args.timeout <= 60:
        parser.error("--timeout must be in (0, 60]")
    try:
        config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
        report = asyncio.run(execute(config, args.timeout))
    except Exception:
        # Do not echo config paths, RPC URLs, credentials or remote error bodies.
        report = {"schema_version": 1, "scenario": "rpc-smoke-v1", "run_id": str(uuid4()),
                  "started_at": datetime.now(UTC).isoformat(), "steps": [],
                  "status": "blocked", "reason": "invalid_config_or_transport"}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.store is not None:
        try:
            save_run(args.store, report)
        except Exception:
            print("QA archive write failed; report is available on stdout", file=sys.stderr)
            return 3
    return {"pass": 0, "fail": 1, "inconclusive": 2, "blocked": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
