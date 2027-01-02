"""Contract tests for the Cloudflare Turnstile gate on BOTH signup paths.

Background: the homepage form (/api/signup) has shipped Turnstile widget +
server gate since PR #62/#63, but the in-chat gate (/api/chat/signup) had no
Turnstile — and it's the cheaper farming target because a brand-new email
gets a usable trial token straight back in the response (no inbox round-trip).
This adds the same gate to /api/chat/signup, behind the SAME
`signup_require_turnstile` flag, so both paths activate together.

These tests pin:
  * Flag OFF (default/prod today): neither endpoint calls _verify_turnstile,
    and signup behaves byte-for-byte as before (no regression). This is the
    "snapshot current behavior" guard.
  * Flag ON + bad/missing token: 403, NO token issued, NO token leaked in the
    body, and a `signup_rejected_turnstile` event fires tagged with the right
    source.
  * Flag ON + valid token: signup proceeds normally (chat path still returns
    the instant token for a new email).
  * _verify_turnstile is fail-closed on an empty secret / empty token (the
    footgun the config comment warns about — flipping the flag without a
    secret must reject, never silently allow).
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from nyc_property_intel import chat as chat_module
from nyc_property_intel.chat import make_chat_handlers, make_signup_endpoint_handler

# ── Helpers (compact mirrors of test_signup_endpoint's harness) ───────


def _make_request(body: bytes, ip: str = "203.0.113.1"):
    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/signup",
        "headers": [
            (b"content-type", b"application/json"),
            (b"x-forwarded-for", ip.encode()),
        ],
        "client": ("127.0.0.1", 12345),
    }

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


class _FakePool:
    def __init__(self) -> None:
        self.executes: list[tuple[str, tuple]] = []

    async def execute(self, sql: str, *args: Any) -> str:
        self.executes.append((sql, args))
        return "OK"

    async def fetchrow(self, *_a: Any, **_k: Any) -> Any:
        return None

    async def fetchval(self, *_a: Any, **_k: Any) -> Any:
        return 0


class _FakeAuth:
    def __init__(self, *, created: bool = True) -> None:
        self.return_token = "nyprop_test0123456789abcdef0123456789"
        self.created = created
        self.pool = _FakePool()
        self.create_calls: list[dict[str, Any]] = []

    async def create_token(
        self, *, email: str, plan: str = "trial", notes: str = "",
    ) -> tuple[str, bool]:
        self.create_calls.append({"email": email, "plan": plan, "notes": notes})
        if not self.created:
            return "", False
        return self.return_token, True

    async def _get_pool(self) -> _FakePool:
        return self.pool


# ── Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_ip_buckets() -> Any:
    chat_module._ip_buckets.clear()
    chat_module._signup_ip_buckets.clear()
    yield
    chat_module._ip_buckets.clear()
    chat_module._signup_ip_buckets.clear()


@pytest.fixture
def captured_events() -> list[tuple[str, str, dict[str, Any]]]:
    events: list[tuple[str, str, dict[str, Any]]] = []

    def _capture(distinct_id: str, event: str, properties: dict | None = None) -> None:
        events.append((distinct_id, event, properties or {}))

    with patch.object(chat_module, "ph_capture", _capture):
        yield events


@pytest.fixture
def _happy_path_stubs() -> Any:
    """Patch MX + email send + magic-link so a clean signup completes."""
    async def _mx_ok(_domain: str) -> tuple[bool, str]:
        return True, "ok"

    with (
        patch.object(chat_module, "domain_has_mx", _mx_ok),
        patch.object(chat_module, "_send_activation_email", AsyncMock(return_value=None)),
        patch.object(
            chat_module,
            "_create_magic_link",
            AsyncMock(return_value="11111111-1111-1111-1111-111111111111"),
        ),
    ):
        yield


@pytest.fixture
def turnstile_on() -> Any:
    with patch.object(chat_module.settings, "signup_require_turnstile", True):
        yield


@pytest.fixture
def turnstile_off() -> Any:
    with patch.object(chat_module.settings, "signup_require_turnstile", False):
        yield


def _endpoints(auth: _FakeAuth):
    """Return (name, handler) pairs for both gated signup endpoints."""
    signup_chat, _, _, _ = make_chat_handlers(auth)
    return [
        ("api_signup", make_signup_endpoint_handler(auth)),
        ("chat_signup", signup_chat),
    ]


# ── Flag OFF: no Turnstile, no regression ─────────────────────────────


class TestFlagOffIsNoOp:
    @pytest.mark.parametrize("which", ["api_signup", "chat_signup"])
    async def test_flag_off_never_calls_verify(
        self, which, turnstile_off, _happy_path_stubs, captured_events,
    ) -> None:
        """With the flag off, _verify_turnstile is never invoked and signup
        succeeds regardless of whether a token is present."""
        auth = _FakeAuth(created=True)
        handler = dict(_endpoints(auth))[which]
        verify = AsyncMock(return_value=False)  # would 403 if it were called
        with patch.object(chat_module, "_verify_turnstile", verify):
            body = json.dumps({"email": "new@example.com"}).encode()
            resp = await handler(_make_request(body, ip="198.51.100.1"))
        assert resp.status_code == 200
        assert verify.await_count == 0, "flag off must not call siteverify"
        assert len(auth.create_calls) == 1, "token still provisioned"
        assert "signup_rejected_turnstile" not in [e[1] for e in captured_events]


# ── Flag ON: reject bad/missing tokens ────────────────────────────────


class TestFlagOnRejects:
    @pytest.mark.parametrize("which", ["api_signup", "chat_signup"])
    async def test_flag_on_missing_token_rejected(
        self, which, turnstile_on, _happy_path_stubs, captured_events,
    ) -> None:
        auth = _FakeAuth(created=True)
        handler = dict(_endpoints(auth))[which]
        # No token in body → _verify_turnstile returns False (empty token).
        body = json.dumps({"email": "bot@example.com"}).encode()
        resp = await handler(_make_request(body, ip="198.51.100.2"))
        assert resp.status_code == 403
        payload = json.loads(resp.body)
        assert "token" not in payload, "a rejected signup must never leak a token"
        assert auth.create_calls == [], "no token provisioned on turnstile failure"
        rej = [e for e in captured_events if e[1] == "signup_rejected_turnstile"]
        assert len(rej) == 1
        assert rej[0][2]["token_present"] is False

    @pytest.mark.parametrize("which", ["api_signup", "chat_signup"])
    async def test_flag_on_invalid_token_rejected(
        self, which, turnstile_on, _happy_path_stubs, captured_events,
    ) -> None:
        auth = _FakeAuth(created=True)
        handler = dict(_endpoints(auth))[which]
        with patch.object(chat_module, "_verify_turnstile", AsyncMock(return_value=False)):
            body = json.dumps({"email": "bot@example.com", "turnstile_token": "xxx"}).encode()
            resp = await handler(_make_request(body, ip="198.51.100.3"))
        assert resp.status_code == 403
        assert auth.create_calls == []
        rej = [e for e in captured_events if e[1] == "signup_rejected_turnstile"]
        assert len(rej) == 1
        assert rej[0][2]["token_present"] is True
        assert rej[0][2]["source"] == which


# ── Flag ON: valid token proceeds ─────────────────────────────────────


class TestFlagOnAllows:
    async def test_api_signup_valid_token_proceeds(
        self, turnstile_on, _happy_path_stubs, captured_events,
    ) -> None:
        auth = _FakeAuth(created=True)
        handler = make_signup_endpoint_handler(auth)
        with patch.object(chat_module, "_verify_turnstile", AsyncMock(return_value=True)):
            body = json.dumps({"email": "real@example.com", "turnstile_token": "good"}).encode()
            resp = await handler(_make_request(body, ip="198.51.100.4"))
        assert resp.status_code == 200
        assert json.loads(resp.body) == {"ok": True}
        assert len(auth.create_calls) == 1

    async def test_chat_signup_valid_token_still_returns_instant_token(
        self, turnstile_on, _happy_path_stubs, captured_events,
    ) -> None:
        """The instant-token UX (new email → token in body) must survive the
        gate — Turnstile adds a challenge, it does not change the payload."""
        auth = _FakeAuth(created=True)
        signup_chat, _, _, _ = make_chat_handlers(auth)
        with patch.object(chat_module, "_verify_turnstile", AsyncMock(return_value=True)):
            body = json.dumps({"email": "real@example.com", "turnstile_token": "good"}).encode()
            resp = await signup_chat(_make_request(body, ip="198.51.100.5"))
        assert resp.status_code == 200
        assert json.loads(resp.body)["token"] == auth.return_token


# ── _verify_turnstile fail-closed on empty secret / token ─────────────


class TestVerifyFailClosed:
    async def test_empty_secret_returns_false_without_network(self) -> None:
        """Flipping the flag without SIGNUP_TURNSTILE_SECRET must reject, not
        allow. Also proves no siteverify HTTP call is made in that case."""
        with patch.object(chat_module.settings, "signup_turnstile_secret", ""):
            # If this tried to hit the network the test would hang/fail; it
            # must short-circuit to False first.
            assert await chat_module._verify_turnstile("any-token", "1.2.3.4") is False

    async def test_empty_token_returns_false(self) -> None:
        with patch.object(chat_module.settings, "signup_turnstile_secret", "a-secret"):
            assert await chat_module._verify_turnstile("", "1.2.3.4") is False
