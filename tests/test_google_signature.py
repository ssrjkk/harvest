"""Real RSA signatures and offline Google JWKS transport fixtures."""

import asyncio
import json
import time
from unittest.mock import MagicMock, patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from portal import auth


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def encoded_int(value):
    return auth._b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def fixtures(private, **header_changes):
    pub = private.public_key().public_numbers()
    key = {"kid": "fixture", "alg": "RS256", "use": "sig", "kty": "RSA",
           "n": encoded_int(pub.n), "e": encoded_int(pub.e)}
    header = {"alg": "RS256", "kid": "fixture"} | header_changes
    body = auth._b64url(json.dumps(header).encode()) + "." + auth._b64url(b'{"sub":"fixture"}')
    sig = private.sign(body.encode(), padding.PKCS1v15(), hashes.SHA256())
    return body + "." + auth._b64url(sig), {"keys": [key]}


def test_real_rsa_signature_and_tampering(signing_key):
    token, jwks = fixtures(signing_key)
    assert auth._verify_google_signature(token, jwks)
    h, _, s = token.split(".")
    assert not auth._verify_google_signature(h + ".e30." + s, jwks)
    assert not auth._verify_google_signature(h + ".e30.A", jwks)
    assert not auth._verify_google_signature("a" * (auth._MAX_ID_TOKEN_BYTES + 1), jwks)
    assert not auth._verify_google_signature(token + "=", jwks)


@pytest.mark.parametrize("changes", [
    {"alg": "none"}, {"alg": "HS256"}, {"kid": ""}, {"kid": 7},
    {"kid": "unknown"}, {"crit": ["unknown"]}, {"b64": False},
])
def test_header_policy(signing_key, changes):
    token, jwks = fixtures(signing_key, **changes)
    assert not auth._verify_google_signature(token, jwks)


def test_bad_keysets(signing_key):
    token, jwks = fixtures(signing_key)
    key = jwks["keys"][0]
    for bad in (None, [], {"keys": {}}, {"keys": []}, {"keys": [key, key]},
                {"keys": [None, key | {"use": "enc"}]},
                {"keys": [key | {"alg": "HS256"}]},
                {"keys": [key | {"n": "AQ"}]},
                {"keys": [key | {"e": "Aw"}]},
                {"keys": [key | {"n": "invalid!"}]}):
        assert not auth._verify_google_signature(token, bad)
    assert auth._verify_google_signature(token, {"keys": [None, key]})


class Response:
    def __init__(self, data, status=200, headers=None):
        self.headers = headers or {}
        self.data = data
        self.status = status
        self.content = self

    async def json(self):
        return json.loads(self.data)

    async def iter_chunked(self, size):
        for pos in range(0, len(self.data), size):
            yield self.data[pos:pos + size]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def verify_with_response(token, response):
    session = MagicMock()
    session.__aenter__.return_value = session
    session.get.return_value = response
    with patch.object(auth.aiohttp, "ClientSession", return_value=session):
        valid = asyncio.run(auth._google_signature_valid(token, 20))
    session.get.assert_called_once_with(auth._GOOGLE_JWKS_URL, allow_redirects=False)
    return valid


def test_pinned_jwks_success_and_failure(signing_key):
    token, jwks = fixtures(signing_key)
    assert verify_with_response(token, Response(json.dumps(jwks).encode()))
    assert not verify_with_response(token, Response(b"", 302))
    assert not verify_with_response(token, Response(b"x" * (auth._MAX_JWKS_BYTES + 1)))
    assert not verify_with_response(token, Response(b"invalid JSON"))


def test_noncanonical_base64_is_rejected():
    # Both spellings decode to the same byte, but only Zg is canonical.
    assert auth._strict_b64url("Zg") == b"f"
    with pytest.raises(ValueError, match="Non-canonical"):
        auth._strict_b64url("Zh")


