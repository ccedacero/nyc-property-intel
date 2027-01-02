# NY DOS tool — billing / usage-cap prep spec

**Date:** 2027-01-01
**Author:** Cristian Cedacero (research pass)
**Status:** Implementation-ready spec. Phase 2 writes the tool; **Phase 3** wires the cap using this doc.
**Scope:** Map exactly how `analyze_property` is metered today, then specify the smallest change set to meter a *new* paid tool `get_nys_dos_entity` (to live in `src/nyc_property_intel/tools/nys_dos.py`) the same way.

> All `file:line` references verified against the working tree at commit `601fd25` (branch `feat/nydos-entity`). `nys_dos.py` does **not** exist yet; the tool files today are the 18 modules in `src/nyc_property_intel/tools/` (lookup, analysis, issues, …).

---

## 1. How `analyze_property` is metered today (end-to-end)

### 1a. Where the SSE `tool_start` is emitted
The agentic loop `_agentic_stream()` (`src/nyc_property_intel/chat.py:554`) emits a `tool_start` SSE event for **every** tool call immediately before executing it:

- `src/nyc_property_intel/chat.py:675`
  ```python
  yield f"data: {json.dumps({'type': 'tool_start', 'name': block.name})}\n\n"
  ```
  (and a matching `tool_done` at `chat.py:713`). It also tracks `ran_analyze = True` at `chat.py:673-674` for the permalink/report path — that flag is **not** the billing gate.

`_agentic_stream` itself knows nothing about per-user caps. It always runs the tool. The cap is enforced by a wrapper that reads the SSE events flowing out of it.

### 1b. Where `tool_start` is intercepted (the meter)
The interceptor is the closure **`stream_with_analyze_limit()`** defined inside `chat_handler`:

- `src/nyc_property_intel/chat.py:1487` — `async def stream_with_analyze_limit():`
- `chat.py:1509` — `async for chunk in _agentic_stream(anthropic_messages, owner_token_hash=owner_hash):`
- `chat.py:1512` — parses each SSE chunk back into a dict (`json.loads(chunk.removeprefix("data: ").strip())`).
- `chat.py:1516` — the gate condition:
  ```python
  if parsed.get("type") == "tool_start" and parsed.get("name") == "analyze_property":
  ```
  Note the tool name `"analyze_property"` is **hard-coded** here. This is the single most important fact for Phase 3 (see §3/§4).

### 1c. How the cap counter is read
Two counters combine:

1. **Persistent daily count (DB):** `analyze_count_today` is read once, before streaming, for trial tokens only:
   - `chat.py:1501-1503`
     ```python
     analyze_count_today = 0
     if token_info and pool and token_info.plan == "trial":
         analyze_count_today = await _count_analyze_today(pool, token_info.token_hash)
     ```
   - `_count_analyze_today()` at `chat.py:744` runs:
     ```sql
     SELECT COUNT(*) AS cnt FROM mcp_usage_log
     WHERE token_hash = $1
       AND tool_name = 'analyze_property'
       AND called_at >= date_trunc('day', NOW() AT TIME ZONE 'UTC')
     ```
     It **fails open** (returns `0`) on any exception (`chat.py:761-762`). Resets at midnight UTC.

2. **In-request count (memory):** `analyze_calls_this_request` (`chat.py:1489`), incremented at `chat.py:1539` after each allowed analyze `tool_start`.

The gate compares the **sum**: `(analyze_count_today + analyze_calls_this_request) >= settings.chat_analyze_trial_limit` (`chat.py:1517`).

### 1d. Where the counter is stored / incremented
There is **no dedicated "analyze counter" column.** The count is derived by `COUNT(*)` over the `mcp_usage_log` table. It is incremented indirectly: after the stream finishes (normal completion *or* a cap-break), exactly one call is recorded:

- `chat.py:1549-1557` (authenticated path):
  ```python
  if token_info:
      tool_name = "analyze_property" if analyze_calls_this_request else "web_chat"
      asyncio.create_task(
          auth.record_call(token_info.token_hash, tool_name, 0, 200, ...)
      )
  ```
- `TokenAuth.record_call()` (`src/nyc_property_intel/auth.py:271`) writes **two tables in one transaction**:
  - `mcp_daily_usage` — `call_count` upsert `+1` (`auth.py:296-304`). This is the *overall daily query* counter read by `check_rate_limit`.
  - `mcp_usage_log` — one row with `tool_name` (`auth.py:305-319`). This is what `_count_analyze_today` later counts.

