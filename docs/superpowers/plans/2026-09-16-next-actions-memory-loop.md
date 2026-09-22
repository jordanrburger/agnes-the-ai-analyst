# Next actions ↔ corporate memory loop — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the loop between the web chat's `next_actions` chips and corporate memory: record which suggestions readers take, serve governed follow-ups from memory as a third chip, and mine accepted suggestions into the memory review queue.

**Architecture:** Three thin slices on one branch. Slice 1 adds a server-verified accept event plus an admin read; slice 2 adds a Postgres-only `knowledge_item_follow_ups` table with a serving endpoint keyed on the answer's `sources` refs; slice 3 adds a daily worker job that proposes pending knowledge items from accepted, unedited suggestions. Everything new is Postgres-only under the A3 ratchet and degrades to a typed 501 on DuckDB.

**Tech Stack:** FastAPI, SQLAlchemy 2 + Alembic (Postgres), DuckDB (frozen app-state pair for `usage_events` only), vanilla JS (`chat.js`), Typer CLI, pytest (+ `node` for executable JS pins).

**Spec:** `docs/superpowers/specs/2026-09-16-next-actions-memory-loop-design.md`

## Global Constraints

- New app-state = Postgres-only: new repo `src/repositories/knowledge_follow_ups_pg.py` only, `PG`-only `_REGISTRY` entry, Alembic revision `0123_knowledge_item_follow_ups` + ORM model + `migrations/shipped_revision_ids.txt`; `SCHEMA_VERSION` in `src/db.py` untouched.
- The `usage` repo pair is frozen but maintained: a new method goes on BOTH `src/repositories/usage.py` and `usage_pg.py` with a case in `tests/db_pg/test_usage_contract.py`.
- Every new route: `src/audit_posture.py` entry (`POST …/accept` → `"exempt:noise"`, `GET …/memory` → `"exempt:ui_support"`, `GET /api/admin/telemetry/next-actions` → `"usage.next_actions"` + `src/audit_events.py` CATALOG entry), `tests/db_pg/test_endpoints_smoke.py` coverage, `tests/test_documentation_api_triple_surface.py::_EXEMPT` entry, `docs/api-reference.md` inventory line.
- Constants in code, no new `instance.yaml` key: `TEXT_MAX_CHARS = 200`, `NEXT_ACTIONS_MAX = 3`, `FOLLOW_UPS_MAX = 12`, `WINDOW_DAYS = 90`, `MIN_DISTINCT_USERS = 3`, `MAX_FOLLOW_UPS_PER_ITEM = 5`. The scheduler cadence follows the existing env-override convention (`SCHEDULER_NEXT_ACTION_MINING_INTERVAL`, default 24 h).
- Typed refs use exactly `app/chat/sources.py::VERIFIABLE_KINDS` (`table`, `metric`, `glossary`, `document`) as `kind:value`.
- A chip never sends (`tests/test_chat_next_actions_never_autosend.py` stays green). The reader's own text never leaves the client through this loop: the accept POST carries the chip's text and an `edited` boolean only.
- Mined items are always `status="pending"`, carry no `source_user`, and are never auto-published.
- Vendor-neutral: no customer names anywhere in the repo; GitHub-facing text in English.
- Run per task: `.venv/bin/pytest <the task's test files> -q`; before the push of a slice: `scripts/verify_syncmap.py` and `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`. The `.venv` lives in the main checkout (`/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv`) — call pytest by that absolute path from the worktree.
- Commit after every task; push after every slice (`git push origin zs/suggested-actions-corporate-memory-33a97e`). Draft PR #2575 runs CI on each push.

## File map

| File | Responsibility |
|---|---|
| `src/next_actions.py` (new) | Pure helpers shared by server, worker and CLI: extractor, normaliser, typed-ref grammar, follow-up line grammar and validation. |
| `src/repositories/usage.py`, `usage_pg.py` | `list_server_events` — read back server-emitted events by type and window. |
| `src/repositories/chat_messages_pg.py`, `app/chat/persistence.py` | `assistant_message_for_turn`, `assistant_contents_since`. |
| `app/api/chat.py` | `POST …/next-actions/accept`, `GET …/next-actions/memory`. |
| `app/chat/next_actions_memory.py` (new) | `follow_ups_for_turn` — the serving rule (§2.3 of the spec). |
| `app/services/chat_reach.py` (new) | `queryable_tables`, extracted from `app/web/router.py`. |
| `app/api/admin_usage.py`, `cli/commands/admin_usage.py` | `GET /api/admin/telemetry/next-actions`, `agnes admin usage next-actions`. |
| `src/models/knowledge.py`, `migrations/versions/0123_knowledge_item_follow_ups.py`, `src/repositories/knowledge_follow_ups_pg.py`, `src/repositories/__init__.py` | The follow-ups table and its Postgres-only repo. |
| `app/api/memory.py`, `app/web/templates/admin_corporate_memory.html`, `app/web/templates/memory_domain_detail.html`, `cli/commands/memory_admin.py` | Authoring and display of follow-ups. |
| `app/web/static/js/chat.js`, `app/web/static/css/chat.css` | Accept signal from the composer; the memory chip with its badge. |
| `app/worker/kinds_next_action_mining.py` (new), `app/worker/kinds.py`, `services/scheduler/__main__.py`, `services/corporate_memory/confidence.py` | The mining job, its registration, schedule and confidence base. |
| `docs/api-reference.md`, `docs/observability.md`, `services/corporate_memory/README.md`, `docs/architecture.md`, `changelog.d/next-actions-memory-loop.md`, `app/initial_workspace_default/.claude/skills/agnes-web-guide/references/admin-pages.md` | Documentation. |

---

### Task 1: `src/next_actions.py` — the pure helpers

**Files:**
- Create: `src/next_actions.py`
- Test: `tests/test_next_actions_module.py`

**Interfaces:**
- Produces: `NEXT_ACTIONS_MAX: int = 3`, `TEXT_MAX_CHARS: int = 200`, `FOLLOW_UPS_MAX: int = 12`, `REF_KINDS: frozenset[str]`,
  `extract_next_actions(content: str) -> list[str]`,
  `normalize_suggestion(text: str) -> str`,
  `parse_ref(ref: str) -> tuple[str, str]` (raises `ValueError`),
  `claims_to_refs(claims) -> list[str]` (any iterable of objects with `.kind`/`.ref`),
  `parse_follow_up_line(line: str) -> dict` (`{"text": str, "applies_to": list[str]}`, raises `ValueError`),
  `format_follow_up_line(follow_up: dict) -> str`,
  `validate_follow_ups(items: list) -> list[dict]` (raises `ValueError` with a human message).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_next_actions_module.py
"""Pure helpers behind the next-actions loop (spec 2026-09-16)."""

from __future__ import annotations

import pytest

from src import next_actions as na


def test_extract_mirrors_the_client_extractor():
    # The same table `tests/test_chat_tool_rendering_ui.py` runs against chat.js.
    assert na.extract_next_actions("Done.\n\n```next_actions\n- Break it down by country\n- Chart the trend\n```\n") == [
        "Break it down by country",
        "Chart the trend",
    ]
    assert na.extract_next_actions("Done.") == []
    assert na.extract_next_actions("Done.\n\n```next_actions\n- Break it down") == [], "an unterminated opener is not a block"
    assert na.extract_next_actions("a\n\n```next_actions\n- x\n```\n\nb\n\n```next_actions\n- y\n```\n") == ["x", "y"]
    assert na.extract_next_actions("See:\n\n```sql\nSELECT 1\n```\n\n```next_actions\n- Next\n```\n") == ["Next"]
    assert na.extract_next_actions("t\n\n```next_actions\n- a\n- b\n- c\n- d\n- e\n```\n") == ["a", "b", "c"], "at most 3, like the buttons"
    assert na.extract_next_actions("```NEXT_ACTIONS\n-   spaced  \n```") == ["spaced"], "case-insensitive fence, trimmed lines"


def test_normalize_is_idempotent_and_ignores_case_punctuation_and_width():
    a = na.normalize_suggestion("Break it down by country!")
    assert a == "break it down by country"
    assert na.normalize_suggestion(a) == a
    assert na.normalize_suggestion("  Break   it, down —by country ") == a
    assert na.normalize_suggestion("Ｂreak it down by country") == a, "NFKC folds full-width letters"
    assert na.normalize_suggestion("Tržby podle země") == "tržby podle země", "non-ASCII letters survive"


def test_parse_ref_accepts_the_sources_vocabulary_only():
    assert na.parse_ref("table:fin_revenue") == ("table", "fin_revenue")
    assert na.parse_ref(" metric: revenue/mrr ") == ("metric", "revenue/mrr")
    assert na.parse_ref("document:Q3 Board Review.pdf") == ("document", "Q3 Board Review.pdf")
    for bad in ("fin_revenue", "assumption:x", "table:", ":x", "TABLE:x"):
        with pytest.raises(ValueError):
            na.parse_ref(bad)


def test_claims_to_refs_keeps_verifiable_kinds_in_order_without_duplicates():
    class C:
        def __init__(self, kind, ref):
            self.kind, self.ref = kind, ref

    claims = [C("table", "fin_revenue"), C("assumption", "x"), C("metric", "revenue/mrr"), C("table", "fin_revenue")]
    assert na.claims_to_refs(claims) == ["table:fin_revenue", "metric:revenue/mrr"]


def test_follow_up_line_grammar_round_trips():
    fu = na.parse_follow_up_line("Compare margin by country @ table:fin_revenue, table:fin_margin")
    assert fu == {"text": "Compare margin by country", "applies_to": ["table:fin_revenue", "table:fin_margin"]}
    assert na.format_follow_up_line(fu) == "Compare margin by country @ table:fin_revenue, table:fin_margin"
    assert na.parse_follow_up_line("Just a prompt") == {"text": "Just a prompt", "applies_to": []}
    assert na.format_follow_up_line({"text": "Just a prompt", "applies_to": []}) == "Just a prompt"
    with pytest.raises(ValueError):
        na.parse_follow_up_line("@ table:x")  # no text
    with pytest.raises(ValueError):
        na.parse_follow_up_line("Prompt @ nonsense")  # bad ref


def test_validate_follow_ups_enforces_caps_and_shape():
    ok = na.validate_follow_ups([{"text": " Trend ", "applies_to": ["metric:revenue/mrr"]}])
    assert ok == [{"text": "Trend", "applies_to": ["metric:revenue/mrr"]}]
    with pytest.raises(ValueError, match="max 12"):
        na.validate_follow_ups([{"text": f"q{i}", "applies_to": []} for i in range(13)])
    with pytest.raises(ValueError, match="200"):
        na.validate_follow_ups([{"text": "x" * 201, "applies_to": []}])
    with pytest.raises(ValueError):
        na.validate_follow_ups([{"text": "", "applies_to": []}])
    with pytest.raises(ValueError):
        na.validate_follow_ups([{"text": "ok", "applies_to": ["bogus"]}])
    with pytest.raises(ValueError):
        na.validate_follow_ups(["not a dict"])


def test_ref_kinds_match_the_sources_verifiable_kinds():
    from app.chat.sources import VERIFIABLE_KINDS

    assert na.REF_KINDS == VERIFIABLE_KINDS
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_next_actions_module.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.next_actions'`

- [ ] **Step 3: Write the module**

```python
# src/next_actions.py
"""Pure helpers behind the next-actions ↔ corporate-memory loop.

Design: docs/superpowers/specs/2026-09-16-next-actions-memory-loop-design.md.
Stdlib only, on purpose: the server (accept verification, serving), the
worker (mining) and the CLI (follow-up authoring) all import this, and the
CLI runs on laptops without the server's dependencies.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

#: How many chips the web client draws (``_NEXT_ACTIONS_MAX`` in chat.js).
NEXT_ACTIONS_MAX = 3
#: Longest suggestion the loop stores or serves — chips are ≤ 10 words.
TEXT_MAX_CHARS = 200
#: Most follow-ups one knowledge item may carry (= data packages'
#: ``EXAMPLE_QUESTIONS_MAX_COUNT``).
FOLLOW_UPS_MAX = 12
#: The ``sources`` block's verifiable kinds — asserted equal to
#: ``app.chat.sources.VERIFIABLE_KINDS`` by tests/test_next_actions_module.py.
REF_KINDS = frozenset({"table", "metric", "glossary", "document"})

_OPEN_RE = re.compile(r"```next_actions[ \t]*\r?\n", re.IGNORECASE)
_CLOSE = "```"
_REF_RE = re.compile(r"^(table|metric|glossary|document):(.+)$", re.DOTALL)
_NON_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_UNDERSCORE_RE = re.compile(r"_+")
_WS_RE = re.compile(r"\s+")
#: The authoring line grammar: ``<prompt> @ <ref>, <ref>``. The separator is
#: " @ " with spaces so an e-mail-looking prompt is not split.
_LINE_SEP = " @ "


def extract_next_actions(content: str) -> list[str]:
    """The ``- `` lines of every COMPLETE ```next_actions block, capped at
    :data:`NEXT_ACTIONS_MAX` — the server twin of ``extractNextActions`` in
    chat.js. An unterminated opener is not a block."""
    out: list[str] = []
    text = content or ""
    pos = 0
    while True:
        m = _OPEN_RE.search(text, pos)
        if not m:
            break
        body_start = m.end()
        body_end = text.find(_CLOSE, body_start)
        if body_end == -1:
            break
        for line in text[body_start:body_end].splitlines():
            stripped = line.strip()
            if stripped.startswith("- ") or stripped.startswith("* "):
                item = stripped[2:].strip()
                if item:
                    out.append(item)
        pos = body_end + len(_CLOSE)
    return out[:NEXT_ACTIONS_MAX]


def normalize_suggestion(text: str) -> str:
    """Comparison key for a suggestion: NFKC, casefold, punctuation gone,
    whitespace collapsed. Idempotent."""
    s = unicodedata.normalize("NFKC", text or "").casefold()
    s = _NON_WORD_RE.sub(" ", s)
    s = _UNDERSCORE_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


def parse_ref(ref: str) -> tuple[str, str]:
    """``"table:fin_revenue"`` → ``("table", "fin_revenue")``; ValueError otherwise."""
    m = _REF_RE.match((ref or "").strip())
    if not m or not m.group(2).strip():
        raise ValueError(f"not a typed ref (expected kind:value with kind in {sorted(REF_KINDS)}): {ref!r}")
    return m.group(1), m.group(2).strip()


def format_ref(kind: str, value: str) -> str:
    return f"{kind}:{value}"


def claims_to_refs(claims: Iterable[Any]) -> list[str]:
    """Typed refs of the verifiable claims, in order, deduplicated."""
    out: list[str] = []
    seen: set[str] = set()
    for c in claims:
        kind = getattr(c, "kind", None)
        ref = (getattr(c, "ref", None) or "").strip()
        if kind not in REF_KINDS or not ref:
            continue
        typed = format_ref(kind, ref)
        if typed in seen:
            continue
        seen.add(typed)
        out.append(typed)
    return out


def parse_follow_up_line(line: str) -> dict:
    """``"Compare margin by country @ table:fin_revenue, table:fin_margin"`` →
    ``{"text": ..., "applies_to": [...]}``. No ``@`` part means no refs."""
    raw = (line or "").strip()
    if _LINE_SEP in raw:
        text, refs_part = raw.split(_LINE_SEP, 1)
    elif raw.startswith("@ "):
        text, refs_part = "", raw[2:]
    else:
        text, refs_part = raw, ""
    text = text.strip()
    if not text:
        raise ValueError("a follow-up needs a prompt before the ' @ '")
    applies_to = [format_ref(*parse_ref(part)) for part in refs_part.split(",") if part.strip()]
    return {"text": text, "applies_to": applies_to}


def format_follow_up_line(follow_up: dict) -> str:
    text = str(follow_up.get("text") or "").strip()
    refs = [str(r) for r in (follow_up.get("applies_to") or [])]
    return f"{text}{_LINE_SEP}{', '.join(refs)}" if refs else text


def validate_follow_ups(items: list) -> list[dict]:
    """Normalise an authored/mined list: trimmed text 1–TEXT_MAX_CHARS chars,
    typed refs only, at most FOLLOW_UPS_MAX entries. Raises ValueError with
    a message fit for a 400 or a CLI error."""
    if not isinstance(items, list):
        raise ValueError("follow_ups must be a list")
    if len(items) > FOLLOW_UPS_MAX:
        raise ValueError(f"follow_ups: max {FOLLOW_UPS_MAX} entries")
    out: list[dict] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"follow_ups[{i}]: each entry must be an object with text and applies_to")
        text = str(item.get("text") or "").strip()
        if not text:
            raise ValueError(f"follow_ups[{i}]: text is required")
        if len(text) > TEXT_MAX_CHARS:
            raise ValueError(f"follow_ups[{i}]: text max {TEXT_MAX_CHARS} chars")
        refs_in = item.get("applies_to") or []
        if not isinstance(refs_in, list):
            raise ValueError(f"follow_ups[{i}]: applies_to must be a list")
        applies_to = [format_ref(*parse_ref(str(r))) for r in refs_in]
        out.append({"text": text, "applies_to": applies_to})
    return out
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_next_actions_module.py -q`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add src/next_actions.py tests/test_next_actions_module.py
git commit -m "feat(chat): pure next-actions helpers — extractor, normaliser, typed-ref and follow-up grammar"
```

---

### Task 2: `list_server_events` on the usage repo pair

**Files:**
- Modify: `src/repositories/usage.py` (after `emit_server_event`, ~line 1360)
- Modify: `src/repositories/usage_pg.py` (after `emit_server_event`, ~line 1320)
- Test: `tests/db_pg/test_usage_contract.py` (append one test)

**Interfaces:**
- Produces: `list_server_events(self, event_type: str, since: datetime, *, limit: int = 20000) -> list[dict]` on both repos. Each dict: `{"id": str, "user_id": str | None, "username": str, "occurred_at": datetime, "props": dict}` (`props` decoded from `friction_tags`; `{}` when NULL), ordered by `occurred_at ASC, id ASC`.

- [ ] **Step 1: Write the failing contract test** (append to `tests/db_pg/test_usage_contract.py`; it already parametrises `usage_repo` over both backends)