def test_google_exchange_end_to_end_requires_signature_and_claims(signing_key):
    token, jwks = fixtures(signing_key)
    header = token.split(".")[0]
    claims = {"aud": "client", "iss": "https://accounts.google.com", "sub": "fixture",
              "email": "USER@example.test", "email_verified": True,
              "exp": int(time.time()) + 300, "nonce": "nonce"}
    body = header + "." + auth._b64url(json.dumps(claims).encode())
    signed = body + "." + auth._b64url(signing_key.sign(body.encode(), padding.PKCS1v15(), hashes.SHA256()))
    forged_body = header + "." + auth._b64url(json.dumps(claims | {"email": "other@example.test"}).encode())
    forged = forged_body + "." + signed.split(".")[2]

    def exchange(id_token, nonce="nonce"):
        session = MagicMock()
        session.__aenter__.return_value = session
        session.post.return_value = Response(json.dumps({"id_token": id_token}).encode())
        session.get.return_value = Response(json.dumps(jwks).encode())
        with patch.object(auth.aiohttp, "ClientSession", return_value=session):
            result = asyncio.run(auth.google_exchange("code", "client", "secret", "https://local.test/cb", nonce=nonce))
        assert session.post.call_args.kwargs["allow_redirects"] is False
        return result, session

    profile, session = exchange(signed)
    assert profile == {"email": "user@example.test", "name": "", "sub": "fixture"}
    session.get.assert_called_once_with(auth._GOOGLE_JWKS_URL, allow_redirects=False)
    assert exchange(forged)[0] is None
    result, session = exchange(signed, nonce="other")
    assert result is None
    session.get.assert_not_called()


@pytest.mark.parametrize(("headers", "ttl"), [
    ({}, 0),
    ({"Cache-Control": "public, max-age=1000"}, 300),
    ({"Cache-Control": "max-age=120", "Age": "20"}, 100),
    ({"Cache-Control": "max-age=10", "Age": "20"}, 0),
    ({"Cache-Control": "max-age=120, no-store"}, 0),
    ({"Cache-Control": "max-age=120, no-cache"}, 0),
    ({"Cache-Control": "max-age=120,max-age=60"}, 0),
    ({"Cache-Control": "max-age=bad"}, 0),
    ({"Cache-Control": "max-age=120", "Age": "bad"}, 0),
])
def test_jwks_cache_freshness(headers, ttl):
    assert auth._jwks_ttl(headers) == ttl


def test_cache_coalesces_fetches_and_refuses_expired_keys(signing_key):
    token, jwks = fixtures(signing_key)
    unknown, _ = fixtures(signing_key, kid="rotated")
    session = MagicMock()
    session.__aenter__.return_value = session
    session.get.side_effect = [
        Response(json.dumps(jwks).encode(), headers={"Cache-Control": "max-age=120"}),
        Response(b"", 503),
    ]

    async def scenario():
        results = await asyncio.gather(*(auth._google_signature_valid(token, 1) for _ in range(5)))
        assert results == [True] * 5
        assert session.get.call_count == 1
        assert not await auth._google_signature_valid(unknown, 1)
        assert session.get.call_count == 1
        auth._google_cache.expires = 0
        assert not await auth._google_signature_valid(token, 1)
        assert session.get.call_count == 2
        assert auth._google_cache.keys is None

    with patch.object(auth.aiohttp, "ClientSession", return_value=session):
        asyncio.run(scenario())


def test_no_store_and_bad_signatures_never_populate_cache(signing_key):
    token, jwks = fixtures(signing_key)
    forged = token.rsplit(".", 1)[0] + ".AA"
    session = MagicMock()
    session.__aenter__.return_value = session
    session.get.side_effect = [
        Response(json.dumps(jwks).encode(), headers={"Cache-Control": "max-age=120"}),
        Response(json.dumps(jwks).encode(), headers={"Cache-Control": "no-store, max-age=120"}),
        Response(json.dumps(jwks).encode(), headers={"Cache-Control": "max-age=120"}),
    ]

    async def scenario():
        assert not await auth._google_signature_valid(forged, 1)
        assert auth._google_cache.keys is None
        assert await auth._google_signature_valid(token, 1)
        assert auth._google_cache.keys is None
        assert await auth._google_signature_valid(token, 1)
        assert session.get.call_count == 3

    with patch.object(auth.aiohttp, "ClientSession", return_value=session):
        asyncio.run(scenario())