So the analyze sub-cap is backed by **row-counting `mcp_usage_log`** (rows where `tool_name='analyze_property'`), while the overall daily-query cap is backed by the **`mcp_daily_usage.call_count`** integer. Both key on `token_hash` and reset at midnight UTC / `CURRENT_DATE`.

Storage summary:

| Cap | Backing store | Column / derivation | Reset |
|---|---|---|---|
| Overall daily queries (authenticated) | `mcp_daily_usage` | `call_count` (integer, +1/request) | `CURRENT_DATE` |
| `analyze_property` sub-cap (trial) | `mcp_usage_log` | `COUNT(*)` where `tool_name='analyze_property'` | midnight UTC |
| Anon free queries | `anon_chat_queries` + signed cookie `nyprop_sess` | `COUNT(*)` by `ip_hash` over 24h | rolling 24h |
| Anon one-free-DD | `anon_chat_queries` | `COUNT(*) FILTER (WHERE ran_analyze)` by `ip_hash` | rolling 24h |

### 1e. What happens when the analyze cap is hit (error shape)
Because the HTTP response is already a `200 text/event-stream` by the time a `tool_start` is seen, the cap is **not** a JSON error with a status code. It is surfaced **inside the SSE stream** as a text message + `done`, then `break` (not `return`, so the post-stream recording still runs):

- **Trial over sub-cap** (`chat.py:1517-1530`):
  ```python
  yield f"data: {json.dumps({'type': 'text_delta', 'text':
      '\n\n*You have used all {limit} full analysis reports for today. '
      'Your limit resets at midnight UTC.*'})}\n\n"
  yield f"data: {json.dumps({'type': 'done'})}\n\n"
  break
  ```
- **Anon second full-DD** (`chat.py:1531-1538`): a markdown sign-up pitch `text_delta` + `done` + `break`.

For contrast, the *pre-stream* caps **do** return JSON + status codes (these fire before any SSE is opened):
- Authenticated over overall daily limit → `429 {"error": "daily_limit_reached", ...}` (`chat.py:1264-1279`).
- Anon over free-query limit → `402 {"error": "free_limit_reached", ...}` (`chat.py:1299-1307` cookie fast-path, `chat.py:1446-1454` authoritative IP-hash path).
- Anon global hourly/daily caps → `429 {"error": "free_global_limit_reached"}` (`chat.py:1331-1355`, `chat.py:1376-1400`).

**Key architectural point for DOS:** an analyze-style sub-cap is enforced *mid-stream via SSE text*, not via an HTTP error, because the tool name is only known once the model decides to call it.

---

## 2. The exact tier model

### 2a. How identity / tier is determined
- Raw credential is read in `chat_handler` at `chat.py:1251-1252`:
  ```python
  cookie_token = request.cookies.get("nyc_pi_token")           # web (HttpOnly)
  raw_token = cookie_token or (auth_header[7:] if auth_header.startswith("Bearer ") else None)  # CLI/API
  ```
- If a token is present it is validated by `TokenAuth.validate()` (`auth.py:128`), which returns a frozen `TokenInfo` dataclass (`auth.py:84-91`) carrying `.plan`, `.daily_limit`, `.customer_email`, `.verified`. `plan` comes straight from the `mcp_tokens.plan` column (`auth.py:150-175`), cached 60 s (`_CACHE_TTL`, `auth.py:38`).
- No token → the **anonymous** path (`chat.py:1282` onward): identity is the hashed IP (`_hash_ip`, `chat.py:797`) plus the signed `nyprop_sess` cookie (`read_session_cookie`, `chat.py:252`).

### 2b. The plans
`PLAN_LIMITS` (`src/nyc_property_intel/auth.py:40-49`):
```python
PLAN_LIMITS = {"trial": 10, "pro": 500, "team": 2000, "dev": 999999}
```
So the tiers in code are: **anon** (no token), **trial**, **pro**, **team**, **dev** (internal). `team` *is* present.

### 2c. What each tier is allowed for `analyze_property` today

| Tier | Overall query cap (web chat) | `analyze_property` allowance |
|---|---|---|
| **anon** | `chat_free_query_limit` = 3 / 24h (IP-hash) | exactly **1** full-DD per 24h (`anon_analyze_used`, `chat.py:1418`/`1439`/`1531`) |
| **trial** | `chat_daily_query_limit` = 10 / day | sub-cap `chat_analyze_trial_limit` = **5** / day (`chat.py:1517`) |
| **pro** | `chat_daily_query_limit` (see note) | **not sub-capped** — the analyze gate only runs `if token_info.plan == "trial"` (`chat.py:1502`, `1517`); bounded only by the overall daily limit |
| **team** | `chat_daily_query_limit` (see note) | **not sub-capped** (same as pro) |
| **dev** | `chat_daily_query_limit` (see note) | not sub-capped |

