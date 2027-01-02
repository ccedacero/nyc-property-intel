"""Regression: the get_nys_dos_entity (owner→NY State entity) daily sub-cap
must apply to TRIAL tokens only — never to a paying plan — and anon callers
must be blocked entirely.

Mirrors test_analyze_cap_by_plan.py: drive the real streaming chat handler with
a stubbed agentic stream that emits more get_nys_dos_entity tool_starts than the
trial sub-cap (chat_dos_trial_limit) allows, and assert the cap fires for
`trial` but not for `pro`/`team`. The monetization invariant: DOS is the paid
value ladder — trial gets a taste, paid plans are unlimited.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from starlette.requests import Request

from nyc_property_intel import chat as chat_module
from nyc_property_intel.auth import TokenInfo
from nyc_property_intel.chat import make_chat_handlers
from nyc_property_intel.config import settings

CAP_MESSAGE = "owner-entity (NY State DOS) lookups for today"  # trial block notice


class _FakePool:
    async def execute(self, *_a: Any, **_k: Any) -> str:
        return "OK"

    async def fetchval(self, *_a: Any, **_k: Any) -> Any:
        return 0

    async def fetchrow(self, *_a: Any, **_k: Any) -> Any:
        return None


def _chat_request(token: str | None) -> Request:
    body = json.dumps(
        {"messages": [{"role": "user", "content": "who owns 350 5th ave (the entity)"}]}
    ).encode()
    headers = [(b"content-type", b"application/json")]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    scope = {
        "type": "http", "method": "POST", "path": "/api/chat",
        "headers": headers, "client": ("127.0.0.1", 12345),
    }

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def _auth_for_plan(plan: str) -> MagicMock:
    auth = MagicMock()
    auth.validate = AsyncMock(
        return_value=TokenInfo(
            token_hash="hash",
            token_prefix="nyprop_x...",
            customer_email="buyer@example.com",
            plan=plan,
            daily_limit=500 if plan != "trial" else 10,
        )
    )
    auth.check_rate_limit = AsyncMock(return_value=(True, 0))
    auth._get_pool = AsyncMock(return_value=_FakePool())
    auth.record_call = AsyncMock(return_value=None)
    auth.log_tool_call = AsyncMock(return_value=None)
    return auth


async def _over_cap_dos_starts(_messages: Any, owner_token_hash: Any = None):
    """Stubbed agentic stream: (trial cap + 1) get_nys_dos_entity tool_starts."""
    for _ in range(settings.chat_dos_trial_limit + 1):
        yield f"data: {json.dumps({'type': 'tool_start', 'name': 'get_nys_dos_entity'})}\n\n"
    yield f"data: {json.dumps({'type': 'done'})}\n\n"


async def _run_chat(auth: MagicMock, token: str | None) -> tuple[str, int, int]:
    """Drive the handler; return (stream text, _count_tool_today calls, log_tool_call calls)."""
    _, _, chat_handler, _ = make_chat_handlers(auth)
    chat_module._ip_buckets.clear()
    with patch.object(chat_module, "_get_anthropic_tools", return_value=[]), \
         patch.object(chat_module, "_agentic_stream", _over_cap_dos_starts), \
         patch.object(chat_module, "_count_tool_today", AsyncMock(return_value=0)) as cnt:
        response = await chat_handler(_chat_request(token))
        body = b""
        async for chunk in response.body_iterator:
            body += chunk if isinstance(chunk, bytes) else chunk.encode()
    # call_count (not await_count): log_tool_call is dispatched via
    # asyncio.create_task, so it is *called* synchronously at each allowed DOS
    # start but awaited by the loop only later — call_count is the stable metric.
    return body.decode(), cnt.await_count, auth.log_tool_call.call_count


class TestDosCapIsTrialOnly:
    async def test_trial_token_is_dos_capped(self) -> None:
        text, _, logged = await _run_chat(_auth_for_plan("trial"), "nyprop_xtoken")
        assert CAP_MESSAGE in text, "trial must hit the per-day owner-entity sub-cap"
        # It logged exactly the allowed number of DOS calls, then blocked.
        assert logged == settings.chat_dos_trial_limit

    async def test_pro_token_is_not_dos_capped(self) -> None:
        text, count_calls, _ = await _run_chat(_auth_for_plan("pro"), "nyprop_xtoken")
        assert CAP_MESSAGE not in text, "a paying Pro user must NOT hit the trial DOS sub-cap"
        # The per-day sub-cap count isn't even fetched for a paid plan.
        assert count_calls == 0

    async def test_team_token_is_not_dos_capped(self) -> None:
        text, _, _ = await _run_chat(_auth_for_plan("team"), "nyprop_xtoken")
        assert CAP_MESSAGE not in text
