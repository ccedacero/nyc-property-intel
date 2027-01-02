"""Per-customer token authentication, rate limiting, and usage logging.

Design:
- Tokens are "nyprop_" + 32 random hex chars (128 bits of entropy).
- Only the SHA-256 hash of each token is stored in the database.
  The plaintext token is shown to the customer once and never persisted.
- An in-memory TTL cache (60 s) avoids a DB round-trip on every request.
  Revocation takes effect within one cache TTL window (~60 s).
- Rate limiting uses a per-token daily counter in mcp_daily_usage.
  The check is read-before-write (slight over-limit possible under
  concurrent load at the limit boundary — acceptable for MVP).
- Usage logging is fire-and-forget (asyncio.create_task) so it does
  not add latency to tool responses. Log failures are swallowed with
  a warning.

Database tables (created by `scripts/manage_tokens.py migrate`):
  mcp_tokens        — one row per issued token
  mcp_daily_usage   — daily call counter per token (for rate limiting)
  mcp_usage_log     — detailed call log (for analytics / billing)
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import time
from dataclasses import dataclass

import asyncpg

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────

TOKEN_PREFIX = "nyprop_"
_CACHE_TTL = 60.0  # seconds before re-validating against DB

PLAN_LIMITS: dict[str, int] = {
    # Trial: 6 queries/day total (chat + MCP path). Of those 6, at most 2
    # may be analyze_property calls — that sub-cap is enforced separately
    # in chat.py via settings.chat_analyze_trial_limit. Both reset at
    # midnight UTC (mcp_daily_usage is keyed on CURRENT_DATE).
    # MUST equal settings.chat_daily_query_limit (test_trial_limits pins this).
    "trial": 6,
    "pro": 500,
    "team": 2000,
    "dev": 999999,
}

TRIAL_DAYS = 30


# ── Email normalization ───────────────────────────────────────────────

def normalize_email(email: str) -> str:
    """Return a canonical email for deduplication (never used for sending).

    Strips + aliases universally. For Gmail / Googlemail also strips dots
    and normalises googlemail.com → gmail.com (same inbox pool).
    """
    local, _, domain = email.lower().strip().partition("@")
    local = local.split("+")[0]
    if domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


# ── Token generation ──────────────────────────────────────────────────

def generate_token() -> str:
    """Generate a new customer token: nyprop_ + 32 random hex chars."""
    return TOKEN_PREFIX + secrets.token_hex(16)


def hash_token(token: str) -> str:
    """Return the SHA-256 hex digest of a token."""
    return hashlib.sha256(token.encode()).hexdigest()


# ── Data model ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class TokenInfo:
    token_hash: str
    token_prefix: str       # e.g. "nyprop_a1b2c3..." — for display only
    customer_email: str
    plan: str
    daily_limit: int
    verified: bool = True   # False until the email is proven via magic link


# ── Core auth class ───────────────────────────────────────────────────

class TokenAuth:
    """Validates customer tokens, enforces rate limits, logs usage.

    Maintains its own asyncpg pool (min=1, max=3) separate from the
    main data pool so auth queries don't compete with tool queries.
    """

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._pool: asyncpg.Pool | None = None
        # {token_hash: (TokenInfo, cached_at_monotonic)}
        self._cache: dict[str, tuple[TokenInfo, float]] = {}

    # ── Pool management ───────────────────────────────────────────────

    async def _get_pool(self) -> asyncpg.Pool:
        if self._pool is None or self._pool._closed:
            self._pool = await asyncpg.create_pool(
                self._database_url,
                min_size=1,
                max_size=3,
                command_timeout=5,
            )
        return self._pool

    async def close(self) -> None:
        if self._pool and not self._pool._closed:
            await self._pool.close()
            self._pool = None

    # ── Token validation ──────────────────────────────────────────────

    async def validate(self, token: str) -> TokenInfo | None:
        """Return TokenInfo if the token is valid and active, else None.

        Checks the in-memory cache first; falls back to a DB query.
        Invalid / revoked / expired tokens return None.
        """
        if not token.startswith(TOKEN_PREFIX):
            return None  # Fast reject — not our format

        token_hash = hash_token(token)

        # Cache hit?
        cached = self._cache.get(token_hash)
        if cached is not None:
            info, cached_at = cached
            if time.monotonic() - cached_at < _CACHE_TTL:
                return info
            del self._cache[token_hash]

        # DB lookup
        try:
            pool = await self._get_pool()
            row = await pool.fetchrow(
                """
                SELECT token_hash, token_prefix, customer_email, plan, daily_limit,
                       COALESCE(verified, TRUE) AS verified
                FROM mcp_tokens
                WHERE token_hash = $1
                  AND revoked_at IS NULL
                  AND (expires_at IS NULL OR expires_at > NOW())
                """,
                token_hash,
            )
        except Exception as exc:
            logger.error("Auth DB error during token validation: %s", exc)
            return None

        if row is None:
            return None

        info = TokenInfo(
            token_hash=row["token_hash"],
            token_prefix=row["token_prefix"],
            customer_email=row["customer_email"],
            plan=row["plan"],
            daily_limit=row["daily_limit"],
            verified=bool(row["verified"]),
        )
        self._cache[token_hash] = (info, time.monotonic())
        return info

    def invalidate_cache(self, token_hash: str) -> None:
        """Force re-validation on next request (e.g., after revocation)."""
        self._cache.pop(token_hash, None)

    async def create_token(
        self,
        email: str,
        plan: str = "trial",
        notes: str = "",
    ) -> tuple[str, bool]:
        """Provision a new token for a customer email.

        Returns (token_plaintext, True) on success.
        Returns ("", False) if the email already has an active token
        (idempotent — safe to call on duplicate webhook deliveries).
        """
        from datetime import datetime, timedelta, timezone

        email = normalize_email(email)
        pool = await self._get_pool()

        existing = await pool.fetchval(
            "SELECT COUNT(*) FROM mcp_tokens WHERE customer_email = $1 AND revoked_at IS NULL",
            email,
        )
        if existing:
            return "", False

        token = generate_token()
        token_hash = hash_token(token)
        token_prefix = token[:15] + "..."
        daily_limit = PLAN_LIMITS.get(plan, PLAN_LIMITS["trial"])
        expires_at: datetime | None = None
        if plan == "trial":
            expires_at = datetime.now(timezone.utc) + timedelta(days=TRIAL_DAYS)

        # verified=FALSE: this token is issued through a signup path that
        # delivers a magic link; it's only proven to belong to the email once
        # that link is clicked (activate_handler flips it TRUE). Read surfaces
        # keyed on the email (e.g. /api/watch/mine) must gate on verified so an
        # unverified instant token can't read another email's data (M-4).
        await pool.execute(
            """
            INSERT INTO mcp_tokens
                (token_hash, token_prefix, customer_email, plan, daily_limit, expires_at, notes, verified)
            VALUES ($1, $2, $3, $4, $5, $6, $7, FALSE)
            ON CONFLICT (customer_email) WHERE revoked_at IS NULL DO NOTHING
            """,
            token_hash, token_prefix, email, plan, daily_limit, expires_at, notes,
        )
        return token, True

    # ── Rate limiting ─────────────────────────────────────────────────

    async def check_rate_limit(self, token_hash: str, daily_limit: int) -> tuple[bool, int]:
        """Return (allowed, current_count) without modifying the counter.

        A slightly-stale read is acceptable — under concurrent load at
        the exact limit boundary a token may make 1-2 extra calls before
        the limit kicks in. This is fine for MVP.

        On DB errors we fail OPEN (allow the request) so a transient DB
        blip doesn't lock every customer out. The trade-off is that a
        sustained DB outage means every token is effectively unlimited
        until recovery — log loudly with exc_info so the failure surfaces
        in Sentry / log aggregators rather than silently turning into a
        rate-limit bypass.
        """
        try:
            pool = await self._get_pool()
            row = await pool.fetchrow(
                """
                SELECT call_count FROM mcp_daily_usage
                WHERE token_hash = $1 AND date = CURRENT_DATE
                """,
                token_hash,
            )
            count = row["call_count"] if row else 0
            return count < daily_limit, count
        except Exception:
            # exc_info=True so Sentry captures the stack — without this,
            # a DB outage silently disables rate limiting and we'd only
            # notice via downstream cost/usage anomalies.
            logger.error(
                "rate_limit_check_failed_fail_open token_hash=%s",
                token_hash[:16],
                exc_info=True,
            )
            return True, 0  # Fail open — don't block on DB errors

    # ── Usage recording ───────────────────────────────────────────────

    async def record_call(
        self,
        token_hash: str,
        tool_name: str | None,
        duration_ms: int,
        status_code: int,
        query_text: str | None = None,
        bbl: str | None = None,
        address: str | None = None,
    ) -> None:
        """Increment daily counter and write a log row.

        `query_text`/`bbl`/`address` capture WHAT was looked up (migration
        020): the resolved property for the paid/MCP segment and the question
        for signed-in web chat. Pseudonymous (tied to the hashed token only),
        truncated, 24-month retention, disclosed in the Privacy Policy. Used
        to understand the ICP's real intent for monetization decisions.

        Both writes happen in a single transaction.
        Failures are logged as warnings — never raised to the caller.
        """
        try:
            pool = await self._get_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute(
                        """
                        INSERT INTO mcp_daily_usage (token_hash, date, call_count)
                        VALUES ($1, CURRENT_DATE, 1)
                        ON CONFLICT (token_hash, date)
                        DO UPDATE SET call_count = mcp_daily_usage.call_count + 1
                        """,
                        token_hash,
                    )
                    await conn.execute(
                        """
                        INSERT INTO mcp_usage_log
                            (token_hash, tool_name, duration_ms, status_code,
                             query_text, bbl, address)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                        """,
                        token_hash,
                        tool_name,
                        duration_ms,
                        status_code,
                        (query_text or None) and query_text.strip()[:1000],
                        (bbl or None) and str(bbl)[:10],
                        (address or None) and str(address)[:160],
                    )
        except Exception as exc:
            logger.warning("Failed to record usage for %s: %s", token_hash[:16], exc)

    async def log_tool_call(self, token_hash: str, tool_name: str) -> None:
        """Record one mcp_usage_log row WITHOUT bumping the daily counter.

        For a secondary metered tool (e.g. get_nys_dos_entity) whose own
        per-day sub-cap is derived by COUNT(*) over mcp_usage_log: the request
        itself is already counted once by record_call (which bumps
        mcp_daily_usage), so logging the sub-tool here must NOT double-bump the
        overall daily-query budget. Fire-and-forget; never raises.
        """
        try:
            pool = await self._get_pool()
            await pool.execute(
                """
                INSERT INTO mcp_usage_log (token_hash, tool_name, duration_ms, status_code)
                VALUES ($1, $2, 0, 200)
                """,
                token_hash,
                tool_name,
            )
        except Exception as exc:
            logger.warning("Failed to log tool call for %s: %s", token_hash[:16], exc)