> **Quirk worth knowing (not a bug to fix here):** the web-chat overall daily limit is hard-coded to `settings.chat_daily_query_limit` (10) for *every* authenticated token at `chat.py:1264-1266` — it does **not** use `token_info.daily_limit` / `PLAN_LIMITS[plan]`. The per-plan `daily_limit` (500/2000) is applied on the MCP path, not this web-chat path. Phase 3 should mirror the analyze pattern (gate on `plan`), not this overall-limit line, so pro/team stay unlimited on DOS.

---

## 3. Intended NY DOS billing policy (Phase 3)

Target policy for `get_nys_dos_entity`:

| Tier | DOS policy | Mechanism |
|---|---|---|
| **anon** | **blocked** (no DOS lookups at all) | mid-stream SSE block when `not token_info`, mirroring the anon analyze pitch at `chat.py:1531` |
| **trial** | **limited** — small per-day cap | new config knob + DB row-count, mirroring `chat_analyze_trial_limit` |
| **pro / team** (and dev) | **unlimited** | no gate when `plan != "trial"` |

### 3a. Proposed config constant
Add to `src/nyc_property_intel/config.py`, directly after `chat_analyze_trial_limit` (`config.py:108`), following the existing naming and comment style:

```python
# Max get_nys_dos_entity calls/day for trial tokens (sub-cap of the daily
# total, like chat_analyze_trial_limit). Resets at midnight UTC. anon = 0
# (blocked); pro/team are unlimited. A DOS lookup is a cheap indexed local
# DB read (no external paid API) — this cap is PRODUCT TIERING, not cost
# control. See docs/nydos-billing-prep-2027-01.md.
chat_dos_trial_limit: int = 3
```
Name chosen to match the existing `chat_<tool>_trial_limit` pattern (`chat_analyze_trial_limit`). Value `3` is a suggested starting point (tune before launch).

### 3b. Code touch-points

1. **`stream_with_analyze_limit()` interceptor** (`chat.py:1487`) — add a second metered-tool branch (or generalize; see §4). This is the only place the gate logic lives.
2. **Pre-stream count read** (`chat.py:1501-1503`) — add a `dos_count_today` read alongside `analyze_count_today`, for trial only.
3. **Per-period counter function** — `_count_analyze_today` (`chat.py:744`) is hard-coded to `tool_name='analyze_property'`. Generalize it to `_count_tool_today(pool, token_hash, tool_name)` (keep a thin `_count_analyze_today` wrapper for call-site stability, or update both call sites).
4. **Post-stream recording** (`chat.py:1549-1557`) — this is the refactor that actually matters (see §4): today it records a single `tool_name` and bumps `mcp_daily_usage` once. A DOS-only request currently records as `"web_chat"`, so a `mcp_usage_log` row with `tool_name='get_nys_dos_entity'` would **never** be written → the trial DOS cap would never increment across requests. Recording must emit a `mcp_usage_log` row for the DOS tool too.
5. **`config.py`** — add `chat_dos_trial_limit` (§3a).
6. **The tool itself** — `get_nys_dos_entity` in `src/nyc_property_intel/tools/nys_dos.py` (Phase 2) must register with the MCP tool manager like the others so it flows through `_agentic_stream` and emits a `tool_start` with `name="get_nys_dos_entity"`. No billing code lives in the tool.

### 3c. Does `stream_with_analyze_limit` generalize, or need a second interceptor?
**It does NOT need a second interceptor, but it does need a modest refactor — it does not generalize cleanly as-is.** Two hard-coded single-tool assumptions block a drop-in second tool:

- **The gate** (`chat.py:1516`) hard-codes `name == "analyze_property"` and uses single scalars `analyze_count_today` / `analyze_calls_this_request`.
- **The recorder** (`chat.py:1549-1557`) collapses the whole request to *one* `tool_name` and bumps the daily counter *once*. Calling `record_call` a second time for DOS would double-count the overall daily-query budget (since `record_call` bumps `mcp_daily_usage` too, `auth.py:296-304`).

The clean fix keeps the single interceptor loop but (a) drives it from a small table of `{tool_name: (today_count, in_request_count, limit, anon_blocked)}`, and (b) splits "bump daily usage once" from "log each metered tool call", so each metered tool gets its own `mcp_usage_log` row without inflating `mcp_daily_usage`. See §4.