```python
def test_list_server_events_reads_back_what_emit_wrote(usage_repo):
    repo, _raw, _backend = usage_repo
    since = datetime.now(timezone.utc) - timedelta(minutes=1)
    repo.emit_server_event(event_type="chat.next_action.accept", user_id="u1", username="a@x", props={"turn_id": "t1", "edited": False})
    repo.emit_server_event(event_type="chat.next_action.accept", user_id="u2", username="b@x", props={"turn_id": "t2", "edited": True})
    repo.emit_server_event(event_type="chat.message", user_id="u1", username="a@x", props={"surface": "web"})
    rows = repo.list_server_events("chat.next_action.accept", since)
    assert [r["user_id"] for r in rows] == ["u1", "u2"]
    assert rows[0]["props"] == {"turn_id": "t1", "edited": False}
    assert rows[1]["props"]["edited"] is True
    assert rows[0]["username"] == "a@x"
    assert repo.list_server_events("chat.next_action.accept", datetime.now(timezone.utc) + timedelta(days=1)) == []
    assert len(repo.list_server_events("chat.next_action.accept", since, limit=1)) == 1
```

- [ ] **Step 2: Run it to verify it fails**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/db_pg/test_usage_contract.py -k list_server_events -q`
Expected: FAIL with `AttributeError: ... has no attribute 'list_server_events'` on both backends

- [ ] **Step 3: Implement on both backends**

DuckDB (`src/repositories/usage.py`, right after `emit_server_event`):

```python
    def list_server_events(self, event_type: str, since: datetime, *, limit: int = 20000) -> List[dict]:
        """Server-emitted events of one type since ``since``, oldest first.
        ``props`` is the decoded ``friction_tags`` payload ``emit_server_event``
        wrote (``{}`` when NULL). Mirrors ``UsagePgRepository.list_server_events``."""
        rows = self.conn.execute(
            """SELECT id, user_id, username, occurred_at, friction_tags
               FROM usage_events
               WHERE event_type = ? AND source = 'server' AND occurred_at >= ?
               ORDER BY occurred_at ASC, id ASC LIMIT ?""",
            [event_type, since, limit],
        ).fetchall()
        return [
            {
                "id": r[0],
                "user_id": r[1],
                "username": r[2],
                "occurred_at": r[3],
                "props": _decode_props(r[4]),
            }
            for r in rows
        ]
```

and a module-level helper in the same file (both repos need it; keep one copy per module to match the pair's existing style):

```python
def _decode_props(raw) -> dict:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
```

Postgres (`src/repositories/usage_pg.py`, right after `emit_server_event`):

```python
    def list_server_events(self, event_type: str, since: datetime, *, limit: int = 20000) -> List[dict]:
        """See ``UsageRepository.list_server_events`` (DuckDB)."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT id, user_id, username, occurred_at, friction_tags
                       FROM usage_events
                       WHERE event_type = :event_type AND source = 'server' AND occurred_at >= :since
                       ORDER BY occurred_at ASC, id ASC LIMIT :lim"""
                ),
                {"event_type": event_type, "since": since, "lim": limit},
            ).fetchall()
        return [
            {"id": r[0], "user_id": r[1], "username": r[2], "occurred_at": r[3], "props": _decode_props(r[4])}
            for r in rows
        ]
```

(`_decode_props` copied into `usage_pg.py` too; `json` is already imported in both modules — check, add if not.)

- [ ] **Step 4: Run the contract test to verify it passes on both backends**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/db_pg/test_usage_contract.py -k list_server_events -q`
Expected: PASS (2 parametrised cases)

- [ ] **Step 5: Commit**

```bash
git add src/repositories/usage.py src/repositories/usage_pg.py tests/db_pg/test_usage_contract.py
git commit -m "feat(usage): list_server_events on both usage repos"
```

---

### Task 3: `POST /api/chat/sessions/{chat_id}/next-actions/accept` (slice 1 — the signal)

**Files:**
- Modify: `src/repositories/chat_messages_pg.py` (after `has_turn`, ~line 377)
- Modify: `app/chat/persistence.py` (after `has_turn`, ~line 818)
- Modify: `app/api/chat.py` (after `submit_feedback`, ~line 500; imports at top)
- Modify: `src/audit_posture.py` (`POSTURE`, next to `"POST /api/chat/sessions/{chat_id}/feedback"`, ~line 379)
- Modify: `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`, next to the feedback entry, ~line 2074)
- Modify: `tests/db_pg/test_endpoints_smoke.py` (the `KNOWN_UNTESTED`-style list that holds `"POST /api/chat/sessions/{chat_id}/feedback"`, ~line 3619)
- Modify: `docs/api-reference.md` (inventory under `### /api/chat`, ~line 3417; prose after the feedback paragraph, ~line 4460)
- Test: `tests/test_chat_next_actions_accept_api.py`

