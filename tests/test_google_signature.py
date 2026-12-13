"""Real RSA signatures and offline Google JWKS transport fixtures."""

import asyncio
import json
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
    def __init__(self, data, status=200):
        self.data = data
        self.status = status
        self.content = self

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
