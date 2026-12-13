"""Bounded JSON-RPC transport for operator-controlled read-only QA tools."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

_READ_METHODS = frozenset({"eth_chainId", "eth_blockNumber", "eth_getBlockByNumber", "eth_gasPrice"})


def validate_rpc_url(url: str) -> None:
    if not isinstance(url, str):
        raise ValueError("RPC URL must be text")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.fragment
            or parsed.username is not None or parsed.password is not None):
        raise ValueError("RPC must be HTTPS without embedded credentials or fragments")
    # Accessing port validates malformed or out-of-range explicit ports.
    _ = parsed.port


async def read_rpc(session, url: str, method: str, params: list, *, max_bytes: int, request_id: int = 1):
    """Only read-only methods, no redirects, no remote error text in exceptions."""
    validate_rpc_url(url)
    if method not in _READ_METHODS:
        raise ValueError("RPC method is not approved for read-only QA")
    body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    async with session.post(url, json=body, allow_redirects=False) as response:
        if response.status != 200:
            raise RuntimeError("RPC HTTP failure")
        data = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            data.extend(chunk)
            if len(data) > max_bytes:
                raise RuntimeError("RPC response too large")
        try:
            payload = json.loads(data)
        except (ValueError, UnicodeError):
            raise RuntimeError("Invalid JSON-RPC response") from None
        if (not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0"
                or type(payload.get("id")) is not int or payload["id"] != request_id
                or payload.get("error") is not None or "result" not in payload):
            raise RuntimeError("Invalid JSON-RPC response")
        return payload["result"]