---

## 4. Minimal code skeleton (DRAFT — NOT APPLIED)

> All snippets below are drafts for Phase 3. Nothing here is applied to the tree.

### DRAFT 4a — `config.py` (after line 108)
```python
chat_dos_trial_limit: int = 3   # see §3a for full comment
```

### DRAFT 4b — generalize the per-period counter (`chat.py`, replacing `_count_analyze_today` at line 744)
```python
async def _count_tool_today(pool, token_hash: str, tool_name: str) -> int:
    """Return calls of `tool_name` made today (UTC) for this token."""
    try:
        row = await pool.fetchrow(
            """
            SELECT COUNT(*) AS cnt FROM mcp_usage_log
            WHERE token_hash = $1
              AND tool_name = $2
              AND called_at >= date_trunc('day', NOW() AT TIME ZONE 'UTC')
            """,
            token_hash, tool_name,
        )
        return int(row["cnt"]) if row else 0
    except Exception:
        return 0  # fail open

# keep the old name working for the existing analyze call site:
async def _count_analyze_today(pool, token_hash: str) -> int:
    return await _count_tool_today(pool, token_hash, "analyze_property")
```

### DRAFT 4c — a log-only recorder so a 2nd metered tool can be counted without double-bumping the daily budget
Add to `auth.py` (alongside `record_call` at line 271). This writes *only* the `mcp_usage_log` row, not the `mcp_daily_usage` increment:
```python
async def log_tool_call(self, token_hash: str, tool_name: str) -> None:
    """Fire-and-forget: record one mcp_usage_log row WITHOUT bumping the
    daily counter. Used for secondary metered tools (e.g. get_nys_dos_entity)
    whose own per-day sub-cap is derived by COUNT(*) over mcp_usage_log,
    while the request itself is already counted once by record_call."""
    try:
        pool = await self._get_pool()
        await pool.execute(
            "INSERT INTO mcp_usage_log (token_hash, tool_name, duration_ms, status_code) "
            "VALUES ($1, $2, 0, 200)",
            token_hash, tool_name,
        )
    except Exception as exc:
        logger.warning("Failed to log tool call for %s: %s", token_hash[:16], exc)
```

### DRAFT 4d — extend the interceptor (`chat.py`, inside `stream_with_analyze_limit`, ~lines 1489-1542)
```python
analyze_calls_this_request = 0
dos_calls_this_request = 0            # NEW
...
analyze_count_today = 0
dos_count_today = 0                   # NEW
if token_info and pool and token_info.plan == "trial":
    analyze_count_today = await _count_tool_today(pool, token_info.token_hash, "analyze_property")
    dos_count_today = await _count_tool_today(pool, token_info.token_hash, "get_nys_dos_entity")  # NEW

async for chunk in _agentic_stream(anthropic_messages, owner_token_hash=owner_hash):
    try:
        parsed = json.loads(chunk.removeprefix("data: ").strip())
        if parsed.get("type") == "property_resolved" and captured_bbl is None:
            captured_bbl = parsed.get("bbl"); captured_address = parsed.get("address")

        if parsed.get("type") == "tool_start":
            name = parsed.get("name")

            # ── existing analyze_property gate (unchanged) ──
            if name == "analyze_property":
                ... # lines 1517-1539 as today

            # ── NEW: get_nys_dos_entity gate ──
            elif name == "get_nys_dos_entity":
                # anon = hard blocked
                if not token_info:
                    yield f"data: {json.dumps({'type': 'text_delta', 'text': '\n\n**Owner-entity (NY State DOS) lookups require an account.** Sign up below for free to see who is behind the LLC.'})}\n\n"
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"
                    break
                # trial = per-day sub-cap; pro/team/dev = unlimited
                if token_info.plan == "trial" and (dos_count_today + dos_calls_this_request) >= settings.chat_dos_trial_limit:
                    limit = settings.chat_dos_trial_limit
                    yield f"data: {json.dumps({'type': 'text_delta', 'text': f'\n\n*You have used all {limit} owner-entity lookups for today. Your limit resets at midnight UTC. Upgrade for unlimited lookups.*'})}\n\n"
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"
                    break
                dos_calls_this_request += 1
                # log a usage-log row so tomorrow's COUNT(*) sees it, WITHOUT
                # double-bumping mcp_daily_usage (record_call does that once below)
                if token_info:
                    asyncio.create_task(auth.log_tool_call(token_info.token_hash, "get_nys_dos_entity"))
    except Exception:
        pass
    yield chunk
```