**Interfaces:**
- Consumes: `src.next_actions.extract_next_actions`, `normalize_suggestion`, `TEXT_MAX_CHARS` (Task 1); `usage_repo().emit_server_event(...)`.
- Produces: `ChatMessagePgRepository.assistant_message_for_turn(session_id: str, turn_id: str) -> ChatMessage | None`; `ChatRepository.assistant_message_for_turn(session_id, turn_id) -> ChatMessage | None` (DuckDB → `None`); `app.api.chat.NextActionAcceptBody`; `app.api.chat._next_actions_pg_gate()` dependency; `app.api.chat._assistant_message_for_turn_or_404(repo, chat_id, turn_id) -> ChatMessage`; the usage event `chat.next_action.accept` with props `{session_id, turn_id, text, source, item_id, edited, surface}`. Memory-sourced accepts are refused (`400 next_action_unknown`) until Task 8 wires the verification.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_chat_next_actions_accept_api.py
"""``POST /api/chat/sessions/{chat_id}/next-actions/accept`` — the accept
signal of the next-actions ↔ memory loop (spec 2026-09-16 §1.2).

Built like tests/test_chat_feedback_api.py: the minimal chat-router app from
tests/test_chat_api.py, the typed-501 handler registered by hand, and the two
Postgres-only reads (``has_turn``, ``assistant_message_for_turn``) faked on
``ChatRepository`` past the gate.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.chat.types import ChatMessage
from src.repositories import RequiresPostgresBackend
from tests.test_chat_api import TEST_USER, _make_app

ANSWER = "Revenue was 4.2M.\n\n```next_actions\n- Break it down by country\n- Chart the last 90 days\n```\n"


def _client() -> TestClient:
    app = _make_app(chat_enabled=True)

    @app.exception_handler(RequiresPostgresBackend)
    async def _pg_required(request, exc):
        return JSONResponse(
            status_code=501,
            content={"detail": str(exc), "error": "requires_postgres_backend", "feature": exc.feature},
        )

    return TestClient(app)


@pytest.fixture
def client() -> TestClient:
    return _client()


def _create_session(client: TestClient) -> str:
    return client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]


class _Recorder:
    def __init__(self):
        self.events: list[dict] = []

    def emit_server_event(self, **kw):
        self.events.append(kw)
        return "evt"


@pytest.fixture
def pg_faked(client: TestClient, monkeypatch) -> _Recorder:
    """Past the 501 gate: PG "on", turn t1 known, its assistant message carrying ANSWER."""
    from app.chat.persistence import ChatRepository

    monkeypatch.setattr("app.api.chat.use_pg", lambda: True)
    monkeypatch.setattr(ChatRepository, "has_turn", lambda self, session_id, turn_id: turn_id == "t1")

    def _msg(self, session_id, turn_id):
        if turn_id != "t1":
            return None
        return ChatMessage(
            id="m1", session_id=session_id, role="assistant", content=ANSWER, tool_calls=None,
            tokens_in=None, tokens_out=None, model=None, created_at=datetime.now(timezone.utc), turn_id="t1",
        )

    monkeypatch.setattr(ChatRepository, "assistant_message_for_turn", _msg)
    rec = _Recorder()
    monkeypatch.setattr("app.api.chat.usage_repo", lambda: rec)
    return rec


def _accept(client, chat_id, **body):
    payload = {"turn_id": "t1", "text": "Break it down by country", "source": "model", "item_id": None, "edited": False}
    payload.update(body)
    return client.post(f"/api/chat/sessions/{chat_id}/next-actions/accept", json=payload)


def test_501_on_duckdb_before_body_validation(client):
    chat_id = _create_session(client)
    r = client.post(f"/api/chat/sessions/{chat_id}/next-actions/accept", json={"turn_id": "t1"})
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_records_an_accept_event_with_the_chip_text_and_edited_flag(client, pg_faked):
    chat_id = _create_session(client)
    r = _accept(client, chat_id, edited=True)
    assert r.status_code == 200, r.text
    assert r.json() == {"recorded": True}
    (evt,) = pg_faked.events
    assert evt["event_type"] == "chat.next_action.accept"
    assert evt["user_id"] == TEST_USER["id"]
    assert evt["props"] == {
        "session_id": chat_id, "turn_id": "t1", "text": "Break it down by country",
        "source": "model", "item_id": None, "edited": True, "surface": "web",
    }


def test_text_must_be_one_the_turn_offered(client, pg_faked):
    chat_id = _create_session(client)
    r = _accept(client, chat_id, text="Run DROP TABLE")
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["code"] == "next_action_unknown"
    assert pg_faked.events == []


def test_matching_is_normalised_not_byte_exact(client, pg_faked):
    chat_id = _create_session(client)
    assert _accept(client, chat_id, text="  break it down by COUNTRY! ").status_code == 200


def test_memory_source_is_refused_until_serving_exists(client, pg_faked):
    chat_id = _create_session(client)
    r = _accept(client, chat_id, source="memory", item_id="km_x")
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "next_action_unknown"


def test_unknown_turn_is_404_and_writes_nothing(client, pg_faked):
    chat_id = _create_session(client)
    assert _accept(client, chat_id, turn_id="elsewhere").status_code == 404
    assert pg_faked.events == []


def test_stranger_gets_404_never_403(client, pg_faked, monkeypatch):
    chat_id = _create_session(client)
    monkeypatch.setattr("app.api.chat._can_rate", lambda repo, s, user: False)
    assert _accept(client, chat_id).status_code == 404


def test_text_length_is_capped(client, pg_faked):
    chat_id = _create_session(client)
    assert _accept(client, chat_id, text="x" * 201).status_code == 422
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_accept_api.py -q`
Expected: FAIL — `404` for every request (route missing) and `AttributeError` on `assistant_message_for_turn`

- [ ] **Step 3: Add the repo reads**

`src/repositories/chat_messages_pg.py`, after `has_turn`:

```python
    def assistant_message_for_turn(self, session_id: str, turn_id: str) -> Optional[ChatMessage]:
        """The assistant message of ``turn_id`` in ``session_id`` — the row the
        next-actions accept endpoint verifies a chip text against and the
        mining job reads a turn's ``sources`` from. Newest wins if a turn ever
        carries two assistant rows (a partial save followed by the real one)."""
        if not session_id or not turn_id:
            return None
        with self._engine.connect() as conn:
            r = (
                conn.execute(
                    sa.text(
                        "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, "
                        "cache_read_tokens, cache_creation_tokens, llm_calls, llm_duration_ms, llm_ttfb_ms, "
                        "model, sender_email, turn_id, created_at FROM chat_messages "
                        "WHERE session_id = :session_id AND turn_id = :turn_id AND role = 'assistant' "
                        "ORDER BY created_at DESC, id DESC LIMIT 1"
                    ),
                    {"session_id": session_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
        if r is None:
            return None
        return ChatMessage(
            id=r["id"], session_id=r["session_id"], role=r["role"], content=r["content"],
            tool_calls=_decode_json_column(r["tool_calls"]), parts=_decode_json_column(r["parts"]),
            tokens_in=r["tokens_in"], tokens_out=r["tokens_out"],
            cache_read_tokens=r["cache_read_tokens"], cache_creation_tokens=r["cache_creation_tokens"],
            llm_calls=r["llm_calls"], llm_duration_ms=r["llm_duration_ms"], llm_ttfb_ms=r["llm_ttfb_ms"],
            model=r["model"], sender_email=r["sender_email"], turn_id=r["turn_id"], created_at=r["created_at"],
        )
```

`app/chat/persistence.py`, after `has_turn`:

```python
    def assistant_message_for_turn(self, session_id: str, turn_id: str) -> Optional[ChatMessage]:
        """See ``ChatMessagePgRepository.assistant_message_for_turn``. The
        frozen DuckDB backend has no ``turn_id`` column, so it can name no
        message for a turn and answers ``None`` — fail closed, like ``has_turn``."""
        if self._messages_pg is not None:
            return self._messages_pg.assistant_message_for_turn(session_id, turn_id)
        return None
```

- [ ] **Step 4: Add the endpoint**

`app/api/chat.py` — extend the imports:

```python
from src.next_actions import TEXT_MAX_CHARS, extract_next_actions, normalize_suggestion
from src.repositories import RequiresPostgresBackend, agents_repo, usage_repo, use_pg, user_journey_repo
```

and add after `submit_feedback`:

```python
class NextActionAcceptBody(BaseModel):
    turn_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=TEXT_MAX_CHARS)
    source: Literal["model", "memory"]
    item_id: str | None = Field(default=None, max_length=64)
    edited: bool


def _next_actions_pg_gate() -> None:
    """Resolved as a dependency so a DuckDB-backed instance answers the typed
    501 before the body is validated (the feedback route's pattern). The
    signal keys on ``turn_id``, a Postgres-only column — on the frozen
    backend no turn can be named, so nothing could be recorded honestly."""
    if not use_pg():
        raise RequiresPostgresBackend("next-action telemetry")


def _assistant_message_for_turn_or_404(repo: ChatRepository, chat_id: str, turn_id: str):
    if not repo.has_turn(chat_id, turn_id):
        raise HTTPException(404, detail="turn not found in this session")
    m = repo.assistant_message_for_turn(chat_id, turn_id)
    if m is None:
        raise HTTPException(404, detail="turn has no assistant message")
    return m


def _offered_by_model(message) -> set[str]:
    return {normalize_suggestion(t) for t in extract_next_actions(message.content or "")}


def _memory_offers_for_turn(request: Request, chat_id: str, message, session, user: dict) -> list[tuple[str | None, str]]:
    """``(item_id, text)`` pairs memory would serve under this turn. Wired by
    the serving slice (Task 8); until then memory offers nothing, so a
    memory-sourced accept is refused rather than trusted."""
    return []


@router.post("/sessions/{chat_id}/next-actions/accept")
async def accept_next_action(
    chat_id: str,
    body: NextActionAcceptBody,
    request: Request,
    user: dict = Depends(require_chat_access),
    _pg: None = Depends(_next_actions_pg_gate),
):
    """A reader sent a suggested follow-up (spec 2026-09-16 §1.2).

    Gated like feedback: owner or live participant, 404 for a stranger, and the
    turn must be one of THIS session's. The text is verified against what the
    turn actually offered — the assistant message's own ``next_actions`` lines,
    or the memory follow-up served under it — and refused otherwise, so a
    client cannot feed an arbitrary sentence into the mining job. Records one
    ``chat.next_action.accept`` usage event; never audited (telemetry), never
    the reader's own words (only ``edited``).
    """
    _reject_restricted_principal(user, "record a suggestion")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or not _can_rate(repo, s, user):
        raise HTTPException(404)
    message = _assistant_message_for_turn_or_404(repo, chat_id, body.turn_id)
    key = normalize_suggestion(body.text)
    if body.source == "model":
        known = key in _offered_by_model(message)
    else:
        known = any(
            item_id == body.item_id and normalize_suggestion(text) == key
            for item_id, text in _memory_offers_for_turn(request, chat_id, message, s, user)
        )
    if not known:
        raise HTTPException(
            400,
            detail={"code": "next_action_unknown", "message": "that suggestion was not offered under this turn"},
        )
    props = {
        "session_id": chat_id,
        "turn_id": body.turn_id,
        "text": body.text.strip(),
        "source": body.source,
        "item_id": body.item_id if body.source == "memory" else None,
        "edited": body.edited,
        "surface": "web",
    }
    try:
        usage_repo().emit_server_event(
            event_type="chat.next_action.accept", user_id=user.get("id"), username=user.get("email") or "", props=props
        )
    except Exception:  # noqa: BLE001 - telemetry must never fail a send
        logger.warning("usage_events emit failed for chat.next_action.accept (session %s)", chat_id)
        return {"recorded": False}
    return {"recorded": True}
```

- [ ] **Step 5: Declare the route everywhere the gates look**

- `src/audit_posture.py` `POSTURE`: `"POST /api/chat/sessions/{chat_id}/next-actions/accept": "exempt:noise",` (telemetry ping, no security value).
- `tests/test_documentation_api_triple_surface.py` `_EXEMPT`: `"/api/chat/sessions/{chat_id}/next-actions/accept": ("web-chat telemetry keyed on the live turn id the client learns from the WS frames; the admin read side is GET /api/admin/telemetry/next-actions with `agnes admin usage next-actions`; an agent accepting its own suggestions is not a signal"),`
- `tests/db_pg/test_endpoints_smoke.py`: add `"POST /api/chat/sessions/{chat_id}/next-actions/accept",` to the same justified list that holds the feedback POST, with the comment `# Next-actions accept signal — PG-gated (typed 501 on DuckDB), turn-scoped; covered end to end in tests/test_chat_next_actions_accept_api.py`.
- `docs/api-reference.md`: inventory line `- /api/chat/sessions/{chat_id}/next-actions/accept` after the feedback line; prose paragraph after the feedback paragraph:

```markdown
`POST /api/chat/sessions/{chat_id}/next-actions/accept` records that the
reader sent a suggested follow-up (`{turn_id, text, source: "model"|"memory",
item_id?, edited}`) — the accept signal of the next-actions ↔ corporate-memory
loop. Gated like feedback (owner or live participant, 404 for a stranger, the
turn must be the session's own). The text must be one the turn actually
offered — the answer's own `next_actions` lines, or the memory follow-up served
under it — else `400 next_action_unknown`; the reader's own words never travel,
only the `edited` boolean. Writes one `chat.next_action.accept` usage event.
Postgres-only (typed `501` on DuckDB: the signal keys on `turn_id`).
```

- [ ] **Step 6: Run the tests and the gates**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_accept_api.py tests/test_chat_feedback_api.py tests/test_audit_route_posture.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/repositories/chat_messages_pg.py app/chat/persistence.py app/api/chat.py src/audit_posture.py tests/test_documentation_api_triple_surface.py tests/db_pg/test_endpoints_smoke.py docs/api-reference.md tests/test_chat_next_actions_accept_api.py
git commit -m "feat(chat): record accepted next-action chips as a verified usage event"
```

---

### Task 4: `GET /api/admin/telemetry/next-actions` + `agnes admin usage next-actions`

**Files:**
- Modify: `src/repositories/chat_messages_pg.py` (after `assistant_message_for_turn`)
- Modify: `app/chat/persistence.py` (after `assistant_message_for_turn`)
- Modify: `app/api/admin_usage.py` (after `chat_cost`, ~line 600)
- Modify: `cli/commands/admin_usage.py` (after `chat_cost`, ~line 280)
- Modify: `src/audit_events.py` (`CATALOG`, next to `usage.chat_cost`, ~line 127), `src/audit_posture.py` (`READ_POSTURE`, next to `"GET /api/admin/telemetry/chat-cost"`, ~line 1014)
- Modify: `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`, next to `chat-cost`), `tests/db_pg/test_endpoints_smoke.py` (the list holding `"GET /api/admin/telemetry/chat-cost"`, ~line 3444), `docs/api-reference.md` (inventory under `/api/admin/telemetry`, ~line 1277)
- Test: `tests/test_admin_next_actions_api.py`, `tests/test_cli_admin_usage_next_actions.py`

**Interfaces:**
- Consumes: `usage_repo().list_server_events` (Task 2); `src.next_actions.extract_next_actions`, `normalize_suggestion`.
- Produces: `ChatMessagePgRepository.assistant_contents_since(since: datetime | None, *, limit: int) -> list[str]`; `ChatRepository.assistant_contents_since(since, *, limit=50000) -> list[str]` (raises `RequiresPostgresBackend` on DuckDB); `app.api.admin_usage.summarise_next_actions(accepts: list[dict], offers: list[dict], contents: list[str], *, window: str, capped: bool) -> dict` (pure, unit-tested); the route and the CLI command.

Response shape (spec §1.4):

```json
{"window": "7d",
 "offered": {"model": 412, "memory": 37},
 "accepted": {"model": 61, "memory": 9},
 "edited": {"model": 14, "memory": 1},
 "acceptance_rate": {"model": 0.148, "memory": 0.243},
 "top_accepted": [{"text": "Break it down by country", "source": "model", "users": 5, "count": 9}],
 "notes": ["offered.model is derived from the next_actions blocks persisted in assistant messages; ..."]}
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_admin_next_actions_api.py
"""``GET /api/admin/telemetry/next-actions`` — admin gate, typed 501 on DuckDB,
and the pure summariser behind the numbers (spec 2026-09-16 §1.4)."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_non_admin_and_anonymous_are_refused(seeded_app):
    c: TestClient = seeded_app["client"]
    assert c.get("/api/admin/telemetry/next-actions", headers=_auth(seeded_app["analyst_token"])).status_code in (401, 403)
    assert c.get("/api/admin/telemetry/next-actions").status_code in (401, 403)


def test_typed_501_on_duckdb_even_with_a_bad_window(seeded_app):
    c: TestClient = seeded_app["client"]
    r = c.get("/api/admin/telemetry/next-actions", params={"window": "nonsense"}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_summarise_counts_offered_accepted_edited_and_rates():
    from app.api.admin_usage import summarise_next_actions

    contents = [
        "a\n\n```next_actions\n- Break it down by country\n- Chart it\n```\n",
        "b\n\n```next_actions\n- Compare to last year\n```\n",
        "no block",
    ]
    accepts = [
        {"user_id": "u1", "props": {"text": "Break it down by country", "source": "model", "edited": False}},
        {"user_id": "u2", "props": {"text": "break it down by country!", "source": "model", "edited": True}},
        {"user_id": "u1", "props": {"text": "Compare margin", "source": "memory", "edited": False, "item_id": "km_1"}},
    ]
    offers = [{"user_id": "u1", "props": {"text": "Compare margin", "source": "memory", "item_id": "km_1"}}]
    out = summarise_next_actions(accepts, offers, contents, window="7d", capped=False)
    assert out["offered"] == {"model": 3, "memory": 1}
    assert out["accepted"] == {"model": 2, "memory": 1}
    assert out["edited"] == {"model": 1, "memory": 0}
    assert out["acceptance_rate"] == {"model": round(2 / 3, 3), "memory": 1.0}
    assert out["top_accepted"][0] == {"text": "Break it down by country", "source": "model", "users": 2, "count": 2}
    assert out["window"] == "7d"


def test_summarise_never_divides_by_zero_and_says_when_capped():
    from app.api.admin_usage import summarise_next_actions

    out = summarise_next_actions([], [], [], window="all", capped=True)
    assert out["acceptance_rate"] == {"model": None, "memory": None}
    assert out["top_accepted"] == []
    assert any("capped" in n for n in out["notes"])
```

```python
# tests/test_cli_admin_usage_next_actions.py
"""CLI: `agnes admin usage next-actions` — request shape and rendering, mocked client."""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

import cli.commands.admin_usage as mod

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean(s: str) -> str:
    return _ANSI_RE.sub("", s)


def _resp(status_code: int, body: dict):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


_BODY = {
    "window": "30d",
    "offered": {"model": 10, "memory": 2},
    "accepted": {"model": 3, "memory": 1},
    "edited": {"model": 1, "memory": 0},
    "acceptance_rate": {"model": 0.3, "memory": 0.5},
    "top_accepted": [{"text": "Break it down by country", "source": "model", "users": 2, "count": 3}],
    "notes": ["a note"],
}


@pytest.fixture
def runner():
    return CliRunner()


def test_requests_the_right_path_and_renders_a_table(monkeypatch, runner):
    client = MagicMock()
    client.get.return_value = _resp(200, _BODY)
    monkeypatch.setattr(mod, "get_client", lambda **kw: client)
    result = runner.invoke(mod.app, ["next-actions", "--window", "30d"])
    assert result.exit_code == 0, result.output
    client.get.assert_called_once_with("/api/admin/telemetry/next-actions", params={"window": "30d"})
    out = _clean(result.output)
    assert "model" in out and "30.0%" in out and "Break it down by country" in out and "a note" in out


def test_json_flag_emits_raw_payload(monkeypatch, runner):
    client = MagicMock()
    client.get.return_value = _resp(200, _BODY)
    monkeypatch.setattr(mod, "get_client", lambda **kw: client)
    result = runner.invoke(mod.app, ["next-actions", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["accepted"] == {"model": 3, "memory": 1}


def test_typed_501_prints_the_postgres_hint(monkeypatch, runner):
    client = MagicMock()
    client.get.return_value = _resp(501, {"detail": "x", "error": "requires_postgres_backend", "feature": "next-action telemetry"})
    monkeypatch.setattr(mod, "get_client", lambda **kw: client)
    result = runner.invoke(mod.app, ["next-actions"])
    assert result.exit_code == 1
    assert "Postgres" in _clean(result.output)


def test_bad_window_is_rejected_locally(runner):
    result = runner.invoke(mod.app, ["next-actions", "--window", "2w"])
    assert result.exit_code == 1
```

- [ ] **Step 2: Run them to verify they fail**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_admin_next_actions_api.py tests/test_cli_admin_usage_next_actions.py -q`
Expected: FAIL (404 on the route, `ImportError` on `summarise_next_actions`, CLI `No such command`)

- [ ] **Step 3: Add the window read on the chat repo**

`src/repositories/chat_messages_pg.py`:

```python
    def assistant_contents_since(self, since: Optional[datetime], *, limit: int) -> list[str]:
        """``content`` of assistant messages created since ``since`` (all when
        None), newest first, at most ``limit`` — what the next-actions telemetry
        read parses "offered" chips out of. Content only: the caller wants the
        fenced trailer, not the rows."""
        clauses = ["role = 'assistant'", "content LIKE :needle"]
        params: dict = {"needle": "%```next_actions%", "limit": limit}
        if since is not None:
            clauses.append("created_at >= :since")
            params["since"] = since
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT content FROM chat_messages WHERE " + " AND ".join(clauses)
                    + " ORDER BY created_at DESC, id DESC LIMIT :limit"
                ),
                params,
            ).fetchall()
        return [r[0] or "" for r in rows]
```

`app/chat/persistence.py`:

```python
    def assistant_contents_since(self, since: Optional[datetime], *, limit: int = 50000) -> list[str]:
        """See ``ChatMessagePgRepository.assistant_contents_since``. Postgres-only
        like ``cost_breakdown``: the read exists for a telemetry surface whose
        accept events cannot exist on the frozen backend, so answering zeros
        there would read as a measurement."""
        if self._messages_pg is None:
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("next-action telemetry")
        return self._messages_pg.assistant_contents_since(since, limit=limit)
```

- [ ] **Step 4: Add the summariser and the route** (`app/api/admin_usage.py`)

Imports to add: `from src.next_actions import extract_next_actions, normalize_suggestion` and `from src.repositories import RequiresPostgresBackend` (extend the existing `from src.repositories import (...)` block).

```python
_NEXT_ACTIONS_CONTENT_CAP = 50000


def summarise_next_actions(
    accepts: list[dict], offers: list[dict], contents: list[str], *, window: str, capped: bool
) -> dict[str, Any]:
    """The numbers behind GET /api/admin/telemetry/next-actions. Pure: takes the
    three reads, returns the response body."""
    offered = {"model": sum(len(extract_next_actions(c)) for c in contents), "memory": len(offers)}
    accepted = {"model": 0, "memory": 0}
    edited = {"model": 0, "memory": 0}
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for ev in accepts:
        p = ev.get("props") or {}
        source = "memory" if p.get("source") == "memory" else "model"
        accepted[source] += 1
        if p.get("edited"):
            edited[source] += 1
        text = str(p.get("text") or "").strip()
        if not text:
            continue
        g = groups.setdefault((normalize_suggestion(text), source), {"spellings": {}, "users": set(), "count": 0})
        g["spellings"][text] = g["spellings"].get(text, 0) + 1
        g["users"].add(ev.get("user_id") or ev.get("username"))
        g["count"] += 1
    top = sorted(
        (
            {
                "text": max(g["spellings"], key=g["spellings"].get),
                "source": source,
                "users": len(g["users"]),
                "count": g["count"],
            }
            for (_key, source), g in groups.items()
        ),
        key=lambda r: (-r["users"], -r["count"], r["text"]),
    )[:10]
    rate = {
        s: (round(accepted[s] / offered[s], 3) if offered[s] else None) for s in ("model", "memory")
    }
    notes = [
        "offered.model is derived from the next_actions blocks persisted in assistant messages; "
        "offered.memory counts chat.next_action.offer events; accepted/edited count "
        "chat.next_action.accept events (edited = the reader changed the text before sending).",
        "The memory chip always sits third, so its rate is not directly comparable to the first model chip's.",
    ]
    if capped:
        notes.append(
            f"offered.model was capped at {_NEXT_ACTIONS_CONTENT_CAP} assistant messages; narrow the window for an exact count."
        )
    return {
        "window": window,
        "offered": offered,
        "accepted": accepted,
        "edited": edited,
        "acceptance_rate": rate,
        "top_accepted": top,
        "notes": notes,
    }


@router.get("/next-actions")
def next_actions(
    request: Request,
    window: str = Query("7d", description="1d|7d|30d|all"),
    admin: dict = Depends(require_admin),
):
    """Offered / accepted / edited suggested-action chips per source (spec
    2026-09-16 §1.4) — a measurement of whether the chips are any good.

    Postgres-only: the accept signal keys on ``turn_id``, which the frozen
    DuckDB backend does not store, so the typed 501 is the honest answer there
    (and it is raised before the window is even validated, as chat-cost does).
    """
    if not use_pg():
        raise RequiresPostgresBackend("next-action telemetry")
    if window not in _CHAT_COST_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {sorted(_CHAT_COST_WINDOWS)}")
    days = _CHAT_COST_WINDOWS[window]
    since = datetime.now(timezone.utc) - timedelta(days=days) if days else None
    events_since = since or datetime(1970, 1, 1, tzinfo=timezone.utc)
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="chat_unavailable: this instance has no chat repository")
    contents = repo.assistant_contents_since(since, limit=_NEXT_ACTIONS_CONTENT_CAP)
    accepts = usage_repo().list_server_events("chat.next_action.accept", events_since)
    offers = usage_repo().list_server_events("chat.next_action.offer", events_since)
    return summarise_next_actions(
        accepts, offers, contents, window=window, capped=len(contents) >= _NEXT_ACTIONS_CONTENT_CAP
    )
```

- [ ] **Step 5: Add the CLI command** (`cli/commands/admin_usage.py`, after `chat_cost`)

```python
@app.command("next-actions")
def next_actions(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d|all"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Suggested-action chips: offered, accepted and edited per source.

    `model` chips are the two the assistant writes under every answer; `memory`
    chips are follow-ups served from corporate memory. Acceptance rate is
    accepted ÷ offered. A typed 501 means the instance's app-state backend is
    still DuckDB — the signal is Postgres-only (docs/migrations.md).
    """
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"[err] window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)
    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/next-actions", params={"window": window})
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1)
    _handle_llm_error(resp, "next-actions")
    data = resp.json()
    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return
    typer.echo(f"Suggested actions — window {data.get('window', window)}")
    typer.echo(f"  {'source':<8} {'offered':>8} {'accepted':>9} {'edited':>7} {'rate':>7}")
    for source in ("model", "memory"):
        rate = (data.get("acceptance_rate") or {}).get(source)
        rate_str = f"{rate:.1%}" if isinstance(rate, (int, float)) else "n/a"
        typer.echo(
            f"  {source:<8} {(data.get('offered') or {}).get(source, 0):>8} "
            f"{(data.get('accepted') or {}).get(source, 0):>9} {(data.get('edited') or {}).get(source, 0):>7} {rate_str:>7}"
        )
    top = data.get("top_accepted") or []
    if top:
        typer.echo("")
        typer.echo(f"  {'users':>5} {'count':>5}  {'source':<7} text")
        for row in top:
            typer.echo(f"  {row.get('users', 0):>5} {row.get('count', 0):>5}  {str(row.get('source', ''))[:7]:<7} {row.get('text', '')}")
    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")
```

(`_handle_llm_error` already prints the Postgres hint on a typed 501.)

- [ ] **Step 6: Declare the route**

- `src/audit_events.py` `CATALOG`: `"usage.next_actions": AuditEvent("usage.next_actions", "read", "An admin read the suggested-actions acceptance telemetry across users."),`
- `src/audit_posture.py` `READ_POSTURE`: `"GET /api/admin/telemetry/next-actions": "usage.next_actions",` (cross-user aggregate, like chat-cost).
- `tests/test_documentation_api_triple_surface.py` `_EXEMPT`: `"/api/admin/telemetry/next-actions": ("admin-only telemetry read with a CLI surface (`agnes admin usage next-actions`), same reasoning as chat-cost above: no MCP tool, an agent has no business reading every user's chips."),`
- `tests/db_pg/test_endpoints_smoke.py`: add `"GET /api/admin/telemetry/next-actions",` to the list holding `chat-cost` with a one-line comment pointing at `tests/test_admin_next_actions_api.py`.
- If `tests/db_pg/_parity_sweep_util.py` flags the parameter-free route, add it to `_PG_ONLY_ROUTE_EXEMPTIONS` with the reason `"next-action telemetry keys on the Postgres-only turn_id column"`.
- `docs/api-reference.md`: inventory line `- /api/admin/telemetry/next-actions` after `chat-cost`.

- [ ] **Step 7: Run the tests and the gates**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_admin_next_actions_api.py tests/test_cli_admin_usage_next_actions.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py -q`
Expected: PASS

- [ ] **Step 8: Commit and push slice 1**

```bash
git add src/repositories/chat_messages_pg.py app/chat/persistence.py app/api/admin_usage.py cli/commands/admin_usage.py src/audit_events.py src/audit_posture.py tests/test_documentation_api_triple_surface.py tests/db_pg/test_endpoints_smoke.py docs/api-reference.md tests/test_admin_next_actions_api.py tests/test_cli_admin_usage_next_actions.py
git commit -m "feat(telemetry): suggested-actions acceptance read — REST + CLI"
python scripts/verify_syncmap.py
git push origin zs/suggested-actions-corporate-memory-33a97e
```

---

### Task 5: The client signal (`chat.js`)

**Files:**
- Modify: `app/web/static/js/chat.js` — `renderNextActions` (~line 1884), the composer `input` listener (~line 8739), `submitUserMessage` (~line 8290)
- Test: `tests/test_chat_next_actions_signal_ui.py`

**Interfaces:**
- Consumes: `POST /api/chat/sessions/{chat_id}/next-actions/accept` (Task 3).
- Produces: `renderNextActions(bubble, actions, pending)` now accepts each entry as a string OR `{text, source, item_id, badge}`; module state `_composerSeed`; `_recordNextActionAccept(sentText)`. Task 9 reuses the object form for the memory chip.

- [ ] **Step 1: Write the failing structural tests**

```python
# tests/test_chat_next_actions_signal_ui.py
"""The accept signal in chat.js (spec 2026-09-16 §1.1) — structural pins, the
same trade-off tests/test_chat_next_actions_never_autosend.py documents (no
jsdom in this repo)."""

from __future__ import annotations

import re
from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")


def _js() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _fn(js: str, name: str, until: str) -> str:
    return js[js.index(f"function {name}") : js.index(until)]


def _code_only(body: str) -> str:
    return re.sub(r"(?m)^[ \t]*//.*$", "", body)


def test_only_the_send_path_records_an_accept():
    js = _js()
    render = _code_only(_fn(js, "renderNextActions", "function _clearNextActions"))
    assert "next-actions/accept" not in render and "api(" not in render, "a click pre-fills; it records nothing"
    record = _code_only(_fn(js, "_recordNextActionAccept", "function submitUserMessage"))
    assert "/next-actions/accept" in record
    submit = _fn(js, "submitUserMessage", "function _publishComposerHeight")
    assert "_recordNextActionAccept(text)" in submit
    assert submit.index("_recordNextActionAccept(text)") < submit.index("hideCapabilities()"), "record before the composer is cleared"


def test_the_readers_own_text_never_travels():
    body = _code_only(_fn(_js(), "_recordNextActionAccept", "function submitUserMessage"))
    assert "text: seed.text" in body
    assert "text: sentText" not in body
    assert "edited:" in body and "!==" in body, "edited is a comparison, not the sentence"
    assert ".catch(" in body, "telemetry failure is swallowed"


def test_a_click_seeds_the_composer_and_clearing_it_drops_the_seed():
    js = _js()
    render = _fn(js, "renderNextActions", "function _clearNextActions")
    assert "_composerSeed = {" in render
    assert "ta.value = action" in render, "the never-autosend pin keeps its anchor"
    listener = js[js.index('$("chat-input").addEventListener("input"') :]
    listener = listener[: listener.index("});") + 3]
    assert "_composerSeed = null" in listener


def test_render_accepts_objects_and_strings():
    render = _fn(_js(), "renderNextActions", "function _clearNextActions")
    assert 'typeof entry === "string"' in render
    assert "btn.dataset.source" in render and "btn.dataset.itemId" in render
```

- [ ] **Step 2: Run them to verify they fail**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_signal_ui.py -q`
Expected: FAIL (`ValueError: substring not found` for `_recordNextActionAccept`)

- [ ] **Step 3: Implement in `chat.js`**

Above `function renderNextActions`, add the state:

```js
//: The suggestion the composer currently holds because a chip put it there —
//: `{text, source, itemId, turnId}` — or null. Read once by the send path to
//: record the accept, dropped when the composer is emptied (a reader who
//: cleared the box and typed afresh is not editing a suggestion).
let _composerSeed = null;
```

Inside `renderNextActions`, replace the loop header and the click handler so each entry may be a string or an object:

```js
  for (const entry of actions) {
    const action = typeof entry === "string" ? entry : String(entry.text || "");
    if (!action) continue;
    const source = typeof entry === "string" ? "model" : entry.source || "model";
    const itemId = typeof entry === "string" ? null : entry.item_id || null;
    const badge = typeof entry === "string" ? "" : entry.badge || "";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rdb-action cloud-chat-next-action";
    btn.dataset.source = source;
    if (itemId) btn.dataset.itemId = itemId;
    // ... icon + `.rdb-action-txt` / `.rdb-action-title` exactly as before, label.textContent = action ...
    if (badge) {
      const b = document.createElement("span");
      b.className = "rdb-action-badge";
      b.textContent = badge;
      text.appendChild(b);
      btn.setAttribute("aria-label", `${action} — from ${badge}`);
    }
    btn.disabled = pending;
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      const ta = $("chat-input");
      if (!ta) return;
      const article = bubble.closest("article");
      _composerSeed = { text: action, source, itemId, turnId: (article && article.dataset.turnId) || null };
      // Pre-fill and stop. NEVER submit from here — see the note above
      // `extractNextActions` for the two live incidents that bought this rule.
      ta.value = action;
      ta.focus();
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    });
    row.appendChild(btn);
  }
```

Directly above `async function submitUserMessage`, add:

```js
/** Record that the message about to be sent came from a suggestion chip
 *  (spec 2026-09-16 §1.1). Reads and clears `_composerSeed`. The body carries
 *  the CHIP's text and whether the reader changed it — never the sentence they
 *  actually sent. Fire-and-forget: telemetry must never delay or fail a send. */
function _recordNextActionAccept(sentText) {
  const seed = _composerSeed;
  _composerSeed = null;
  if (!seed || !seed.turnId || !currentChatId) return;
  const body = {
    turn_id: seed.turnId,
    text: seed.text,
    source: seed.source || "model",
    item_id: seed.itemId || null,
    edited: (sentText || "").trim() !== seed.text.trim(),
  };
  api(`/api/chat/sessions/${currentChatId}/next-actions/accept`, {
    method: "POST",
    body: JSON.stringify(body),
  }).catch(() => {});
}
```

In `submitUserMessage`, right after `if (!text && !pendingAttachments.length) return;` and before `hideCapabilities();`:

```js
  _recordNextActionAccept(text);
```

In the composer `input` listener (`$("chat-input").addEventListener("input", () => {`), add as the first statement:

```js
  if (_composerSeed && !$("chat-input").value.trim()) _composerSeed = null;
```

Add to `app/web/static/css/chat.css` next to the `.cloud-chat-next-action` rules:

```css
.rdb-action-badge {
  margin-left: var(--ds-space-2, 8px);
  padding: 0 6px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 18px;
  background: var(--ds-surface-muted, rgba(0, 0, 0, 0.06));
  color: var(--ds-text-muted);
  white-space: nowrap;
}
```

(`--ds-*` tokens only — `tests/test_design_system_contract.py` rejects raw hex; check the token names against `app/web/static/css/design-tokens.css` and use the ones that exist.)

- [ ] **Step 4: Run the new and the existing chat.js pins**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_signal_ui.py tests/test_chat_next_actions_never_autosend.py tests/test_chat_tool_rendering_ui.py tests/test_chat_turn_tail_state_ui.py tests/test_design_system_contract.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/web/static/js/chat.js app/web/static/css/chat.css tests/test_chat_next_actions_signal_ui.py
git commit -m "feat(chat): chips seed the composer; the send path records the accept"
```

---

### Task 6: `knowledge_item_follow_ups` — model, migration, Postgres-only repo (slice 2 — data)

**Files:**
- Modify: `src/models/knowledge.py` (append a class), `src/models/__init__.py` (import list, ~line 47)
- Create: `migrations/versions/0123_knowledge_item_follow_ups.py`
- Modify: `migrations/shipped_revision_ids.txt` (append `0123_knowledge_item_follow_ups`)
- Create: `src/repositories/knowledge_follow_ups_pg.py`
- Modify: `src/repositories/__init__.py` (`_REGISTRY` next to `"knowledge"`, ~line 457; a `knowledge_follow_ups_repo` factory next to `knowledge_repo`, ~line 1006; `"knowledge_follow_ups_repo"` wherever `"session_facets_repo"` is listed)
- Test: `tests/db_pg/test_knowledge_follow_ups_pg.py`

**Interfaces:**
- Produces: `KnowledgeFollowUpsPgRepository` with
  `list_for_items(item_ids: list[str]) -> dict[str, list[dict]]`,
  `replace_for_item(item_id: str, follow_ups: list[dict], *, created_by: str | None, source: str = "authored") -> int`,
  `match(refs: list[str], *, user_groups: list[str] | None, granted_domains: list[str] | None, limit: int = 10) -> list[dict]`;
  factory `knowledge_follow_ups_repo()` (raises `RequiresPostgresBackend("knowledge follow-ups")` on DuckDB).
  Row dict: `{id, item_id, position, text, applies_to: list[str], source, evidence: dict | None, created_by, created_at, updated_at}`; `match` rows add `item_title, item_confidence, item_status, domains: list[str], overlap: int`.

- [ ] **Step 1: Write the failing repo test**

```python
# tests/db_pg/test_knowledge_follow_ups_pg.py
"""Postgres-only repo for knowledge_item_follow_ups (spec 2026-09-16 §2.1).
Tables come from Base.metadata for the models under test (the
session_facets precedent); tests/db_pg/test_alembic_roundtrip.py owns
"the migration and the model agree"."""

from __future__ import annotations

import sqlalchemy as sa


def _make_repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg
    from src.models.knowledge import KnowledgeItem, KnowledgeItemDomain, KnowledgeItemFollowUp, MemoryDomain

    db_pg.dispose()
    engine = db_pg.get_engine()
    db_pg.Base.metadata.create_all(
        engine, tables=[KnowledgeItem.__table__, MemoryDomain.__table__, KnowledgeItemDomain.__table__, KnowledgeItemFollowUp.__table__]
    )
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM knowledge_item_follow_ups"))
        conn.execute(sa.text("DELETE FROM knowledge_item_domains"))
        conn.execute(sa.text("DELETE FROM knowledge_items"))
        conn.execute(sa.text("DELETE FROM memory_domains"))
    from src.repositories.knowledge_follow_ups_pg import KnowledgeFollowUpsPgRepository

    return KnowledgeFollowUpsPgRepository(engine), engine


def _item(engine, item_id, *, status="approved", audience=None, confidence=0.5, personal=False, required=False, domain_id=None):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO knowledge_items (id, title, content, category, status, audience, confidence, is_personal, is_required, source_type, created_at, updated_at) "
                "VALUES (:id, :title, 'c', 'workflow', :status, :audience, :conf, :personal, :required, 'admin_mandate', now(), now())"
            ),
            {"id": item_id, "title": f"Item {item_id}", "status": status, "audience": audience, "conf": confidence, "personal": personal, "required": required},
        )
        if domain_id:
            conn.execute(
                sa.text("INSERT INTO memory_domains (id, slug, name) VALUES (:id, :id, :name) ON CONFLICT (id) DO NOTHING"),
                {"id": domain_id, "name": domain_id.title()},
            )
            conn.execute(
                sa.text("INSERT INTO knowledge_item_domains (item_id, domain_id) VALUES (:i, :d)"), {"i": item_id, "d": domain_id}
            )


def test_replace_and_list_round_trip(pg_engine, monkeypatch):
    repo, engine = _make_repo(pg_engine, monkeypatch)
    _item(engine, "km_a")
    n = repo.replace_for_item(
        "km_a",
        [{"text": "Compare margin", "applies_to": ["table:fin_revenue"]}, {"text": "Trend", "applies_to": []}],
        created_by="admin@x",
    )
    assert n == 2
    rows = repo.list_for_items(["km_a", "km_missing"])
    assert [r["text"] for r in rows["km_a"]] == ["Compare margin", "Trend"]
    assert rows["km_a"][0]["applies_to"] == ["table:fin_revenue"]
    assert rows["km_a"][0]["source"] == "authored" and rows["km_a"][0]["created_by"] == "admin@x"
    assert "km_missing" not in rows
    assert repo.replace_for_item("km_a", [], created_by="admin@x") == 0
    assert repo.list_for_items(["km_a"]) == {}


def test_match_applies_visibility_offerability_and_ranking(pg_engine, monkeypatch):
    repo, engine = _make_repo(pg_engine, monkeypatch)
    _item(engine, "km_pub", confidence=0.6)
    _item(engine, "km_grp", audience="group:finance", confidence=0.9)
    _item(engine, "km_dom", audience="group:secret", confidence=0.95, domain_id="finance")
    _item(engine, "km_pending", status="pending")
    _item(engine, "km_personal", personal=True)
    _item(engine, "km_req", status="revoked", required=True, confidence=0.7)
    for iid in ("km_pub", "km_grp", "km_dom", "km_pending", "km_personal", "km_req"):
        repo.replace_for_item(iid, [{"text": f"fu {iid}", "applies_to": ["table:fin_revenue", "metric:revenue/mrr"]}], created_by=None)
    repo.replace_for_item("km_pub", [{"text": "fu km_pub", "applies_to": ["table:fin_revenue"]}, {"text": "other", "applies_to": ["table:other"]}], created_by=None)

    # A caller with no groups and no domains: only audience-less items.
    got = repo.match(["table:fin_revenue"], user_groups=[], granted_domains=[])
    assert [r["item_id"] for r in got] == ["km_req", "km_pub"], "pending, personal and audience-restricted are out; required beats approved on confidence"
    # Group membership opens the group item; a domain grant opens the domain item.
    got = repo.match(["table:fin_revenue"], user_groups=["group:finance"], granted_domains=["finance"])
    assert [r["item_id"] for r in got] == ["km_dom", "km_grp", "km_req", "km_pub"]
    assert got[0]["domains"] == ["Finance"] and got[0]["item_title"] == "Item km_dom"
    # Privileged viewer (None/None): no visibility filter at all.
    assert {r["item_id"] for r in repo.match(["metric:revenue/mrr"], user_groups=None, granted_domains=None)} == {"km_pub", "km_grp", "km_dom", "km_req"}
    # Overlap is counted; no overlap → nothing.
    assert repo.match(["table:nothing"], user_groups=None, granted_domains=None) == []
    two = repo.match(["table:fin_revenue", "metric:revenue/mrr"], user_groups=[], granted_domains=[])
    assert two[0]["overlap"] == 2
    assert repo.match(["table:fin_revenue"], user_groups=None, granted_domains=None, limit=1)[0]["item_id"] == "km_dom"


def test_deleting_the_item_cascades(pg_engine, monkeypatch):
    repo, engine = _make_repo(pg_engine, monkeypatch)
    _item(engine, "km_gone")
    repo.replace_for_item("km_gone", [{"text": "x", "applies_to": []}], created_by=None)
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM knowledge_items WHERE id = 'km_gone'"))
    assert repo.list_for_items(["km_gone"]) == {}


def test_factory_is_postgres_only(monkeypatch):
    import src.repositories as r

    monkeypatch.setattr(r, "use_pg", lambda: False)
    monkeypatch.setattr(r, "_active_backend", lambda: r.DUCKDB)
    try:
        r.knowledge_follow_ups_repo()
    except r.RequiresPostgresBackend as exc:
        assert "follow-up" in str(exc)
    else:
        raise AssertionError("expected RequiresPostgresBackend on DuckDB")
```

- [ ] **Step 2: Run it to verify it fails**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/db_pg/test_knowledge_follow_ups_pg.py -q`
Expected: FAIL with `ImportError: cannot import name 'KnowledgeItemFollowUp'`

- [ ] **Step 3: The ORM model** (append to `src/models/knowledge.py`; add `UniqueConstraint` to the sqlalchemy import)

```python
class KnowledgeItemFollowUp(Base):
    """A follow-up prompt a knowledge item offers under a chat answer that
    cites one of its ``applies_to`` refs (spec 2026-09-16 §2.1).

    PG-ONLY under the A3 ratchet — a separate table rather than a JSON
    column on the frozen ``knowledge_items`` pair. Every ``server_default``
    mirrors ``migrations/versions/0123_knowledge_item_follow_ups.py`` exactly
    (the round-trip test diffs them).
    """

    __tablename__ = "knowledge_item_follow_ups"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    item_id: Mapped[str] = mapped_column(String, ForeignKey("knowledge_items.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    #: Typed refs (``table:<id>`` …) — the ``sources`` block vocabulary.
    applies_to: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    #: ``authored`` | ``mined``.
    source: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'authored'"))
    #: Mined rows: ``{"users": n, "count": n, "window_days": n, "min_distinct_users": n, "last_seen": iso}``.
    evidence: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        UniqueConstraint("item_id", "position", name="uq_knowledge_item_follow_ups_item_position"),
        Index("idx_knowledge_item_follow_ups_item", "item_id"),
        Index("ix_knowledge_item_follow_ups_applies_to", "applies_to", postgresql_using="gin"),
    )
```

Add `KnowledgeItemFollowUp` to the import list in `src/models/__init__.py`.

- [ ] **Step 4: The migration**

```python
# migrations/versions/0123_knowledge_item_follow_ups.py
"""knowledge_item_follow_ups — follow-up prompts a knowledge item offers.

Slice 2 of docs/superpowers/specs/2026-09-16-next-actions-memory-loop-
design.md. PG-ONLY (A3 ratchet): Alembic-only, no ``src/db.py`` step, no
DuckDB repository sibling. The GIN index serves the ``applies_to ?| refs``
overlap the serving query runs on every finished chat turn.

Revision ID: 0123_knowledge_item_follow_ups
Revises: 0122_session_facets
Create Date: 2026-09-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0123_knowledge_item_follow_ups"
down_revision: str | None = "0122_session_facets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "knowledge_item_follow_ups"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE in set(insp.get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("item_id", sa.String(), sa.ForeignKey("knowledge_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("applies_to", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("source", sa.String(), nullable=False, server_default=sa.text("'authored'")),
        sa.Column("evidence", postgresql.JSONB(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("item_id", "position", name="uq_knowledge_item_follow_ups_item_position"),
    )
    op.create_index("idx_knowledge_item_follow_ups_item", _TABLE, ["item_id"])
    op.create_index("ix_knowledge_item_follow_ups_applies_to", _TABLE, ["applies_to"], postgresql_using="gin")


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE not in set(insp.get_table_names()):
        return
    existing = {ix["name"] for ix in insp.get_indexes(_TABLE)}
    for name in ("ix_knowledge_item_follow_ups_applies_to", "idx_knowledge_item_follow_ups_item"):
        if name in existing:
            op.drop_index(name, table_name=_TABLE)
    op.drop_table(_TABLE)
```

Append `0123_knowledge_item_follow_ups` to `migrations/shipped_revision_ids.txt`.

- [ ] **Step 5: The repository**

```python
# src/repositories/knowledge_follow_ups_pg.py
"""Postgres-only repository for ``knowledge_item_follow_ups`` (spec 2026-09-16 §2.1).

No DuckDB sibling (A3 PG-first ratchet); ``knowledge_follow_ups_repo()``
raises ``RequiresPostgresBackend`` on the frozen backend. The visibility
predicate in :meth:`match` is the one ``KnowledgePgRepository.list_items``
applies — audience NULL/'all'/one of the caller's ``group:`` tokens, or an
item in a granted memory domain — so a follow-up is never served where its
item would not be.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_DOMAIN_SEP = "\x1f"


def _as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    try:
        parsed = json.loads(v)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _as_dict(v) -> Optional[dict]:
    if v is None:
        return None
    if isinstance(v, dict):
        return v
    try:
        parsed = json.loads(v)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


class KnowledgeFollowUpsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @staticmethod
    def _row(r) -> Dict[str, Any]:
        d = dict(r)
        d["applies_to"] = _as_list(d.get("applies_to"))
        d["evidence"] = _as_dict(d.get("evidence"))
        return d

    def list_for_items(self, item_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        if not item_ids:
            return {}
        keys, params = [], {}
        for i, iid in enumerate(item_ids):
            keys.append(f":i{i}")
            params[f"i{i}"] = iid
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, item_id, position, text, applies_to, source, evidence, created_by, created_at, updated_at "
                    f"FROM knowledge_item_follow_ups WHERE item_id IN ({','.join(keys)}) ORDER BY item_id, position"
                ),
                params,
            ).mappings().all()
        out: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["item_id"], []).append(self._row(r))
        return out

    def replace_for_item(
        self,
        item_id: str,
        follow_ups: List[Dict[str, Any]],
        *,
        created_by: Optional[str],
        source: str = "authored",
    ) -> int:
        now = datetime.now(timezone.utc)
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM knowledge_item_follow_ups WHERE item_id = :item_id"), {"item_id": item_id})
            for position, fu in enumerate(follow_ups):
                conn.execute(
                    sa.text(
                        "INSERT INTO knowledge_item_follow_ups "
                        "(id, item_id, position, text, applies_to, source, evidence, created_by, created_at, updated_at) "
                        "VALUES (:id, :item_id, :position, :text, CAST(:applies_to AS JSONB), :source, "
                        "CAST(:evidence AS JSONB), :created_by, :now, :now)"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "item_id": item_id,
                        "position": position,
                        "text": str(fu["text"]).strip(),
                        "applies_to": json.dumps(list(fu.get("applies_to") or [])),
                        "source": fu.get("source") or source,
                        "evidence": json.dumps(fu["evidence"]) if fu.get("evidence") is not None else None,
                        "created_by": created_by,
                        "now": now,
                    },
                )
        return len(follow_ups)

    def match(
        self,
        refs: List[str],
        *,
        user_groups: Optional[List[str]],
        granted_domains: Optional[List[str]],
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Offerable follow-ups whose ``applies_to`` overlaps ``refs``, best first:
        item confidence, then overlap count, then item recency."""
        if not refs:
            return []
        ref_keys, params = [], {"limit": limit}
        for i, ref in enumerate(refs):
            ref_keys.append(f":r{i}")
            params[f"r{i}"] = ref
        where = [
            "(k.status = 'approved' OR k.is_required = TRUE)",
            "(k.is_personal = FALSE OR k.is_personal IS NULL)",
            f"f.applies_to ?| ARRAY[{','.join(ref_keys)}]",
        ]
        if user_groups is not None:
            visibility = ["k.audience IS NULL", "k.audience = 'all'"]
            if user_groups:
                g_keys = []
                for i, g in enumerate(user_groups):
                    g_keys.append(f":g{i}")
                    params[f"g{i}"] = g
                visibility.append(f"k.audience IN ({','.join(g_keys)})")
            if granted_domains:
                d_keys = []
                for i, d in enumerate(granted_domains):
                    d_keys.append(f":d{i}")
                    params[f"d{i}"] = d
                visibility.append(
                    "EXISTS (SELECT 1 FROM knowledge_item_domains kid WHERE kid.item_id = k.id "
                    f"AND kid.domain_id IN ({','.join(d_keys)}))"
                )
            where.append("(" + " OR ".join(visibility) + ")")
        sql = (
            "SELECT f.id, f.item_id, f.position, f.text, f.applies_to, f.source, f.evidence, f.created_by, "
            "f.created_at, f.updated_at, k.title AS item_title, k.confidence AS item_confidence, "
            "k.status AS item_status, "
            f"(SELECT COUNT(*) FROM jsonb_array_elements_text(f.applies_to) e WHERE e IN ({','.join(ref_keys)})) AS overlap, "
            "COALESCE((SELECT string_agg(md.name, :sep ORDER BY md.name) FROM knowledge_item_domains kid "
            "JOIN memory_domains md ON md.id = kid.domain_id WHERE kid.item_id = k.id), '') AS domain_names "
            "FROM knowledge_item_follow_ups f JOIN knowledge_items k ON k.id = f.item_id "
            "WHERE " + " AND ".join(where) + " "
            "ORDER BY k.confidence DESC NULLS LAST, overlap DESC, k.updated_at DESC NULLS LAST, f.position ASC "
            "LIMIT :limit"
        )
        params["sep"] = _DOMAIN_SEP
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        out = []
        for r in rows:
            d = self._row(r)
            names = d.pop("domain_names", "") or ""
            d["domains"] = [n for n in names.split(_DOMAIN_SEP) if n]
            d["overlap"] = int(d.get("overlap") or 0)
            out.append(d)
        return out
```

Registry (`src/repositories/__init__.py`): entry `"knowledge_follow_ups": {PG: ("src.repositories.knowledge_follow_ups_pg", "KnowledgeFollowUpsPgRepository")},` next to `"knowledge"`; factory

```python
def knowledge_follow_ups_repo() -> Any:
    """Postgres-only (spec 2026-09-16 §2.1) — RequiresPostgresBackend on DuckDB."""
    return _build("knowledge_follow_ups")
```

next to `knowledge_repo`; add `"knowledge_follow_ups_repo"` to `__all__` and to every roster where `"session_facets_repo"` is listed. If `_build`'s error message does not name the feature, wrap: catch `RequiresPostgresBackend` and re-raise `RequiresPostgresBackend("knowledge follow-ups")` — the test asserts the word "follow-up" in the message.

- [ ] **Step 6: Run the repo test, the registry ratchets and the round-trip**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/db_pg/test_knowledge_follow_ups_pg.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/db_pg/test_alembic_roundtrip.py tests/db_pg/test_alembic_skeleton.py -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/models/knowledge.py src/models/__init__.py migrations/versions/0123_knowledge_item_follow_ups.py migrations/shipped_revision_ids.txt src/repositories/knowledge_follow_ups_pg.py src/repositories/__init__.py tests/db_pg/test_knowledge_follow_ups_pg.py
git commit -m "feat(memory): knowledge_item_follow_ups table and Postgres-only repo"
```

---

### Task 7: Authoring follow-ups — PATCH, list rows, admin modal, domain page, CLI

**Files:**
- Modify: `app/api/memory.py` (`PatchItemRequest` ~line 225; `admin_patch_item` ~line 1425; `list_knowledge` payload ~line 430; `admin_pending` ~line 1090)
- Modify: `app/web/templates/admin_corporate_memory.html` (edit modal markup after the Tags label ~line 1690; `openEditItemModal` ~line 3112; `submitEditItem` ~line 3340; review card badges ~line 3779; detail rows ~line 3911; filter options ~lines 1461 and 1568)
- Modify: `app/web/templates/memory_domain_detail.html` (~line 130, under `.memory-item__content`)
- Modify: `cli/commands/memory_admin.py` (`edit`, ~line 100)
- Modify: `docs/api-reference.md` (prose near the `/api/memory/admin/{item_id}` mention)
- Test: `tests/test_memory_follow_ups_api.py`, `tests/test_cli_memory_admin_follow_ups.py`, `tests/test_admin_corporate_memory_follow_ups_ui.py`

**Interfaces:**
- Consumes: `knowledge_follow_ups_repo()` (Task 6); `src.next_actions.validate_follow_ups`, `parse_follow_up_line`, `format_follow_up_line`.
- Produces: `PatchItemRequest.follow_ups: Optional[List[FollowUpIn]]`; `app.api.memory._attach_follow_ups(items: list[dict]) -> list[dict]` (adds `follow_ups: list[dict]` to each item, `[]` on DuckDB); JS `parseFollowUpLines(raw) -> Array<{text, applies_to}>` and `formatFollowUpLines(list) -> string` in the admin template; CLI options `--follow-up` (repeatable) and `--clear-follow-ups`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_memory_follow_ups_api.py
"""Follow-ups on the memory item PATCH and list reads (spec 2026-09-16 §2.2)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_item(c: TestClient, token: str) -> str:
    r = c.post("/api/memory", json={"title": "T", "content": "C", "category": "workflow"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_patch_with_follow_ups_is_a_typed_501_on_duckdb_before_any_write(seeded_app):
    c: TestClient = seeded_app["client"]
    item_id = _create_item(c, seeded_app["admin_token"])
    r = c.patch(
        f"/api/memory/admin/{item_id}",
        json={"title": "Changed", "follow_ups": [{"text": "Trend", "applies_to": ["metric:revenue/mrr"]}]},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"
    items = c.get("/api/memory", params={"status_filter": "all"}, headers=_auth(seeded_app["admin_token"])).json()["items"]
    assert next(i for i in items if i["id"] == item_id)["title"] == "T", "nothing was written before the gate"


def test_patch_without_follow_ups_still_works_on_duckdb(seeded_app):
    c: TestClient = seeded_app["client"]
    item_id = _create_item(c, seeded_app["admin_token"])
    r = c.patch(f"/api/memory/admin/{item_id}", json={"title": "Changed"}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text


def test_list_rows_carry_an_empty_follow_ups_list_on_duckdb(seeded_app):
    c: TestClient = seeded_app["client"]
    _create_item(c, seeded_app["admin_token"])
    items = c.get("/api/memory", headers=_auth(seeded_app["admin_token"])).json()["items"]
    assert items and all(i["follow_ups"] == [] for i in items)
    pending = c.get("/api/memory/admin/pending", headers=_auth(seeded_app["admin_token"])).json()["items"]
    assert all(i["follow_ups"] == [] for i in pending)


@pytest.mark.parametrize(
    "bad",
    [
        [{"text": "", "applies_to": []}],
        [{"text": "x" * 201, "applies_to": []}],
        [{"text": "ok", "applies_to": ["nonsense"]}],
        [{"text": f"q{i}", "applies_to": []} for i in range(13)],
    ],
)
def test_malformed_follow_ups_are_a_422(seeded_app, bad):
    c: TestClient = seeded_app["client"]
    item_id = _create_item(c, seeded_app["admin_token"])
    r = c.patch(f"/api/memory/admin/{item_id}", json={"follow_ups": bad}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 422, r.text
```

```python
# tests/test_cli_memory_admin_follow_ups.py
"""`agnes admin memory edit --follow-up` — the line grammar reaches the PATCH."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from typer.testing import CliRunner

import cli.commands.memory_admin as mod


def _resp(status_code: int, body: dict):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


def test_follow_up_lines_are_parsed_into_the_patch_body(monkeypatch):
    patch = MagicMock(return_value=_resp(200, {"id": "km_1", "updated": ["follow_ups"]}))
    monkeypatch.setattr(mod, "api_patch", patch)
    result = CliRunner().invoke(
        mod.memory_admin_app,
        ["edit", "km_1", "--follow-up", "Compare margin by country @ table:fin_revenue, table:fin_margin", "--follow-up", "Trend"],
    )
    assert result.exit_code == 0, result.output
    patch.assert_called_once_with(
        "/api/memory/admin/km_1",
        json={
            "follow_ups": [
                {"text": "Compare margin by country", "applies_to": ["table:fin_revenue", "table:fin_margin"]},
                {"text": "Trend", "applies_to": []},
            ]
        },
    )


def test_clear_follow_ups_sends_an_empty_list(monkeypatch):
    patch = MagicMock(return_value=_resp(200, {"id": "km_1", "updated": ["follow_ups"]}))
    monkeypatch.setattr(mod, "api_patch", patch)
    result = CliRunner().invoke(mod.memory_admin_app, ["edit", "km_1", "--clear-follow-ups"])
    assert result.exit_code == 0, result.output
    patch.assert_called_once_with("/api/memory/admin/km_1", json={"follow_ups": []})


def test_a_bad_ref_fails_before_any_request(monkeypatch):
    patch = MagicMock()
    monkeypatch.setattr(mod, "api_patch", patch)
    result = CliRunner().invoke(mod.memory_admin_app, ["edit", "km_1", "--follow-up", "Trend @ bogus"])
    assert result.exit_code == 2
    patch.assert_not_called()
```

```python
# tests/test_admin_corporate_memory_follow_ups_ui.py
"""Structural pins for the follow-ups field in the admin memory UI."""

from __future__ import annotations

from pathlib import Path

TEMPLATE = Path("app/web/templates/admin_corporate_memory.html")


def test_edit_modal_has_a_follow_ups_field_round_tripped_by_open_and_save():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert 'id="editItemFollowUps"' in html
    open_fn = html[html.index("function openEditItemModal") : html.index("function tagWidgetInit")]
    assert "formatFollowUpLines(item.follow_ups" in open_fn
    save_fn = html[html.index("async function submitEditItem") : html.index("async function loadReviewQueue")]
    assert "parseFollowUpLines(" in save_fn and "body.follow_ups" in save_fn


def test_source_type_labels_and_filters_know_chat_follow_ups():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert "chat_follow_up" in html
    assert html.count('<option value="chat_follow_up">') == 2, "both source filters offer it"
    assert "SOURCE_TYPE_LABELS" in html and "sourceTypeLabel(item.source_type)" in html
```

- [ ] **Step 2: Run them to verify they fail**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_memory_follow_ups_api.py tests/test_cli_memory_admin_follow_ups.py tests/test_admin_corporate_memory_follow_ups_ui.py -q`
Expected: FAIL (the PATCH ignores `follow_ups` and answers 200; no `follow_ups` key in rows; CLI `No such option`; template pins missing)

- [ ] **Step 3: The API** (`app/api/memory.py`)

Imports: `from src.next_actions import validate_follow_ups` and add `knowledge_follow_ups_repo` to the `from src.repositories import (...)` block; `from src.repository_errors import RequiresPostgresBackend`.

Request model:

```python
class FollowUpIn(BaseModel):
    text: str
    applies_to: List[str] = Field(default_factory=list)


class PatchItemRequest(BaseModel):
    ...  # existing fields unchanged
    follow_ups: Optional[List[FollowUpIn]] = None

    @field_validator("follow_ups")
    @classmethod
    def _validate_follow_ups(cls, v):
        if v is None:
            return v
        try:
            return [FollowUpIn(**fu) for fu in validate_follow_ups([f.model_dump() for f in v])]
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
```

In `admin_patch_item`, right after `updates = request.model_dump(exclude_unset=True)`:

```python
    # Follow-ups live in their own Postgres-only table. Resolve the repo FIRST
    # when they were supplied, so a DuckDB-backed instance answers the typed
    # 501 before any other field of this PATCH is written.
    follow_ups = updates.pop("follow_ups", None)
    follow_ups_repo = knowledge_follow_ups_repo() if follow_ups is not None else None
```

change the early return to `if not updates and domain_ids is None and follow_ups is None:`, and after the junction write:

```python
    if follow_ups_repo is not None:
        follow_ups_repo.replace_for_item(item_id, follow_ups, created_by=user["email"], source="authored")
        audit_keys.append("follow_ups")
```

(`audit_keys` is built from `updates.keys()` after the pop, so add `follow_ups` explicitly as `domain_ids` is.)

The read side — one helper, used by `list_knowledge` (on `payload["items"]` before the return) and `admin_pending` (on `items`):

```python
def _attach_follow_ups(items: List[dict]) -> List[dict]:
    """Bulk-attach ``follow_ups`` to item rows; ``[]`` everywhere on a
    DuckDB-backed instance (the table is Postgres-only) or on a failed read
    — a list view must not 500 because a side table blinked."""
    ids = [it["id"] for it in items if it.get("id")]
    by_item: dict = {}
    if ids:
        try:
            by_item = knowledge_follow_ups_repo().list_for_items(ids)
        except RequiresPostgresBackend:
            by_item = {}
        except Exception:
            logger.exception("knowledge follow-ups read failed; serving items without them")
            by_item = {}
    for it in items:
        it["follow_ups"] = [
            {"text": f["text"], "applies_to": f["applies_to"], "source": f["source"], "evidence": f.get("evidence")}
            for f in by_item.get(it.get("id"), [])
        ]
    return items
```

- [ ] **Step 4: The admin modal and cards** (`admin_corporate_memory.html`)

Markup, after the Tags `</label>` in the edit modal:

```html
<label style="display:flex; flex-direction:column; gap:4px;">
  <span style="font-size:12px; color:var(--text-muted);">Follow-ups <span style="color:var(--text-secondary);">(one per line: <code>prompt @ table:id, metric:id</code>)</span></span>
  <textarea id="editItemFollowUps" rows="3" placeholder="Compare margin by country @ table:fin_revenue"
            style="padding:6px; border:1px solid var(--border); border-radius:var(--radius-sm); background:var(--bg); color:var(--text);"></textarea>
</label>
```

JS helpers (next to `tagWidgetInit`):

```js
const FOLLOW_UP_SEP = ' @ ';
const FOLLOW_UP_REF_RE = /^(table|metric|glossary|document):.+$/;
function parseFollowUpLines(raw) {
  const out = [];
  for (const line of (raw || '').split('\n')) {
    const s = line.trim();
    if (!s) continue;
    let text = s, refsPart = '';
    const at = s.indexOf(FOLLOW_UP_SEP);
    if (at >= 0) { text = s.slice(0, at).trim(); refsPart = s.slice(at + FOLLOW_UP_SEP.length); }
    if (!text) throw new Error(`Follow-up line "${s}" has no prompt before " @ "`);
    const applies_to = refsPart.split(',').map(r => r.trim()).filter(Boolean);
    for (const r of applies_to) if (!FOLLOW_UP_REF_RE.test(r)) throw new Error(`"${r}" is not a typed ref (table:, metric:, glossary:, document:)`);
    out.push({ text, applies_to });
  }
  return out;
}
function formatFollowUpLines(list) {
  return (list || []).map(f => (f.applies_to && f.applies_to.length) ? `${f.text}${FOLLOW_UP_SEP}${f.applies_to.join(', ')}` : f.text).join('\n');
}
const SOURCE_TYPE_LABELS = {
  chat_follow_up: 'Chat follow-ups',
  user_verification: 'Verified (from sessions)',
  claude_local_md: 'CLAUDE.local.md',
  session_transcript: 'Session transcript',
  admin_mandate: 'Admin',
};
function sourceTypeLabel(v) { return SOURCE_TYPE_LABELS[v] || v; }
```

`openEditItemModal`: `document.getElementById('editItemFollowUps').value = formatFollowUpLines(item.follow_ups);`

`submitEditItem`, before the `fetch`:

```js
        let followUps;
        try {
            followUps = parseFollowUpLines(document.getElementById('editItemFollowUps').value);
        } catch (e) {
            showToast(e.message, 'error');
            return;
        }
        body.follow_ups = followUps;
```

Badges: replace `${escapeHtml(item.source_type)}` with `${escapeHtml(sourceTypeLabel(item.source_type))}` at both sites (card badge and detail row). Under the card's content, when `item.follow_ups && item.follow_ups.length`, render `<ul class="km-follow-ups">` with one `<li>` per follow-up: `${escapeHtml(f.text)}` plus `<small>${escapeHtml(f.applies_to.join(', '))}</small>` and, for mined rows, `<small>${f.evidence.users} readers · ${f.evidence.count} accepts</small>`. Add `<option value="chat_follow_up">Chat follow-ups</option>` to both source filters.

`memory_domain_detail.html`, under `<div class="memory-item__content">{{ it.content }}</div>`:

```html
{% if it.follow_ups %}
<ul class="memory-item__follow-ups">
  {% for fu in it.follow_ups %}<li>{{ fu.text }}{% if fu.applies_to %} <small>{{ fu.applies_to | join(', ') }}</small>{% endif %}</li>{% endfor %}
</ul>
{% endif %}
```

and make the route that renders it pass items through `_attach_follow_ups` (find the handler in `app/web/router.py` — `memory_domain_detail`, ~line 7079 — and call `from app.api.memory import _attach_follow_ups` on its item list).

- [ ] **Step 5: The CLI** (`cli/commands/memory_admin.py` `edit`)

Add options and body handling:

```python
    follow_up: list[str] = typer.Option([], "--follow-up", help='Replace follow-ups (repeatable): "<prompt> @ <ref>, <ref>"'),
    clear_follow_ups: bool = typer.Option(False, "--clear-follow-ups", help="Remove every follow-up"),
```

```python
    if clear_follow_ups:
        body["follow_ups"] = []
    elif follow_up:
        from src.next_actions import parse_follow_up_line

        try:
            body["follow_ups"] = [parse_follow_up_line(line) for line in follow_up]
        except ValueError as exc:
            typer.echo(f"--follow-up: {exc}", err=True)
            raise typer.Exit(2)
```

Extend the `nothing_to_do` check with `and not follow_up and not clear_follow_ups` and the help text with `--follow-up/--clear-follow-ups`.

- [ ] **Step 6: Docs** — in `docs/api-reference.md`, near the `/api/memory/admin/{item_id}` mention, add:

```markdown
`PATCH /api/memory/admin/{item_id}` also accepts `follow_ups` — a replace-all
list of `{text, applies_to}` where `applies_to` holds typed catalog refs
(`table:<id>`, `metric:<id>`, `glossary:<term>`, `document:<name>`), at most
12 entries of 200 characters. They are the prompts the web chat offers as a
"memory" chip under an answer whose `sources` block cites one of the refs
(spec `docs/superpowers/specs/2026-09-16-next-actions-memory-loop-design.md`).
Postgres-only: supplying `follow_ups` on a DuckDB-backed instance is the typed
`501`, raised before any other field is written. List reads carry
`follow_ups` on every item (`[]` on DuckDB).
```

- [ ] **Step 7: Run the tests**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_memory_follow_ups_api.py tests/test_cli_memory_admin_follow_ups.py tests/test_admin_corporate_memory_follow_ups_ui.py tests/test_corporate_memory_page.py tests/test_api_docs_coverage.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add app/api/memory.py app/web/templates/admin_corporate_memory.html app/web/templates/memory_domain_detail.html app/web/router.py cli/commands/memory_admin.py docs/api-reference.md tests/test_memory_follow_ups_api.py tests/test_cli_memory_admin_follow_ups.py tests/test_admin_corporate_memory_follow_ups_ui.py
git commit -m "feat(memory): author follow-ups on a knowledge item — PATCH, admin modal, CLI"
```

---

### Task 8: Serving a memory follow-up under a turn

**Files:**
- Create: `app/services/chat_reach.py`; Modify: `app/web/router.py` (`_chat_queryable_tables`, ~line 14186 → delegate)
- Create: `app/chat/next_actions_memory.py`
- Modify: `app/api/chat.py` (`_memory_offers_for_turn` from Task 3; new GET route)
- Modify: `src/audit_posture.py` (`READ_POSTURE` next to `"GET /api/chat/sessions/{chat_id}/messages"`), `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`), `tests/db_pg/test_endpoints_smoke.py`, `docs/api-reference.md`
- Test: `tests/test_chat_next_actions_memory.py`, `tests/test_chat_next_actions_accept_api.py` (extend), `tests/test_web_chat_empty_state.py` (unchanged — it must still pass after the router edit)

**Interfaces:**
- Consumes: `knowledge_follow_ups_repo().match(...)` (Task 6); `app.api.knowledge_search._resolve_knowledge_grants(user)`; `agents_repo().get_by_id(agent_id)` / `.get_scope(agent_id)`; `app.chat.sources.extract_block`, `parse_claims`; `src.next_actions.claims_to_refs`, `normalize_suggestion`, `extract_next_actions`, `parse_ref`.
- Produces: `app.services.chat_reach.queryable_tables(*, user: dict, conn) -> set[str] | None`;
  `app.chat.next_actions_memory.follow_ups_for_turn(*, message, session, user, conn, repo, limit: int = 1, scope_resolver=None, reach_resolver=None) -> list[dict]` — each `{"text", "item_id", "item_title", "domains", "applies_to"}`;
  `GET /api/chat/sessions/{chat_id}/next-actions/memory?turn_id=` → `{"follow_ups": [...]}`; emits `chat.next_action.offer`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_chat_next_actions_memory.py
"""``follow_ups_for_turn`` — the serving rule (spec 2026-09-16 §2.3), with the
repo, the grants and the reach injected."""

from __future__ import annotations

from datetime import datetime, timezone

from app.chat.next_actions_memory import follow_ups_for_turn
from app.chat.types import ChatMessage

ANSWER = (
    "Revenue by country.\n\n```next_actions\n- Compare margin by country\n- Chart the trend\n```\n\n"
    "```sources\ntable: fin_revenue\nmetric: revenue/mrr\nassumption: EUR | origin: user | why: you asked in EUR\n```\n"
)


def _msg(content=ANSWER):
    return ChatMessage(id="m1", session_id="s1", role="assistant", content=content, tool_calls=None, tokens_in=None,
                       tokens_out=None, model=None, created_at=datetime.now(timezone.utc), turn_id="t1")


class _Session:
    user_email = "a@x"
    agent_id = None


class _Repo:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def match(self, refs, *, user_groups, granted_domains, limit):
        self.calls.append({"refs": refs, "user_groups": user_groups, "granted_domains": granted_domains, "limit": limit})
        return list(self.rows)


def _row(text, applies_to, item_id="km_1", domains=("Finance",)):
    return {"text": text, "applies_to": applies_to, "item_id": item_id, "item_title": "T", "domains": list(domains), "overlap": 1}


def test_returns_the_best_follow_up_with_provenance_and_passes_refs_and_grants():
    repo = _Repo([_row("Compare with margin table", ["table:fin_revenue"])])
    got = follow_ups_for_turn(message=_msg(), session=_Session(), user={"id": "u1"}, conn=None, repo=repo,
                              scope_resolver=lambda user, session: (["group:finance"], ["dom1"]),
                              reach_resolver=lambda user, conn: {"fin_revenue"})
    assert got == [{"text": "Compare with margin table", "item_id": "km_1", "item_title": "T", "domains": ["Finance"], "applies_to": ["table:fin_revenue"]}]
    assert repo.calls[0]["refs"] == ["table:fin_revenue", "metric:revenue/mrr"], "assumptions are not refs"
    assert repo.calls[0]["user_groups"] == ["group:finance"] and repo.calls[0]["granted_domains"] == ["dom1"]


def test_no_sources_block_offers_nothing_without_touching_the_repo():
    repo = _Repo([_row("x", ["table:fin_revenue"])])
    assert follow_ups_for_turn(message=_msg("Hello."), session=_Session(), user={}, conn=None, repo=repo,
                               scope_resolver=lambda u, s: (None, None), reach_resolver=lambda u, c: None) == []
    assert repo.calls == []


def test_a_repeat_of_the_models_own_chip_is_dropped():
    repo = _Repo([_row("Compare margin by country!", ["table:fin_revenue"]), _row("Something else", ["table:fin_revenue"], item_id="km_2")])
    got = follow_ups_for_turn(message=_msg(), session=_Session(), user={}, conn=None, repo=repo,
                              scope_resolver=lambda u, s: (None, None), reach_resolver=lambda u, c: None)
    assert [g["item_id"] for g in got] == ["km_2"]


def test_a_follow_up_naming_an_unreachable_table_is_withheld():
    repo = _Repo([_row("Join margin", ["table:fin_revenue", "table:fin_margin"]), _row("Trend", ["metric:revenue/mrr"], item_id="km_2")])
    got = follow_ups_for_turn(message=_msg(), session=_Session(), user={}, conn=None, repo=repo,
                              scope_resolver=lambda u, s: (None, None), reach_resolver=lambda u, c: {"fin_revenue"})
    assert [g["item_id"] for g in got] == ["km_2"]
    # "could not tell" (None) gates nothing, as on the landing.
    got = follow_ups_for_turn(message=_msg(), session=_Session(), user={}, conn=None, repo=repo,
                              scope_resolver=lambda u, s: (None, None), reach_resolver=lambda u, c: None)
    assert [g["item_id"] for g in got] == ["km_1"]


def test_a_failed_scope_read_fails_closed():
    repo = _Repo([_row("x", ["table:fin_revenue"])])
    assert follow_ups_for_turn(message=_msg(), session=_Session(), user={}, conn=None, repo=repo,
                               scope_resolver=lambda u, s: None, reach_resolver=lambda u, c: None) == []


def test_limit_caps_the_result():
    repo = _Repo([_row("A", ["table:fin_revenue"]), _row("B", ["table:fin_revenue"], item_id="km_2")])
    assert len(follow_ups_for_turn(message=_msg(), session=_Session(), user={}, conn=None, repo=repo, limit=1,
                                   scope_resolver=lambda u, s: (None, None), reach_resolver=lambda u, c: None)) == 1


def test_agent_scope_narrows_the_domains(monkeypatch):
    from app.chat import next_actions_memory as mod

    class _Agents:
        def get_by_id(self, agent_id):
            return {"id": agent_id, "memory_mode": "selected"}

        def get_scope(self, agent_id):
            return [{"item_type": "memory_domain", "item_id": "dom_a"}, {"item_type": "data_package", "item_id": "p1"}]

    monkeypatch.setattr(mod, "agents_repo", lambda: _Agents())
    monkeypatch.setattr(mod, "_resolve_knowledge_grants", lambda user: (["group:x"], ["dom_a", "dom_b"]))

    class _S(_Session):
        agent_id = "ag1"

    assert mod.default_scope_resolver({"id": "u"}, _S()) == (["group:x"], ["dom_a"])
    monkeypatch.setattr(mod, "_resolve_knowledge_grants", lambda user: (None, None))
    assert mod.default_scope_resolver({"id": "u"}, _S()) == ([], ["dom_a"]), "an admin owner still only reaches the agent's domains"
```

Extend `tests/test_chat_next_actions_accept_api.py` with:

```python
def test_memory_source_is_verified_against_what_memory_would_serve(client, pg_faked, monkeypatch):
    chat_id = _create_session(client)
    monkeypatch.setattr("app.api.chat._memory_offers_for_turn", lambda request, chat_id, message, session, user: [("km_9", "Compare margin")])
    assert _accept(client, chat_id, source="memory", item_id="km_9", text="compare margin").status_code == 200
    assert pg_faked.events[-1]["props"]["item_id"] == "km_9"
    assert _accept(client, chat_id, source="memory", item_id="km_8", text="Compare margin").status_code == 400


def test_memory_endpoint_is_501_on_duckdb_and_serves_past_the_gate(client, pg_faked, monkeypatch):
    chat_id = _create_session(client)
    r = client.get(f"/api/chat/sessions/{chat_id}/next-actions/memory", params={"turn_id": "t1"})
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
    import app.api.chat as chat_api

    client.app.dependency_overrides[chat_api._follow_ups_repo] = lambda: object()
    monkeypatch.setattr(
        "app.api.chat.follow_ups_for_turn",
        lambda **kw: [{"text": "Compare margin", "item_id": "km_9", "item_title": "T", "domains": ["Finance"], "applies_to": ["table:fin_revenue"]}],
    )
    r = client.get(f"/api/chat/sessions/{chat_id}/next-actions/memory", params={"turn_id": "t1"})
    assert r.status_code == 200, r.text
    assert r.json() == {"follow_ups": [{"text": "Compare margin", "item_id": "km_9", "item_title": "T", "domains": ["Finance"]}]}
    offer = [e for e in pg_faked.events if e["event_type"] == "chat.next_action.offer"]
    assert len(offer) == 1 and offer[0]["props"]["item_id"] == "km_9" and offer[0]["props"]["source"] == "memory"
    assert client.get(f"/api/chat/sessions/{chat_id}/next-actions/memory", params={"turn_id": "elsewhere"}).status_code == 404
```

- [ ] **Step 2: Run them to verify they fail**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_memory.py tests/test_chat_next_actions_accept_api.py -q`
Expected: FAIL (`ModuleNotFoundError: app.chat.next_actions_memory`; 404 on the GET route)

- [ ] **Step 3: Extract the reach helper**

`app/services/chat_reach.py`:

```python
"""Query reach shared by the chat landing and the memory follow-up chip:
which tables this caller can QUERY right now — stack membership plus
connection readiness — not merely which they are granted."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def queryable_tables(*, user: dict, conn) -> set[str] | None:
    """Table ids the caller can query now. ``None`` means "could not tell" and
    gates nothing (the landing's rule: an empty row is the answer to a broken
    read only when the read said so)."""
    try:
        from app.services.admin_dashboard import readable_connection_ids
        from src.rbac import get_accessible_tables
        from src.repositories import table_registry_repo

        accessible = get_accessible_tables(user, conn)
        rows = table_registry_repo().list_all() or []
        readable = readable_connection_ids()
        ids = {r["id"] for r in rows} if accessible is None else set(accessible)
        unreadable = {r["id"] for r in rows if (r.get("connection_id") or "") and r["connection_id"] not in readable}
        return ids - unreadable
    except Exception:
        logger.exception("queryable-table lookup failed")
        return None
```

In `app/web/router.py`, replace the body of `_chat_queryable_tables` with a delegation that keeps the name (tests and callers reference it):

```python
def _chat_queryable_tables(*, user: dict, conn: duckdb.DuckDBPyConnection | None) -> set[str] | None:
    """See ``app.services.chat_reach.queryable_tables`` — moved there so the
    memory follow-up chip applies the same reach rule as the landing."""
    from app.services.chat_reach import queryable_tables

    return queryable_tables(user=user, conn=conn)
```

- [ ] **Step 4: The serving module**

```python
# app/chat/next_actions_memory.py
"""Which memory follow-up, if any, to offer under a finished chat turn
(spec 2026-09-16 §2.3). Pure over its injected collaborators so the rule is
testable without Postgres; the endpoint in app/api/chat.py wires the real
ones."""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from app.api.knowledge_search import _resolve_knowledge_grants
from app.chat.sources import extract_block, parse_claims
from src.next_actions import claims_to_refs, extract_next_actions, normalize_suggestion, parse_ref
from src.repositories import agents_repo

logger = logging.getLogger(__name__)

ScopeResolver = Callable[[dict, Any], Optional[tuple[Optional[list[str]], Optional[list[str]]]]]
ReachResolver = Callable[[dict, Any], Optional[set[str]]]

#: How many candidates to pull before the reach and repeat filters run.
_CANDIDATE_LIMIT = 10


def default_scope_resolver(user: dict, session: Any) -> Optional[tuple[Optional[list[str]], Optional[list[str]]]]:
    """``(user_groups, granted_domains)`` for the memory read — the bundle's
    own predicate, narrowed to the agent's memory scope when the session runs
    an agent with ``memory_mode == "selected"``. ``None`` = could not resolve
    → the caller offers nothing (fail closed)."""
    groups, domains = _resolve_knowledge_grants(user)
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return groups, domains
    agent = agents_repo().get_by_id(agent_id)
    if not agent:
        return None
    if (agent.get("memory_mode") or "all") != "selected":
        return groups, domains
    scoped = sorted({r["item_id"] for r in agents_repo().get_scope(agent_id) if r.get("item_type") == "memory_domain"})
    if domains is None:
        # An admin owner is not god-mode inside the agent: audience visibility
        # collapses to "everyone" and the domains are the agent's, no more.
        return [], scoped
    return groups, sorted(set(domains) & set(scoped))


def default_reach_resolver(user: dict, conn: Any) -> Optional[set[str]]:
    from app.services.chat_reach import queryable_tables

    return queryable_tables(user=user, conn=conn)


def follow_ups_for_turn(
    *,
    message: Any,
    session: Any,
    user: dict,
    conn: Any,
    repo: Any,
    limit: int = 1,
    scope_resolver: ScopeResolver | None = None,
    reach_resolver: ReachResolver | None = None,
) -> list[dict]:
    content = getattr(message, "content", None) or ""
    body = extract_block(content)
    if body is None:
        return []
    refs = claims_to_refs(parse_claims(body))
    if not refs:
        return []
    try:
        scope = (scope_resolver or default_scope_resolver)(user, session)
    except Exception:
        logger.exception("memory follow-up: scope resolution failed; offering nothing")
        return []
    if scope is None:
        return []
    user_groups, granted_domains = scope
    try:
        candidates = repo.match(refs, user_groups=user_groups, granted_domains=granted_domains, limit=_CANDIDATE_LIMIT)
    except Exception:
        logger.exception("memory follow-up: match failed; offering nothing")
        return []
    if not candidates:
        return []
    model_chips = {normalize_suggestion(t) for t in extract_next_actions(content)}
    reach: Optional[set[str]] = None
    reach_known = False
    out: list[dict] = []
    for c in candidates:
        if normalize_suggestion(c["text"]) in model_chips:
            continue
        tables = []
        for ref in c.get("applies_to") or []:
            try:
                kind, value = parse_ref(ref)
            except ValueError:
                continue
            if kind == "table":
                tables.append(value)
        if tables:
            if not reach_known:
                reach = (reach_resolver or default_reach_resolver)(user, conn)
                reach_known = True
            if reach is not None and not set(tables) <= reach:
                continue
        out.append(
            {
                "text": c["text"],
                "item_id": c["item_id"],
                "item_title": c.get("item_title") or "",
                "domains": list(c.get("domains") or []),
                "applies_to": list(c.get("applies_to") or []),
            }
        )
        if len(out) >= limit:
            break
    return out
```

- [ ] **Step 5: The endpoint and the accept branch** (`app/api/chat.py`)

Imports: `from app.chat.next_actions_memory import follow_ups_for_turn`, `from fastapi import Query` (extend the existing fastapi import), and `knowledge_follow_ups_repo` in the `src.repositories` import.

```python
def _follow_ups_repo() -> Any:
    """Resolved as a dependency: a DuckDB-backed instance answers the typed
    501 before the turn is even looked up (A3 PG-first ratchet)."""
    return knowledge_follow_ups_repo()


def _memory_offers_for_turn(request: Request, chat_id: str, message, session, user: dict) -> list[tuple[str | None, str]]:
    """``(item_id, text)`` pairs memory would serve under this turn — what a
    memory-sourced accept is verified against. Recomputed rather than stored:
    memory may have moved since the chip was drawn, so a few candidates are
    accepted, not only the single one served."""
    try:
        repo = knowledge_follow_ups_repo()
    except RequiresPostgresBackend:
        return []
    conn = getattr(request.state, "db", None)
    rows = follow_ups_for_turn(message=message, session=session, user=user, conn=conn, repo=repo, limit=5)
    return [(r["item_id"], r["text"]) for r in rows]


@router.get("/sessions/{chat_id}/next-actions/memory")
async def memory_next_actions(
    chat_id: str,
    request: Request,
    turn_id: str = Query(min_length=1, max_length=64),
    user: dict = Depends(require_chat_access),
    follow_ups_repo: Any = Depends(_follow_ups_repo),
):
    """At most one follow-up corporate memory offers under this turn (spec
    2026-09-16 §2.4): keyed on the answer's ``sources`` refs, filtered by the
    bundle's visibility predicate, the agent's memory scope, the caller's
    query reach, and deduplicated against the model's own chips. Empty when
    nothing qualifies — never an error the reader can see."""
    _reject_restricted_principal(user, "read memory suggestions")
    repo = _get_repo(request)
    s = repo.get_session(chat_id)
    if s is None or not _can_rate(repo, s, user):
        raise HTTPException(404)
    message = _assistant_message_for_turn_or_404(repo, chat_id, turn_id)
    conn = getattr(request.state, "db", None)
    rows = follow_ups_for_turn(message=message, session=s, user=user, conn=conn, repo=follow_ups_repo, limit=1)
    for r in rows:
        try:
            usage_repo().emit_server_event(
                event_type="chat.next_action.offer",
                user_id=user.get("id"),
                username=user.get("email") or "",
                props={"session_id": chat_id, "turn_id": turn_id, "text": r["text"], "source": "memory", "item_id": r["item_id"]},
            )
        except Exception:  # noqa: BLE001 - telemetry never breaks the read
            logger.warning("usage_events emit failed for chat.next_action.offer (session %s)", chat_id)
    return {
        "follow_ups": [
            {"text": r["text"], "item_id": r["item_id"], "item_title": r["item_title"], "domains": r["domains"]} for r in rows
        ]
    }
```

(Check how other chat routes obtain the DuckDB connection for `get_accessible_tables` — `_get_db` from `app.auth.dependencies` is imported at the top of `app/api/chat.py`; if `request.state.db` is not populated, add `conn: duckdb.DuckDBPyConnection = Depends(_get_db)` to the route signature and pass it instead.)

- [ ] **Step 6: Declare the route**

- `src/audit_posture.py` `READ_POSTURE`: `"GET /api/chat/sessions/{chat_id}/next-actions/memory": "exempt:ui_support",`
- `tests/test_documentation_api_triple_surface.py` `_EXEMPT`: `"/api/chat/sessions/{chat_id}/next-actions/memory": ("web-chat UI affordance keyed on the live turn id: the memory follow-up drawn under an answer; the same follow-ups are authored through PATCH /api/memory/admin/{item_id} with `agnes admin memory edit --follow-up`"),`
- `tests/db_pg/test_endpoints_smoke.py`: add `"GET /api/chat/sessions/{chat_id}/next-actions/memory",` to the justified list next to the accept route.
- `docs/api-reference.md`: inventory line `- /api/chat/sessions/{chat_id}/next-actions/memory` and a prose paragraph after the accept one:

```markdown
`GET /api/chat/sessions/{chat_id}/next-actions/memory?turn_id=` returns at most
one follow-up corporate memory offers under that turn, as `{follow_ups: [{text,
item_id, item_title, domains}]}` — keyed on the answer's `sources` refs and
gated by the memory bundle's own visibility predicate, the session agent's
memory scope, the caller's query reach, and deduplicated against the answer's
own chips. Empty when nothing qualifies. Writes one `chat.next_action.offer`
usage event per offered follow-up. Postgres-only (typed `501` on DuckDB).
```

- [ ] **Step 7: Run the tests and the gates**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_memory.py tests/test_chat_next_actions_accept_api.py tests/test_web_chat_empty_state.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add app/services/chat_reach.py app/web/router.py app/chat/next_actions_memory.py app/api/chat.py src/audit_posture.py tests/test_documentation_api_triple_surface.py tests/db_pg/test_endpoints_smoke.py docs/api-reference.md tests/test_chat_next_actions_memory.py tests/test_chat_next_actions_accept_api.py
git commit -m "feat(chat): serve one governed follow-up from corporate memory under a turn"
```

---

### Task 9: The memory chip in the web chat

**Files:**
- Modify: `app/web/static/js/chat.js` (`finalizeAssistantMessage` ~line 5917; the history-render chips at ~line 3863; a new `_loadMemoryFollowUp`)
- Test: `tests/test_chat_next_actions_signal_ui.py` (extend)

**Interfaces:**
- Consumes: `GET /api/chat/sessions/{chat_id}/next-actions/memory` (Task 8); `renderNextActions` object entries (Task 5); `api()` (returns the parsed JSON body — confirm at the tail of the helper, ~line 2190, before relying on it).
- Produces: `_loadMemoryFollowUp(article, modelActions)`.

- [ ] **Step 1: Write the failing pins** (append to `tests/test_chat_next_actions_signal_ui.py`)

```python
def test_the_memory_chip_is_fetched_after_finalize_and_after_a_reload_and_fails_silently():
    js = _js()
    fn = _code_only(_fn(js, "_loadMemoryFollowUp", "function renderNextActions"))
    assert "/next-actions/memory" in fn
    assert ".catch(" in fn or "catch (" in fn, "a suggestion that could not be fetched was never promised"
    assert "lastAssistantArticle" in fn, "the chip belongs only under the conversation's tail"
    assert 'source: "memory"' in fn and "badge:" in fn
    assert "showToast" not in fn and "setStatus" not in fn, "never a visible error"
    finalize = _fn(js, "finalizeAssistantMessage", "function _publishComposerHeight") if "function _publishComposerHeight" in js[js.index("function finalizeAssistantMessage"):] else js[js.index("function finalizeAssistantMessage"):]
    assert "_loadMemoryFollowUp(" in finalize[:4000]
    history = js[js.index("const lastTurnMsg = [...history]") : js.index("const lastTurnMsg = [...history]") + 1200]
    assert "_loadMemoryFollowUp(" in history


def test_the_badge_is_text_content_only():
    render = _code_only(_fn(_js(), "renderNextActions", "function _clearNextActions"))
    assert "b.textContent = badge" in render
    assert "innerHTML" not in render
```

- [ ] **Step 2: Run to verify it fails**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_signal_ui.py -q`
Expected: FAIL (`_loadMemoryFollowUp` not found)

- [ ] **Step 3: Implement** — directly above `function renderNextActions` (after the `_composerSeed` declaration):

```js
/** Ask memory for a follow-up under the turn `article` carries and, if one
 *  comes back, redraw the chips with it appended as a third, badged chip
 *  (spec 2026-09-16 §2.5). Silent on every failure: a suggestion that could
 *  not be fetched was never promised. Skipped when the conversation has moved
 *  on by the time the answer arrives. */
async function _loadMemoryFollowUp(article, modelActions) {
  const turnId = article && article.dataset && article.dataset.turnId;
  if (!turnId || !currentChatId) return;
  let data = null;
  try {
    data = await api(
      `/api/chat/sessions/${encodeURIComponent(currentChatId)}/next-actions/memory?turn_id=${encodeURIComponent(turnId)}`,
    );
  } catch (_) {
    return;
  }
  const fu = data && Array.isArray(data.follow_ups) ? data.follow_ups[0] : null;
  if (!fu || !fu.text || article !== lastAssistantArticle) return;
  const bubble = article.querySelector(".msg-bubble");
  if (!bubble) return;
  const badge = fu.domains && fu.domains.length ? `${fu.domains.join(", ")} memory` : "memory";
  renderNextActions(bubble, [...(modelActions || []), { text: fu.text, source: "memory", item_id: fu.item_id, badge }]);
}
```

In `finalizeAssistantMessage`, replace the chips line with:

```js
  const modelActions = extractNextActions(text).actions;
  renderNextActions(body.closest(".msg-bubble"), modelActions);
  attachMessageActions(article, stripNextActionsFence(text));
  _markLatestAssistant(article);
  _loadMemoryFollowUp(article, modelActions);
```

(and the same three-line shape at the other finalize call sites that render chips for a sealed tail — ~lines 6013 and 6039 — keeping `_markLatestAssistant` before the fetch so the tail check holds).

In the history render (the `lastTurnMsg` branch, ~line 3863):

```js
      const modelActions = extractNextActions(lastTurnMsg.content || "").actions;
      renderNextActions(lastAssistantArticle.querySelector(".msg-bubble"), modelActions);
      _loadMemoryFollowUp(lastAssistantArticle, modelActions);
```

- [ ] **Step 4: Run the pins and the existing chat.js suites**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_chat_next_actions_signal_ui.py tests/test_chat_next_actions_never_autosend.py tests/test_chat_tool_rendering_ui.py tests/test_chat_turn_tail_state_ui.py tests/test_chat_sources_ui.py -q`
Expected: PASS

- [ ] **Step 5: Commit and push slice 2**

```bash
git add app/web/static/js/chat.js tests/test_chat_next_actions_signal_ui.py
git commit -m "feat(chat): draw the memory follow-up as a badged third chip"
python scripts/verify_syncmap.py
git push origin zs/suggested-actions-corporate-memory-33a97e
```

---

### Task 10: The mining job (slice 3)

**Files:**
- Create: `app/worker/kinds_next_action_mining.py`
- Modify: `app/worker/kinds.py` (shim next to `_run_session_facets` ~line 1603; registration next to `session-facets` ~line 1999)
- Modify: `services/scheduler/__main__.py` (interval defaults dict ~line 179; `_ENQUEUE_BODIES` ~line 738; a `_next_action_mining_schedule()` next to `_session_facets_schedule`; the row in `build_jobs` after the facets rows ~line 1195)
- Modify: `services/corporate_memory/confidence.py` (`_BASE_CONFIDENCE` + the `configure()` docstring)
- Modify: `src/audit_posture.py` (`JOB_POSTURE`: `"next-action-mining": "job.run"` — every worker job kind must declare its audit posture; `tests/test_audit_nonhttp_posture.py` enforces it and CI caught the omission)
- Test: `tests/test_next_action_mining_worker.py`, `tests/test_scheduler_next_action_mining_row.py`, `tests/test_worker_kinds.py` (add the name to `_ALWAYS_REGISTERED`)

**Interfaces:**
- Consumes: `usage_repo().list_server_events` (Task 2); `chat_message_repo().assistant_message_for_turn` (Task 3); `knowledge_repo().get_by_id/create/update`; `knowledge_follow_ups_repo().replace_for_item` (Task 6); `services.corporate_memory.confidence.compute_confidence`; `src.next_actions`.
- Produces: `WINDOW_DAYS = 90`, `MIN_DISTINCT_USERS = 3`, `MAX_FOLLOW_UPS_PER_ITEM = 5`, `SOURCE_TYPE = "chat_follow_up"`, `proposal_item_id(ref: str) -> str`, `aggregate(events, load_message) -> dict[str, dict[str, Candidate]]`, `candidates_for(ref_counts, *, min_distinct_users) -> list[Candidate]`, `run_next_action_mining(payload: dict) -> dict`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_next_action_mining_worker.py
"""``next-action-mining`` (spec 2026-09-16 §3): accepted, unedited chips per
cited ref become pending knowledge items with follow-ups attached."""

from __future__ import annotations

from datetime import datetime, timezone

from app.chat.types import ChatMessage
from app.worker import kinds_next_action_mining as mod

ANSWER_A = "x\n\n```next_actions\n- Break it down by country\n- Chart it\n```\n\n```sources\ntable: fin_revenue\n```\n"
ANSWER_B = "y\n\n```next_actions\n- Break it down by country\n```\n\n```sources\ntable: fin_revenue\nmetric: revenue/mrr\n```\n"


def _msg(session_id, turn_id, content):
    return ChatMessage(id=f"{session_id}-{turn_id}", session_id=session_id, role="assistant", content=content, tool_calls=None,
                       tokens_in=None, tokens_out=None, model=None, created_at=datetime.now(timezone.utc), turn_id=turn_id)


_MESSAGES = {("s1", "t1"): _msg("s1", "t1", ANSWER_A), ("s2", "t1"): _msg("s2", "t1", ANSWER_B), ("s3", "t1"): _msg("s3", "t1", ANSWER_A)}


def _ev(user, session, text, *, edited=False, source="model"):
    return {"user_id": user, "username": f"{user}@x", "occurred_at": datetime(2026, 9, 10, tzinfo=timezone.utc),
            "props": {"session_id": session, "turn_id": "t1", "text": text, "edited": edited, "source": source}}


def _load(session_id, turn_id):
    return _MESSAGES.get((session_id, turn_id))


def test_aggregate_counts_distinct_users_per_ref_and_text_and_skips_edited():
    events = [
        _ev("u1", "s1", "Break it down by country"),
        _ev("u2", "s2", "break it down by COUNTRY"),
        _ev("u2", "s2", "Break it down by country"),
        _ev("u3", "s3", "Break it down by country", edited=True),
        _ev("u1", "s1", "Chart it"),
        _ev("u9", "s-missing", "Chart it"),
    ]
    agg = mod.aggregate(events, _load)
    c = agg["table:fin_revenue"]["break it down by country"]
    assert c.users == {"u1", "u2"} and c.count == 3
    assert c.display == "Break it down by country", "the most frequent spelling is shown"
    assert agg["metric:revenue/mrr"]["break it down by country"].users == {"u2"}
    assert agg["table:fin_revenue"]["chart it"].users == {"u1"}
    assert "s-missing" not in str(agg)


def test_candidates_apply_the_threshold_ordering_and_cap():
    counts = {
        "a": mod.Candidate(display="A", users={"u1", "u2", "u3"}, count=3),
        "b": mod.Candidate(display="B", users={"u1", "u2"}, count=9),
        "c": mod.Candidate(display="C", users={"u1", "u2", "u3", "u4"}, count=4),
    }
    got = mod.candidates_for(counts, min_distinct_users=3)
    assert [c.display for c in got] == ["C", "A"]
    assert [c.display for c in mod.candidates_for(counts, min_distinct_users=2)] == ["C", "B", "A"]
    many = {str(i): mod.Candidate(display=str(i), users={"u1", "u2", "u3"}, count=10 - i) for i in range(8)}
    assert len(mod.candidates_for(many, min_distinct_users=3)) == mod.MAX_FOLLOW_UPS_PER_ITEM


def test_proposal_id_is_stable_and_km_shaped():
    a = mod.proposal_item_id("table:fin_revenue")
    assert a == mod.proposal_item_id("table:fin_revenue") and a != mod.proposal_item_id("table:other")
    assert a.startswith("km_") and len(a) == 15


class _Knowledge:
    def __init__(self, existing=None):
        self.items = dict(existing or {})
        self.created, self.updated = [], []

    def get_by_id(self, item_id):
        return self.items.get(item_id)

    def create(self, **kw):
        self.created.append(kw)
        self.items[kw["id"]] = dict(kw)

    def update(self, item_id, **fields):
        self.updated.append((item_id, fields))
        self.items[item_id].update(fields)


class _FollowUps:
    def __init__(self):
        self.replaced = []

    def replace_for_item(self, item_id, rows, *, created_by, source):
        self.replaced.append((item_id, rows, created_by, source))
        return len(rows)


class _Usage:
    def __init__(self, events):
        self.events = events

    def list_server_events(self, event_type, since, *, limit=20000):
        assert event_type == "chat.next_action.accept"
        return self.events


class _Messages:
    def assistant_message_for_turn(self, session_id, turn_id):
        return _load(session_id, turn_id)


def _wire(monkeypatch, events, knowledge):
    fus = _FollowUps()
    monkeypatch.setattr(mod, "use_pg", lambda: True)
    monkeypatch.setattr(mod, "usage_repo", lambda: _Usage(events))
    monkeypatch.setattr(mod, "chat_message_repo", lambda: _Messages())
    monkeypatch.setattr(mod, "knowledge_repo", lambda: knowledge)
    monkeypatch.setattr(mod, "knowledge_follow_ups_repo", lambda: fus)
    return fus


def test_run_creates_a_pending_item_with_mined_follow_ups_and_no_user(monkeypatch):
    events = [_ev(u, s, "Break it down by country") for u, s in (("u1", "s1"), ("u2", "s2"), ("u3", "s3"))]
    knowledge = _Knowledge()
    fus = _wire(monkeypatch, events, knowledge)
    result = mod.run_next_action_mining({})
    assert result["created"] == 1 and result["updated"] == 0 and result["scanned_events"] == 3
    (created,) = knowledge.created
    assert created["status"] == "pending" and created["source_type"] == "chat_follow_up"
    assert created["category"] == "workflow" and created["entities"] == ["table:fin_revenue"]
    assert created.get("source_user") is None and "Break it down by country" in created["content"]
    assert created["confidence"] == 0.5
    (item_id, rows, created_by, source) = fus.replaced[0]
    assert item_id == mod.proposal_item_id("table:fin_revenue") and created_by is None and source == "mined"
    assert rows[0]["text"] == "Break it down by country" and rows[0]["applies_to"] == ["table:fin_revenue"]
    assert rows[0]["evidence"]["users"] == 3 and rows[0]["evidence"]["min_distinct_users"] == 3


def test_run_updates_a_pending_proposal_and_leaves_decided_ones_alone(monkeypatch):
    events = [_ev(u, s, "Break it down by country") for u, s in (("u1", "s1"), ("u2", "s2"), ("u3", "s3"))]
    pending_id = mod.proposal_item_id("table:fin_revenue")
    knowledge = _Knowledge({pending_id: {"id": pending_id, "status": "pending"}})
    fus = _wire(monkeypatch, events, knowledge)
    assert mod.run_next_action_mining({})["updated"] == 1 and knowledge.updated and fus.replaced
    knowledge = _Knowledge({pending_id: {"id": pending_id, "status": "approved"}})
    fus = _wire(monkeypatch, events, knowledge)
    result = mod.run_next_action_mining({})
    assert result["skipped"] == 1 and not knowledge.updated and not fus.replaced


def test_payload_can_lower_the_bar_for_a_manual_run(monkeypatch):
    events = [_ev("u1", "s1", "Chart it")]
    knowledge = _Knowledge()
    fus = _wire(monkeypatch, events, knowledge)
    assert mod.run_next_action_mining({})["created"] == 0
    result = mod.run_next_action_mining({"min_distinct_users": 1})
    assert result["created"] == 1 and result["min_distinct_users"] == 1
    assert fus.replaced[0][1][0]["evidence"]["min_distinct_users"] == 1


def test_run_is_a_noop_on_duckdb(monkeypatch):
    monkeypatch.setattr(mod, "use_pg", lambda: False)
    assert mod.run_next_action_mining({}) == {"skipped": "requires_postgres"}
```

```python
# tests/test_scheduler_next_action_mining_row.py
"""The ``next-action-mining`` enqueue row exists on Postgres only."""

from __future__ import annotations

_ROW = "next-action-mining"


def test_row_present_on_postgres(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _next_action_mining_schedule, build_jobs

    assert _next_action_mining_schedule() == "every 24h"
    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import _next_action_mining_schedule, build_jobs

    assert _next_action_mining_schedule() is None
    assert _ROW not in {j[0] for j in build_jobs()}


def test_env_override_changes_the_cadence(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setenv("SCHEDULER_NEXT_ACTION_MINING_INTERVAL", "3600")
    from services.scheduler.__main__ import _next_action_mining_schedule

    assert _next_action_mining_schedule() == "every 1h"
```

Add `"next-action-mining",` to `_ALWAYS_REGISTERED` in `tests/test_worker_kinds.py`.

- [ ] **Step 2: Run to verify they fail**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_next_action_mining_worker.py tests/test_scheduler_next_action_mining_row.py tests/test_worker_kinds.py -q`
Expected: FAIL (`ModuleNotFoundError`, `ImportError: _next_action_mining_schedule`, registry set mismatch)

- [ ] **Step 3: The job**

```python
# app/worker/kinds_next_action_mining.py
"""``next-action-mining`` — propose follow-ups from what readers actually
sent (spec 2026-09-16 §3).

Reads the window of ``chat.next_action.accept`` events, groups the UNEDITED
ones by the cited ref of the turn they were accepted under, and upserts one
PENDING knowledge item per ref that has a text three distinct readers took.
Deterministic, no LLM, idempotent: the item id is derived from the ref, a
re-run refreshes a still-pending proposal and never touches a decided one.
Registered unconditionally; a no-op on a DuckDB-backed instance.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Optional

from app.chat.sources import extract_block, parse_claims
from services.corporate_memory.confidence import compute_confidence
from src.next_actions import TEXT_MAX_CHARS, claims_to_refs, normalize_suggestion, parse_ref
from src.repositories import chat_message_repo, knowledge_follow_ups_repo, knowledge_repo, usage_repo, use_pg

logger = logging.getLogger(__name__)

WINDOW_DAYS = 90
MIN_DISTINCT_USERS = 3
MAX_FOLLOW_UPS_PER_ITEM = 5
ACCEPT_EVENT = "chat.next_action.accept"
SOURCE_TYPE = "chat_follow_up"
CATEGORY = "workflow"
TAG = "next-actions"


@dataclass
class Candidate:
    display: str
    users: set = field(default_factory=set)
    count: int = 0
    spellings: Counter = field(default_factory=Counter)
    last_seen: Optional[datetime] = None


def proposal_item_id(ref: str) -> str:
    """``km_`` + 12 hex — the shape every knowledge item id has — derived
    from the ref so a re-run finds its own proposal."""
    return "km_" + hashlib.sha1(f"next-action:{ref}".encode()).hexdigest()[:12]


def aggregate(events: list[dict], load_message: Callable[[str, str], Any]) -> dict[str, dict[str, Candidate]]:
    """``{typed ref: {normalised text: Candidate}}`` over unedited accepts."""
    out: dict[str, dict[str, Candidate]] = {}
    refs_cache: dict[tuple[str, str], list[str]] = {}
    for ev in events:
        p = ev.get("props") or {}
        if p.get("edited"):
            continue
        text = str(p.get("text") or "").strip()[:TEXT_MAX_CHARS]
        session_id, turn_id = p.get("session_id"), p.get("turn_id")
        if not text or not session_id or not turn_id:
            continue
        key = (session_id, turn_id)
        if key not in refs_cache:
            message = load_message(session_id, turn_id)
            body = extract_block(getattr(message, "content", None) or "") if message is not None else None
            refs_cache[key] = claims_to_refs(parse_claims(body)) if body else []
        norm = normalize_suggestion(text)
        for ref in refs_cache[key]:
            c = out.setdefault(ref, {}).setdefault(norm, Candidate(display=text))
            c.users.add(ev.get("user_id") or ev.get("username") or "?")
            c.count += 1
            c.spellings[text] += 1
            c.display = c.spellings.most_common(1)[0][0]
            seen = ev.get("occurred_at")
            if seen is not None and (c.last_seen is None or seen > c.last_seen):
                c.last_seen = seen
    return out


def candidates_for(ref_counts: dict[str, Candidate], *, min_distinct_users: int) -> list[Candidate]:
    qualifying = [c for c in ref_counts.values() if len(c.users) >= min_distinct_users]
    qualifying.sort(key=lambda c: (-len(c.users), -c.count, c.display))
    return qualifying[:MAX_FOLLOW_UPS_PER_ITEM]


def _content_for(ref: str, cands: list[Candidate], *, window_days: int) -> str:
    kind, value = parse_ref(ref)
    lines = [f"Follow-ups readers took after answers over {kind} `{value}` in the last {window_days} days:", ""]
    for c in cands:
        lines.append(f"- {c.display} — {len(c.users)} readers, {c.count} times")
    lines += ["", "Proposed by the next-action-mining job from accepted, unedited suggestion chips. Approve to offer "
              "these as memory follow-ups under answers that cite this source; edit the list first if some should not be offered."]
    return "\n".join(lines)


def run_next_action_mining(payload: dict) -> dict:
    if not use_pg():
        return {"skipped": "requires_postgres"}
    min_users = int((payload or {}).get("min_distinct_users") or MIN_DISTINCT_USERS)
    window_days = WINDOW_DAYS
    since = datetime.now(UTC) - timedelta(days=window_days)
    events = usage_repo().list_server_events(ACCEPT_EVENT, since)
    messages = chat_message_repo()
    agg = aggregate(events, messages.assistant_message_for_turn)
    knowledge = knowledge_repo()
    follow_ups = knowledge_follow_ups_repo()
    created = updated = skipped = 0
    refs_with_candidates = 0
    for ref, counts in sorted(agg.items()):
        cands = candidates_for(counts, min_distinct_users=min_users)
        if not cands:
            continue
        refs_with_candidates += 1
        item_id = proposal_item_id(ref)
        rows = [
            {
                "text": c.display,
                "applies_to": [ref],
                "evidence": {
                    "users": len(c.users),
                    "count": c.count,
                    "window_days": window_days,
                    "min_distinct_users": min_users,
                    "last_seen": c.last_seen.isoformat() if c.last_seen else None,
                },
            }
            for c in cands
        ]
        content = _content_for(ref, cands, window_days=window_days)
        existing = knowledge.get_by_id(item_id)
        if existing is None:
            kind, value = parse_ref(ref)
            knowledge.create(
                id=item_id,
                title=f"Follow-ups readers take after {kind} {value}",
                content=content,
                category=CATEGORY,
                tags=[TAG],
                status="pending",
                confidence=compute_confidence(SOURCE_TYPE),
                entities=[ref],
                source_type=SOURCE_TYPE,
                source_ref=f"next-action-mining:{ref}",
            )
            follow_ups.replace_for_item(item_id, rows, created_by=None, source="mined")
            created += 1
        elif (existing.get("status") or "") == "pending":
            knowledge.update(item_id, content=content)
            follow_ups.replace_for_item(item_id, rows, created_by=None, source="mined")
            updated += 1
        else:
            skipped += 1
    result = {
        "scanned_events": len(events),
        "refs_with_candidates": refs_with_candidates,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "min_distinct_users": min_users,
        "window_days": window_days,
    }
    logger.info("next-action-mining: %s", result)
    return result
```

`services/corporate_memory/confidence.py`: add `("chat_follow_up", None): 0.50,` to `_BASE_CONFIDENCE` and `chat_follow_up: 0.50` to the `base:` block of the `configure()` docstring.

`app/worker/kinds.py`:

```python
def _run_next_action_mining(payload: dict) -> dict:
    """``next-action-mining`` (spec 2026-09-16 §3) — lazy import, same
    posture as ``_run_session_facets``."""
    from app.worker.kinds_next_action_mining import run_next_action_mining

    return run_next_action_mining(payload)
```

and, after the `session-facets` registration:

```python
    register_kind(
        JobKind(
            # spec 2026-09-16 §3: deterministic, no LLM; the handler no-ops on
            # a DuckDB-backed instance, so registering unconditionally is safe.
            name="next-action-mining",
            handler=_run_next_action_mining,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
```

`services/scheduler/__main__.py`:

- interval defaults dict: `"SCHEDULER_NEXT_ACTION_MINING_INTERVAL": 24 * 60 * 60,` with the comment `# next-action-mining (spec 2026-09-16 §3): daily; deliberately NOT in the smallest min() below, same judgement as SESSION_FACETS.`
- `_ENQUEUE_BODIES["next-action-mining"] = {"kind": "next-action-mining", "idempotency_key": "next-action-mining"}`
- next to `_session_facets_schedule`:

```python
def _next_action_mining_schedule() -> "str | None":
    """Daily enqueue row for ``next-action-mining`` — Postgres only, because
    the job reads a Postgres-only signal and writes a Postgres-only table; on
    DuckDB the row is OMITTED rather than enqueued-and-no-oped."""
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no next-action-mining row")
        return None
    return _seconds_to_schedule(_read_positive_int("SCHEDULER_NEXT_ACTION_MINING_INTERVAL"))
```

- in `build_jobs`, after the chat facets row:

```python
    mining_sched = _next_action_mining_schedule()
    if mining_sched is not None:
        jobs.append(
            (
                "next-action-mining",
                mining_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["next-action-mining"],
            )
        )
```

- [ ] **Step 4: Run the tests**

Run: `/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_next_action_mining_worker.py tests/test_scheduler_next_action_mining_row.py tests/test_worker_kinds.py tests/test_scheduler_session_facets_rows.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/worker/kinds_next_action_mining.py app/worker/kinds.py services/scheduler/__main__.py services/corporate_memory/confidence.py tests/test_next_action_mining_worker.py tests/test_scheduler_next_action_mining_row.py tests/test_worker_kinds.py
git commit -m "feat(memory): next-action-mining job proposes follow-ups from accepted chips"
```

---

### Task 11: Docs, CHANGELOG fragment, web guide, final gates

**Files:**
- Create: `changelog.d/next-actions-memory-loop.md`
- Modify: `services/corporate_memory/README.md` (data model → supporting tables ~line 126; source baseline table ~line 141; a new `## Follow-ups` section before `## Agent integration`)
- Modify: `docs/observability.md` (a `### Suggested actions` subsection after `### Feedback`, ~line 259)
- Modify: `docs/architecture.md` (one paragraph in the chat section pointing at the spec)
- Modify: `app/initial_workspace_default/.claude/skills/agnes-web-guide/references/admin-pages.md` (the `/admin/corporate-memory` line, ~line 84)
- Test: `tests/test_changelog_integrity.py`, `tests/test_web_guide_skill_sync.py`, `scripts/verify_syncmap.py`

- [ ] **Step 1: The CHANGELOG fragment**

```markdown
### Added
- **Suggested-action chips are now measured.** Sending a suggestion the chat
  offered records a `chat.next_action.accept` usage event (which chip, which
  turn, edited or not, model- or memory-sourced — never the reader's own words);
  `GET /api/admin/telemetry/next-actions` and `agnes admin usage next-actions`
  report offered / accepted / edited per source. Postgres-only (typed 501 on
  DuckDB). Spec: `docs/superpowers/specs/2026-09-16-next-actions-memory-loop-design.md`.
- **Corporate memory can suggest the next step.** A knowledge item carries
  *follow-ups* — prompts that apply to typed catalog refs (`table:`, `metric:`,
  `glossary:`, `document:`) — authored in the admin item editor, through
  `PATCH /api/memory/admin/{id}` or `agnes admin memory edit --follow-up`. After
  an answer whose `sources` block cites one of them, the web chat offers at most
  one as a third chip with a provenance badge, filtered by the memory bundle's
  visibility rules and the reader's query reach.
- **Accepted suggestions feed the memory review queue.** The daily
  `next-action-mining` worker job proposes a pending knowledge item (source
  `chat_follow_up`) for every cited source where three different readers took
  the same follow-up in the last 90 days; an admin approves it and the chat
  starts serving it. Never auto-published. A manual enqueue may pass
  `{"min_distinct_users": 1}` to exercise the path on a small instance.
```

- [ ] **Step 2: README, observability, architecture, web guide**

`services/corporate_memory/README.md`:
- supporting tables block: add `knowledge_item_follow_ups — prompts an item offers under a chat answer that cites one of its refs (Postgres-only)`.
- source baseline table: row `| \`chat_follow_up\` | — | **0.50** |` with the note "mined from accepted suggestion chips; always queued for review".
- new section `## Follow-ups` (four short paragraphs): what a follow-up is, the `prompt @ ref, ref` grammar, the serving rule in one sentence with a pointer to the spec, and the mining job with its constants.

`docs/observability.md`, after `### Feedback`:

```markdown
### Suggested actions

Two server events on `usage_events` (`source='server'`): `chat.next_action.accept`
when a reader sends a suggestion chip (props: `session_id`, `turn_id`, `text`,
`source` model|memory, `item_id`, `edited`, `surface`) and
`chat.next_action.offer` when the chat serves a follow-up from corporate
memory (props: `session_id`, `turn_id`, `text`, `source: memory`, `item_id`).
The reader's own words are never recorded — only whether the chip text was
edited before sending. Read them with `GET /api/admin/telemetry/next-actions`
(`agnes admin usage next-actions`); the daily `next-action-mining` job turns
the accepts into pending knowledge items. Both are Postgres-only (the signal
keys on `turn_id`) and pruned by `retention.usage_events_days` like every
usage event.
```

`docs/architecture.md`: in the chat section, one paragraph: "The `next_actions` chips under an answer are measured and can be fed by corporate memory — see the follow-up loop spec (path)."

`admin-pages.md`: extend the `/admin/corporate-memory` line: "… and their content; a knowledge item's **Follow-ups** field (`prompt @ table:id, metric:id`) holds the prompts the chat offers as a memory chip under answers that cite those sources."

- [ ] **Step 3: Run the gates**

```bash
/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/test_changelog_integrity.py tests/test_web_guide_skill_sync.py tests/test_api_docs_coverage.py -q
python scripts/verify_syncmap.py
/Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```
Expected: all PASS; `verify_syncmap.py` reports no blocking row.

- [ ] **Step 4: Commit and push slice 3**

```bash
git add changelog.d/next-actions-memory-loop.md services/corporate_memory/README.md docs/observability.md docs/architecture.md app/initial_workspace_default/.claude/skills/agnes-web-guide/references/admin-pages.md
git commit -m "docs: next-actions ↔ corporate memory loop — changelog, memory README, observability"
git push origin zs/suggested-actions-corporate-memory-33a97e
```

Then: update the PR #2575 checklist and Linear TEAG-44 (branch, PR, CI state, next step), run `/agnes-review` on the diff `baaafe4a2...HEAD` and address findings; the PR stays **draft** until the chips have been clicked through on a dev instance.

---

## Self-review against the spec

| Spec section | Task |
|---|---|
| §1.1 client seed, edited flag, silent POST | 5 |
| §1.2 accept endpoint, verification, event, posture | 3 (+ 8 for memory-sourced accepts) |
| §1.3 offered — model from content, memory via `offer` event | 4, 8 |
| §1.4 telemetry read + CLI | 4 |
| §2.1 table, migration, repo, registry | 6 |
| §2.2 authoring — PATCH, lists, modal, domain page, CLI | 7 |
| §2.3 offerability rule (applies, served, completable, not a repeat) | 8 |
| §2.4 GET endpoint, 501 on DuckDB, offer event | 8 |
| §2.5 client rendering with badge | 5, 9 |
| §3.1 registration + schedule | 10 |
| §3.2 algorithm, constants, idempotency, payload override | 10 |
| §3.3 governance — confidence base, pending, no user, labels | 10, 7 |
| §4 security — verified text, RBAC, length caps | 1, 3, 6, 8 |
| §5 sync-map conventions | 3, 4, 6, 7, 8, 11 |
| §6 tests | every task |
| §7 rollout notes | PR body + Linear |

Type consistency checked: `follow_ups_for_turn` keyword signature is identical in Task 8's module, endpoint and tests; `list_server_events(event_type, since, *, limit)` matches Tasks 2, 4, 10; row dict keys of `match` (`text, item_id, item_title, domains, applies_to, overlap`) match Tasks 6 and 8; `renderNextActions` object entries (`text, source, item_id, badge`) match Tasks 5 and 9; `chat.next_action.accept` props are identical in Tasks 3, 4 and 10.
