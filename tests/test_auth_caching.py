"""Guards for per-request token-verification caching and real token checks.

An authenticated request calls get_current_user twice by design: SlowAPI's
key function needs the user id to pick a rate-limit bucket, and the endpoint
declares Depends(get_current_user). Both did full RSA signature verification
independently. The result is now memoized on request.state.

The memo must be per-request — a cache that outlived the request would mean
one verified token authenticating a later, unrelated caller.
"""
import time
import types

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

import fetch_api.auth as auth


class _FakeState:
    pass


class _FakeRequest:
    """Minimal stand-in for starlette Request: headers dict + .state."""

    def __init__(self, token="tok"):
        self.headers = {"Authorization": f"Bearer {token}"}
        self.state = _FakeState()


@pytest.fixture
def stub_verification(monkeypatch):
    """Count how many times the signature path actually runs."""
    calls = {"verify": 0}

    def _decode(token):
        calls["verify"] += 1
        return {"sub": "user_abc"}

    monkeypatch.setattr(auth, "_decode_token", _decode)
    return calls


# ─────────────────────────────────────────────────────────────
# Per-request memoization
# ─────────────────────────────────────────────────────────────

def test_second_call_on_same_request_does_not_reverify(stub_verification):
    request = _FakeRequest()

    first = auth.get_current_user(request)
    second = auth.get_current_user(request)

    assert first == second == "user_abc"
    assert stub_verification["verify"] == 1, (
        "token was verified twice for one request — memoization is not working"
    )


def test_each_request_verifies_independently(stub_verification):
    """The memo must NOT leak across requests."""

    auth.get_current_user(_FakeRequest())
    auth.get_current_user(_FakeRequest())

    assert stub_verification["verify"] == 2


def test_memo_is_read_from_request_state(stub_verification):
    """A pre-populated state short-circuits verification entirely."""
    request = _FakeRequest()
    request.state.user_id = "already_known"

    assert auth.get_current_user(request) == "already_known"
    assert stub_verification["verify"] == 0


def test_missing_bearer_header_still_rejected(monkeypatch):
    """Memoization must not weaken the unauthenticated path."""
    request = _FakeRequest()
    request.headers = {}

    with pytest.raises(HTTPException) as exc:
        auth.get_current_user(request)
    assert exc.value.status_code == 401


# ─────────────────────────────────────────────────────────────
# Token verification, with a real key pair
# ─────────────────────────────────────────────────────────────

ISSUER = "https://project.test/auth/v1"


@pytest.fixture
def make_token(monkeypatch):
    """Sign tokens like Supabase does, and serve the matching public key."""
    key = ec.generate_private_key(ec.SECP256R1())
    signing_key = types.SimpleNamespace(key=key.public_key())
    client = types.SimpleNamespace(get_signing_key_from_jwt=lambda token: signing_key)
    monkeypatch.setattr(auth, "_get_jwks_client", lambda: client)
    monkeypatch.setattr(auth.settings, "supabase_url", "https://project.test")
    monkeypatch.setattr(auth.settings, "supabase_jwt_secret", None)

    def _make(signed_with=key, **claims):
        payload = {"sub": "user_abc", "aud": "authenticated", "iss": ISSUER,
                   "exp": time.time() + 60, **claims}
        return jwt.encode(payload, signed_with, algorithm="ES256")
    return _make


def test_valid_token_gives_the_user_id(make_token):
    assert auth.get_current_user(_FakeRequest(make_token())) == "user_abc"


@pytest.mark.parametrize("claims", [
    {"exp": 1},                                     # expired
    {"iss": "https://other-project.test/auth/v1"},  # another Supabase project
    {"aud": "anon"},
    {"signed_with": ec.generate_private_key(ec.SECP256R1())},  # forged
])
def test_bad_tokens_are_rejected(make_token, claims):
    with pytest.raises(HTTPException) as exc:
        auth.get_current_user(_FakeRequest(make_token(**claims)))
    assert exc.value.status_code == 401