> **Important ordering note:** the existing analyze gate *blocks before the tool runs* but `_agentic_stream` has **already executed the tool** by the time `tool_start`… actually no — `tool_start` is yielded *before* `call_tool` (`chat.py:675` precedes the `await …call_tool` at `chat.py:678`), but the wrapper consumes chunks asynchronously, so the tool may run before the wrapper's `break` takes effect. This is the **same pre-existing behavior** as the analyze cap (the block stops *streaming* to the user, and stops *counting further calls*, rather than preventing the one in-flight execution). Since a DOS lookup is a cheap local DB read (§5), this is acceptable and matches analyze. No new risk introduced.

### DRAFT 4e — recording (`chat.py:1549-1557`) stays essentially as-is
`record_call` still fires once per request and bumps `mcp_daily_usage` once. The DOS `mcp_usage_log` row is written by `log_tool_call` (4c) only when a DOS call is actually allowed. The existing `tool_name = "analyze_property" if analyze_calls_this_request else "web_chat"` line can stay; optionally prefer `"get_nys_dos_entity"` when only DOS ran, but that is cosmetic — the DOS *cap* reads the `log_tool_call` rows, not the `record_call` tool_name.

### Refactor footprint summary
- `config.py`: +1 setting.
- `auth.py`: +1 method (`log_tool_call`).
- `chat.py`: generalize `_count_analyze_today` → `_count_tool_today` (+ thin wrapper), + ~15 lines in the interceptor.
- No schema change (reuses `mcp_usage_log`). No new table, no migration.

---

## 5. Cost note — this cap is product tiering, NOT cost control

A `get_nys_dos_entity` lookup is a **cheap, indexed, local Postgres read** against the `nys_dos_entities` table that the Phase 0/1 commits built and backfill from `data.ny.gov`:

- `16f2d74 feat(nydos): Phase 0 — shared entity-name normalizer + Socrata domain field`
- `e30b972 feat(nydos): Phase 1 — schema + data.ny.gov ingestion for nys_dos_entities`
- `601fd25 fix(sync): keyset-paginate NY DOS backfill on dos_id`

The data is ingested into our own DB on a sync job; a user-facing lookup hits **no external paid API** and incurs **no per-call Anthropic/third-party COGS** beyond the normal indexed query. This is fundamentally unlike `analyze_property`, which fans out into many sub-queries + LLM tokens (~$0.32/full report per the cost comments in `chat.py:63-101`).

**Therefore the NY DOS cap exists purely to create a paid-tier value ladder (product tiering / monetization), not to bound infrastructure cost.** Sizing of `chat_dos_trial_limit` should be driven by "what makes the upgrade compelling," not by spend — there is effectively no marginal cost to a DOS lookup.

---

## Appendix — verified reference index

| Fact | Location |
|---|---|
| `tool_start` SSE emitted per tool | `chat.py:675` |
| `_agentic_stream` definition | `chat.py:554` |
| `stream_with_analyze_limit` (the interceptor) | `chat.py:1487` |
| SSE chunk re-parse | `chat.py:1512` |
| Hard-coded `analyze_property` gate | `chat.py:1516-1517` |
| Trial sub-cap compare | `chat.py:1517` |
| Anon one-DD block | `chat.py:1531` |
| `_count_analyze_today` (COUNT over mcp_usage_log) | `chat.py:744` |
| Pre-stream trial count read | `chat.py:1501-1503` |
| Post-stream `record_call` (single tool_name) | `chat.py:1549-1557` |
| Overall daily limit (hard-coded to chat_daily_query_limit) | `chat.py:1264-1266` |
| Pre-stream 429 `daily_limit_reached` | `chat.py:1267-1279` |
| Anon 402 `free_limit_reached` | `chat.py:1299-1307`, `1446-1454` |
| `TokenAuth.validate` → `TokenInfo.plan` | `auth.py:128`, `150-175` |
| `TokenInfo` dataclass | `auth.py:84-91` |
| `PLAN_LIMITS` | `auth.py:40-49` |
| `record_call` (writes mcp_daily_usage + mcp_usage_log) | `auth.py:271`, `296-319` |
| `check_rate_limit` (reads mcp_daily_usage.call_count) | `auth.py:233` |
| `chat_analyze_trial_limit = 5` | `config.py:108` |
| `chat_daily_query_limit = 10` | `config.py:104` |
| `chat_free_query_limit = 3` | `config.py:101` |
| Token read (cookie / Bearer) | `chat.py:1251-1252` |

---
🤖 Generated with [Claude Code](https://claude.com/claude-code)
