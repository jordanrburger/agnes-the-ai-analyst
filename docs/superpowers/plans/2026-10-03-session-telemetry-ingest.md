# Session Telemetry Ingest Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Receive Claude Code and Codex sessions over OTLP, store them as one row per event in Postgres, and show them in the existing session overviews with their source.

**Architecture:** A pure core (`src/session_telemetry/`) turns OTLP protobuf and transcript lines into typed events with client-issued keys. One Postgres-only repository writes them idempotently into a session table and a month-partitioned event table. Later PRs add the HTTP routes and the projection that runs the existing usage code over the stored rows.

**Tech Stack:** Python 3.12, SQLAlchemy 2 + Alembic, Postgres 16 declarative partitioning, `opentelemetry-proto` (already a dependency), pytest with the `tests/db_pg` fixtures.

**Spec:** `docs/superpowers/specs/2026-10-03-session-telemetry-ingest-design.md`

This plan has three parts, one per pull request. Part 1 is written task by task and is what gets built first. Parts 2 and 3 are listed with their tasks, files and tests, and are expanded into the same step format when Part 1 has merged, because their code depends on names Part 1 fixes.

## Global Constraints

- Postgres only: new tables come from an Alembic revision, no `src/db.py` step, no DuckDB repository; the repository is registered `PG`-only in `src/repositories/__init__.py::_REGISTRY` and reached through its `*_repo()` factory.
- On a DuckDB app-state instance anything that resolves the new repository raises `RequiresPostgresBackend` (typed `501`).
- No comments in added or changed lines (Python, SQL, tests). Docstrings only where the program consumes them (route, MCP tool, CLI command).
- No customer, deployment or personal names, hostnames, paths or e-mails in anything committed, fixtures included. Use `example.com` and `/workspace`.
- New configuration values only as `instance.yaml` keys read through `get_value` on every call; no new environment variables. Part 1 adds none.
- Event keys: prompt `p:<prompt id>`, answer `m:<uuid>`, model call `u:<request id>`, tool call `t:<tool use id>`, tool result `r:<tool use id>`; a model call with no request id `u:h:<hash>`.
- `client_session_events` is partitioned by range on `part`, the first day of the month the session was first seen; `part` never changes for a session.
- Raw batches (`telemetry_batches`) are partitioned by day and kept 7 days.
- Body limit 8 MB after decompression; 8 requests processed at once per process; `503` with `Retry-After` after a 5 second wait (Part 2).
- Each PR adds one `changelog.d/<slug>.md` fragment.
- Locally run only the tests a diff touches (`.venv/bin/pytest <files> -q`, or `--lane impacted`); the full suite runs in CI on the draft PR.

## Review Focus

1. **The same event delivered twice, or out of order, or from two connections at once.** A person expects one row and unchanged totals. Pinned by the idempotency tests in Task 7.
2. **A Claude Code session that runs through an LLM proxy.** The client then sends no request id, and two model calls must still be two rows. Pinned by the proxy-key test in Task 2 and the mapper test in Task 4.
3. **A rejected tool call.** It exists only in traces, and the overview must still count it as a tool call and an error. Pinned by the rejected-call test in Task 4.
4. **A slash command prompt.** It has no message uuid, and the overview must still count the slash command. Pinned by the slash-command tests in Tasks 4 and 8.
5. **A session first seen at the end of a month.** Its later events arrive in the next month and must land in the session's original partition. Pinned by the month-boundary test in Task 7.

---

## File Structure (Part 1)

| File | Responsibility |
|---|---|
| `src/models/client_sessions.py` | SQLAlchemy models for the four new tables |
| `migrations/versions/0190_client_sessions.py` | creates them |
| `src/session_telemetry/__init__.py` | empty package marker |
| `src/session_telemetry/events.py` | `SessionEvent`, kinds, ranks, key helpers |
| `src/session_telemetry/otlp.py` | protobuf bytes to flat log records and spans |
| `src/session_telemetry/claude_code.py` | Claude Code log records and spans to events |
| `src/session_telemetry/codex.py` | Codex log records to events |
| `src/session_telemetry/transcript.py` | transcript lines (Claude Code, converted Codex) to events |
| `src/session_telemetry/legacy_turns.py` | stored rows back to transcript lines for the existing usage code |
| `src/repositories/client_sessions_pg.py` | writer and reader |
| `src/repositories/__init__.py` | registry entry and `client_sessions_repo()` |
| `src/models/__init__.py` | model import |
| `scripts/migrate_duckdb_to_pg/__init__.py` | composite keys of the new tables |
| `tests/fixtures/session_telemetry/` | captured, scrubbed telemetry and transcripts |
| `tests/test_session_telemetry_*.py` | pure-core tests |
| `tests/db_pg/test_client_sessions_pg.py` | repository tests |
| `changelog.d/session-telemetry-store.md` | fragment |

---

## Part 1 — Store, mappers, reader (PR 1)

### Task 1: Capture and scrub the test fixtures

The mapper and equivalence tests need a real session captured both ways, telemetry and transcript file. This task captures them outside the repository, removes everything personal, and commits only the result.

**Files:**
- Create: `tests/fixtures/session_telemetry/claude_rich/` (`*.logs.bin`, `*.traces.bin`, `transcript.jsonl`, `client.json`)
- Create: `tests/fixtures/session_telemetry/claude_slash/` (same layout)
- Create: `tests/fixtures/session_telemetry/codex_basic/` (`*.logs.bin`, `rollout.jsonl`, `client.out`)
- Create: `tests/test_session_telemetry_fixtures.py`

**Interfaces:**
- Produces: the fixture directories above; every later task reads them through `tests/session_telemetry_fixtures.py` (Task 2).

- [ ] **Step 1: Write the guard test**

```python
import re
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "session_telemetry"
FORBIDDEN = (b"/Users/", b"/private/tmp", b"/var/folders", b"sk-ant-", b"Bearer ey")
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


@pytest.mark.parametrize("path", sorted(p for p in FIXTURES.rglob("*") if p.is_file()), ids=lambda p: str(p.relative_to(FIXTURES)))
def test_fixture_holds_no_personal_data(path):
    data = path.read_bytes()
    found = [token.decode() for token in FORBIDDEN if token in data]
    domains = {m.group(1) for m in EMAIL.finditer(data)} - {b"example.com"}
    assert found == [] and domains == set()


def test_every_fixture_set_is_present():
    assert {p.name for p in FIXTURES.iterdir() if p.is_dir()} == {"claude_rich", "claude_slash", "codex_basic"}
```

- [ ] **Step 2: Run it to see it fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_fixtures.py -q`
Expected: FAIL in `test_every_fixture_set_is_present` (directory missing).

- [ ] **Step 3: Capture the sessions**

Work in the session scratchpad, never in the repository. Write this receiver there as `raw_recv.py`:

```python
import gzip
import itertools
import os
import sys

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response

OUT = os.environ["RAW_OUT"]
counter = itertools.count(1)


async def recv(request: Request) -> Response:
    body = await request.body()
    raw = gzip.decompress(body) if request.headers.get("content-encoding") == "gzip" else body
    with open(os.path.join(OUT, f"{next(counter):04d}.{request.path_params['signal']}.bin"), "wb") as fh:
        fh.write(raw)
    return Response(b"", media_type="application/x-protobuf")


app = Starlette()
app.add_route("/v1/{signal}", recv, methods=["POST"])

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
```

Create a work directory `work/` in the scratchpad with `note.txt` (`The secret word is KIWI.`), a project skill `.claude/skills/say-color/SKILL.md` (description "Use when asked to say the colour.", body "The colour is TEAL. Report exactly that word.") and a command `.claude/commands/hello.md` (body "Reply with the single word HELLO."). Start the receiver on a free port with `RAW_OUT` pointing at a fresh directory per session. Run Claude Code from `work/` with a clean environment (`env -i PATH HOME USER TERM=dumb`), an API key read from the main checkout's `.env` into the environment without printing it, and these variables: `CLAUDE_CODE_ENABLE_TELEMETRY=1 CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1 OTEL_LOGS_EXPORTER=otlp OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=none OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:<port> OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer tok OTEL_LOG_USER_PROMPTS=1 OTEL_LOG_ASSISTANT_RESPONSES=1 OTEL_LOG_TOOL_DETAILS=1 OTEL_LOG_TOOL_CONTENT=1`.

- `claude_rich`: `claude -p "Do these five steps in order, one tool call at a time. 1) Read the file note.txt. 2) Run the shell command: ls /definitely-missing-dir (it fails, that is expected, continue). 3) Run the shell command: echo PINEAPPLE-42. 4) Use the Skill tool to invoke the say-color skill. 5) Use the Agent tool with subagent_type general-purpose and the prompt: Reply with the single word pong. Finally reply with one line listing the secret word, the echo output, the colour and the subagent reply." --model haiku --allowedTools "Read,Bash(echo:*),Skill,Task,Agent" --output-format json`
- `claude_slash`: `claude -p "/hello" --model haiku --output-format json`
- `codex_basic`: `npx -y @openai/codex@latest exec --skip-git-repo-check --sandbox read-only -c model_reasoning_effort=low -c 'mcp_servers={}' -c 'otel.exporter={otlp-http={endpoint="http://127.0.0.1:<port>/v1/logs",protocol="binary",headers={"Authorization"="Bearer tok"}}}' -c otel.log_user_prompt=true -c otel.log_agent_responses=true "Read the file door.txt in the current directory and reply with exactly its content." < /dev/null`, with `door.txt` holding `The colour of the door is teal.`

Wait 8 seconds after each client exits so the last batch arrives. Copy the transcript file (`~/.claude/projects/*/<session id>.jsonl`, or the Codex rollout under `~/.codex/sessions/`) and the client's JSON output next to the captured batches.

- [ ] **Step 4: Scrub and copy into the repository**

Write `scrub.py` in the scratchpad. It rewrites every string in the protobuf messages and every JSON line, replacing the scratchpad work directory with `/workspace`, the home directory with `/home/analyst`, any e-mail address with `analyst@example.com`, and the account and organisation ids with fixed UUIDs:

```python
import json
import re
import sys
from pathlib import Path

from opentelemetry.proto.collector.logs.v1 import logs_service_pb2
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2

WORK, HOME, SRC, DST = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
UUID_KEYS = {"user.account_uuid", "user.account_id", "organization.id", "user.id"}


def clean(text: str) -> str:
    text = text.replace("/private" + WORK, "/workspace").replace(WORK, "/workspace").replace(HOME, "/home/analyst")
    return EMAIL.sub("analyst@example.com", text)


def clean_any_value(value) -> None:
    kind = value.WhichOneof("value")
    if kind == "string_value":
        value.string_value = clean(value.string_value)
    elif kind == "array_value":
        for item in value.array_value.values:
            clean_any_value(item)
    elif kind == "kvlist_value":
        clean_attrs(value.kvlist_value.values)


def clean_attrs(attrs) -> None:
    for kv in attrs:
        if kv.key in UUID_KEYS and kv.value.WhichOneof("value") == "string_value":
            kv.value.string_value = "00000000-0000-4000-8000-000000000001"
        else:
            clean_any_value(kv.value)


def clean_logs(raw: bytes) -> bytes:
    msg = logs_service_pb2.ExportLogsServiceRequest()
    msg.ParseFromString(raw)
    for rl in msg.resource_logs:
        clean_attrs(rl.resource.attributes)
        for sl in rl.scope_logs:
            for lr in sl.log_records:
                clean_attrs(lr.attributes)
                clean_any_value(lr.body)
    return msg.SerializeToString()


def clean_traces(raw: bytes) -> bytes:
    msg = trace_service_pb2.ExportTraceServiceRequest()
    msg.ParseFromString(raw)
    for rs in msg.resource_spans:
        clean_attrs(rs.resource.attributes)
        for ss in rs.scope_spans:
            for span in ss.spans:
                clean_attrs(span.attributes)
                for event in span.events:
                    clean_attrs(event.attributes)
    return msg.SerializeToString()


DST.mkdir(parents=True, exist_ok=True)
for path in sorted(SRC.iterdir()):
    if path.name.endswith(".logs.bin"):
        (DST / path.name).write_bytes(clean_logs(path.read_bytes()))
    elif path.name.endswith(".traces.bin"):
        (DST / path.name).write_bytes(clean_traces(path.read_bytes()))
    elif path.suffix in (".jsonl", ".json", ".out"):
        (DST / path.name).write_text(clean(path.read_text()))
```

Run it once per set, with `DST` = `tests/fixtures/session_telemetry/<set>`. Drop `*.metrics.bin` (metrics are discarded). Name the transcript `transcript.jsonl` (Codex: `rollout.jsonl`) and the client output `client.json` (Codex: `client.out`).

- [ ] **Step 5: Run the guard test**

Run: `.venv/bin/pytest tests/test_session_telemetry_fixtures.py -q`
Expected: PASS. If a forbidden token is found, extend `clean()` and rerun Step 4; do not edit fixtures by hand.

- [ ] **Step 6: Commit**

```bash
git add tests/fixtures/session_telemetry tests/test_session_telemetry_fixtures.py
git commit -m "test(session-telemetry): captured Claude Code and Codex sessions as fixtures"
```

---

### Task 2: Event type, ranks and keys

**Files:**
- Create: `src/session_telemetry/__init__.py` (empty)
- Create: `src/session_telemetry/events.py`
- Create: `tests/session_telemetry_fixtures.py`
- Test: `tests/test_session_telemetry_events.py`

**Interfaces:**
- Produces:
  - `KINDS: tuple[str, ...]` = `("prompt", "response", "thinking", "tool_call", "tool_result", "usage", "error", "note")`
  - `RANK: dict[str, int]`
  - `@dataclass(frozen=True) class SessionEvent: client: str; client_session_id: str; event_key: str; kind: str; occurred_at: datetime; rank: int; seq: int = 0; model: str | None = None; input_tokens: int | None = None; output_tokens: int | None = None; cache_read_tokens: int | None = None; cache_write_tokens: int | None = None; agent: str | None = None; tool_name: str | None = None; ref: str | None = None; is_error: bool | None = None; attrs: Mapping[str, Any] = field(default_factory=dict); content: str | None = None`
  - `make_event(client, client_session_id, event_key, kind, occurred_at, **fields) -> SessionEvent` (fills `rank` from `RANK`, raises `ValueError` on an unknown kind)
  - `usage_key(request_id: str | None, model: str | None, counts: tuple[int, int, int, int], occurred_at: datetime) -> str`
  - `parse_time(value: str | None, fallback_ns: int | None = None) -> datetime | None` (ISO with `Z`, or nanoseconds; always UTC-aware)
  - in `tests/session_telemetry_fixtures.py`: `fixture_dir(name) -> Path`, `batches(name) -> list[tuple[str, bytes]]` (signal and body, in capture order), `transcript_lines(name) -> list[dict]`

- [ ] **Step 1: Write the failing tests**

```python
from datetime import UTC, datetime

import pytest

from src.session_telemetry.events import RANK, make_event, parse_time, usage_key

T0 = datetime(2026, 10, 3, 8, 0, tzinfo=UTC)


def test_rank_orders_a_turn():
    assert RANK["prompt"] < RANK["usage"] < RANK["response"] < RANK["tool_call"] < RANK["tool_result"]


def test_make_event_fills_rank_and_rejects_unknown_kind():
    event = make_event("claude_code", "s1", "p:1", "prompt", T0, content="hi")
    assert event.rank == RANK["prompt"]
    with pytest.raises(ValueError):
        make_event("claude_code", "s1", "x:1", "bogus", T0)


def test_usage_key_prefers_request_id():
    assert usage_key("req_1", "m", (1, 2, 3, 4), T0) == "u:req_1"


def test_usage_key_without_request_id_separates_two_calls_with_equal_counts():
    first = usage_key(None, "m", (1, 2, 3, 4), T0)
    second = usage_key(None, "m", (1, 2, 3, 4), datetime(2026, 10, 3, 8, 0, 5, tzinfo=UTC))
    assert first.startswith("u:h:") and second.startswith("u:h:")
    assert first != second
    assert usage_key(None, "m", (1, 2, 3, 4), T0) == first


def test_parse_time_accepts_iso_and_nanoseconds():
    assert parse_time("2026-10-03T08:00:00.000Z") == T0
    assert parse_time(None, int(T0.timestamp() * 1e9)) == T0
    assert parse_time("not a time") is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_events.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.session_telemetry'`.

- [ ] **Step 3: Implement**

`src/session_telemetry/events.py`:

```python
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

KINDS: tuple[str, ...] = ("prompt", "response", "thinking", "tool_call", "tool_result", "usage", "error", "note")
RANK: dict[str, int] = {
    "prompt": 0,
    "usage": 1,
    "thinking": 2,
    "response": 2,
    "tool_call": 3,
    "tool_result": 4,
    "error": 5,
    "note": 5,
}


@dataclass(frozen=True)
class SessionEvent:
    client: str
    client_session_id: str
    event_key: str
    kind: str
    occurred_at: datetime
    rank: int
    seq: int = 0
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    agent: str | None = None
    tool_name: str | None = None
    ref: str | None = None
    is_error: bool | None = None
    attrs: Mapping[str, Any] = field(default_factory=dict)
    content: str | None = None


def make_event(
    client: str, client_session_id: str, event_key: str, kind: str, occurred_at: datetime, **fields: Any
) -> SessionEvent:
    if kind not in RANK:
        raise ValueError(f"unknown event kind {kind!r}")
    return SessionEvent(
        client=client,
        client_session_id=client_session_id,
        event_key=event_key,
        kind=kind,
        occurred_at=occurred_at,
        rank=RANK[kind],
        **fields,
    )


def usage_key(request_id: str | None, model: str | None, counts: tuple[int, int, int, int], occurred_at: datetime) -> str:
    if request_id:
        return f"u:{request_id}"
    material = "|".join([model or "", *map(str, counts), occurred_at.isoformat()])
    return "u:h:" + hashlib.sha256(material.encode()).hexdigest()[:32]


def parse_time(value: str | None, fallback_ns: int | None = None) -> datetime | None:
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    if fallback_ns:
        return datetime.fromtimestamp(fallback_ns / 1e9, UTC)
    return None
```

`tests/session_telemetry_fixtures.py`:

```python
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures" / "session_telemetry"


def fixture_dir(name: str) -> Path:
    return ROOT / name


def batches(name: str) -> list[tuple[str, bytes]]:
    out = []
    for path in sorted(fixture_dir(name).glob("*.bin")):
        signal = path.name.split(".")[1]
        out.append((signal, path.read_bytes()))
    return out


def transcript_lines(name: str) -> list[dict]:
    directory = fixture_dir(name)
    path = directory / "transcript.jsonl"
    if not path.exists():
        path = directory / "rollout.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
```

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_session_telemetry_events.py -q`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry tests/session_telemetry_fixtures.py tests/test_session_telemetry_events.py
git commit -m "feat(session-telemetry): event type, ranks and keys"
```

---

### Task 3: Decode OTLP protobuf

**Files:**
- Create: `src/session_telemetry/otlp.py`
- Test: `tests/test_session_telemetry_otlp.py`

**Interfaces:**
- Consumes: `parse_time` (Task 2).
- Produces:
  - `@dataclass(frozen=True) class LogRecord: service: str; resource: dict[str, Any]; attrs: dict[str, Any]; time_ns: int`
  - `@dataclass(frozen=True) class Span: service: str; resource: dict[str, Any]; name: str; attrs: dict[str, Any]; start_ns: int; end_ns: int; events: tuple[SpanEvent, ...]`
  - `@dataclass(frozen=True) class SpanEvent: name: str; attrs: dict[str, Any]; time_ns: int`
  - `class UndecodableBatch(ValueError)`
  - `decode_logs(body: bytes) -> list[LogRecord]`, `decode_traces(body: bytes) -> list[Span]`

Attribute values are flattened to Python values: strings, ints (OTLP sends them as strings in JSON form, as int64 in protobuf), bools, floats; arrays and maps become lists and dicts.

- [ ] **Step 1: Write the failing tests**

```python
import pytest

from src.session_telemetry.otlp import UndecodableBatch, decode_logs, decode_traces
from tests.session_telemetry_fixtures import batches


def test_decodes_claude_code_logs_with_service_and_session():
    records = [r for signal, body in batches("claude_rich") if signal == "logs" for r in decode_logs(body)]
    names = {r.attrs.get("event.name") for r in records}
    assert {"user_prompt", "api_request", "assistant_response", "tool_result"} <= names
    assert {r.service for r in records} == {"claude-code"}
    assert all(r.attrs.get("session.id") for r in records if r.attrs.get("event.name") == "api_request")


def test_decodes_claude_code_tool_spans_with_output_events():
    spans = [s for signal, body in batches("claude_rich") if signal == "traces" for s in decode_traces(body)]
    tools = [s for s in spans if s.name == "claude_code.tool"]
    assert len(tools) == 5
    assert any(e.name == "tool.output" for s in tools for e in s.events)
    assert all(s.end_ns >= s.start_ns > 0 for s in tools)


def test_decodes_codex_logs():
    records = [r for signal, body in batches("codex_basic") if signal == "logs" for r in decode_logs(body)]
    assert any(r.attrs.get("event.name") == "codex.user_prompt" for r in records)
    assert all(r.service.startswith("codex") for r in records)


def test_garbage_is_refused():
    with pytest.raises(UndecodableBatch):
        decode_logs(b"\xff\x00not protobuf")
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_otlp.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2


class UndecodableBatch(ValueError):
    pass


@dataclass(frozen=True)
class LogRecord:
    service: str
    resource: dict[str, Any]
    attrs: dict[str, Any]
    time_ns: int


@dataclass(frozen=True)
class SpanEvent:
    name: str
    attrs: dict[str, Any]
    time_ns: int


@dataclass(frozen=True)
class Span:
    service: str
    resource: dict[str, Any]
    name: str
    attrs: dict[str, Any]
    start_ns: int
    end_ns: int
    events: tuple[SpanEvent, ...]


def _value(any_value: Any) -> Any:
    kind = any_value.WhichOneof("value")
    if kind is None:
        return None
    if kind == "array_value":
        return [_value(v) for v in any_value.array_value.values]
    if kind == "kvlist_value":
        return _attrs(any_value.kvlist_value.values)
    if kind == "bytes_value":
        return any_value.bytes_value.hex()
    return getattr(any_value, kind)


def _attrs(key_values: Any) -> dict[str, Any]:
    return {kv.key: _value(kv.value) for kv in key_values}


def _parse(message: Any, body: bytes) -> Any:
    try:
        message.ParseFromString(body)
    except (DecodeError, ValueError) as exc:
        raise UndecodableBatch(str(exc)) from exc
    if body and message.ByteSize() == 0:
        raise UndecodableBatch("no known fields")
    return message


def decode_logs(body: bytes) -> list[LogRecord]:
    request = _parse(logs_service_pb2.ExportLogsServiceRequest(), body)
    out: list[LogRecord] = []
    for resource_logs in request.resource_logs:
        resource = _attrs(resource_logs.resource.attributes)
        service = str(resource.get("service.name") or "")
        for scope_logs in resource_logs.scope_logs:
            for record in scope_logs.log_records:
                out.append(
                    LogRecord(
                        service=service,
                        resource=resource,
                        attrs=_attrs(record.attributes),
                        time_ns=record.time_unix_nano or record.observed_time_unix_nano,
                    )
                )
    return out


def decode_traces(body: bytes) -> list[Span]:
    request = _parse(trace_service_pb2.ExportTraceServiceRequest(), body)
    out: list[Span] = []
    for resource_spans in request.resource_spans:
        resource = _attrs(resource_spans.resource.attributes)
        service = str(resource.get("service.name") or "")
        for scope_spans in resource_spans.scope_spans:
            for span in scope_spans.spans:
                out.append(
                    Span(
                        service=service,
                        resource=resource,
                        name=span.name,
                        attrs=_attrs(span.attributes),
                        start_ns=span.start_time_unix_nano,
                        end_ns=span.end_time_unix_nano,
                        events=tuple(
                            SpanEvent(name=e.name, attrs=_attrs(e.attributes), time_ns=e.time_unix_nano)
                            for e in span.events
                        ),
                    )
                )
    return out
```

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_session_telemetry_otlp.py -q`
Expected: PASS (4 tests). If the tool span count differs from 5, read the captured session's prompt: it asked for exactly five tool calls; fix the assertion only if the transcript also shows a different number.

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/otlp.py tests/test_session_telemetry_otlp.py
git commit -m "feat(session-telemetry): decode OTLP logs and traces"
```

---

### Task 4: Claude Code telemetry to events

**Files:**
- Create: `src/session_telemetry/claude_code.py`
- Test: `tests/test_session_telemetry_claude_code.py`

**Interfaces:**
- Consumes: `LogRecord`, `Span` (Task 3); `make_event`, `usage_key`, `parse_time` (Task 2).
- Produces: `SERVICE = "claude-code"`, `CLIENT = "claude_code"`, `events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]`, `events_from_spans(spans: Iterable[Span]) -> list[SessionEvent]`.

Mapping (from the spec's tables; attribute names are the measured ones):

| Source | Event |
|---|---|
| log `user_prompt` | `prompt`, key `p:<prompt.id>`, content `prompt`, attrs `command_name` when present |
| log `api_request` | `usage`, key `usage_key(request_id, ...)`, occurred at `event.timestamp` minus `duration_ms`, four token counts, `agent` = `agent.name` when `query_source` starts with `agent:` |
| log `assistant_response` | `response`, key `m:<message.uuid>` (fallback `m:r:<request_id>`), `ref` = request id, content `response` |
| log `tool_result` | `tool_call`, key `t:<tool_use_id>`, occurred at timestamp minus `duration_ms`, content `tool_input`, `is_error` = `success == "false"` |
| log `api_error` | `error`, key `e:<event.sequence>`, content `error` |
| span `claude_code.tool` | `tool_call` (same key, so a log row and a span row are one event), occurred at span start, content `{"command": full_command}` when no log input exists; plus `tool_result`, key `r:<tool_use_id>`, occurred at span end, content from event `tool.output` (`content`, else `output`), `is_error` true when no `claude_code.tool.execution` span exists for that id or it reports `success` false |

A rejected call has a `claude_code.tool` span and no execution span: it yields a call and an error result with empty content.

- [ ] **Step 1: Write the failing tests**

```python
import json

from src.session_telemetry.claude_code import events_from_logs, events_from_spans
from src.session_telemetry.otlp import decode_logs, decode_traces
from tests.session_telemetry_fixtures import batches, fixture_dir


def _events(name):
    logs = [r for s, b in batches(name) if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches(name) if s == "traces" for x in decode_traces(b)]
    return events_from_logs(logs) + events_from_spans(spans)


def _client(name):
    text = (fixture_dir(name) / "client.json").read_text()
    return json.loads(text[text.index("{") :])


def test_tokens_of_main_thread_equal_the_clients_own_report():
    events = _events("claude_rich")
    usage = {e.event_key: e for e in events if e.kind == "usage" and e.agent is None}
    reported = _client("claude_rich")["usage"]
    assert sum(e.input_tokens for e in usage.values()) == reported["input_tokens"]
    assert sum(e.output_tokens for e in usage.values()) == reported["output_tokens"]
    assert sum(e.cache_read_tokens for e in usage.values()) == reported["cache_read_input_tokens"]
    assert sum(e.cache_write_tokens for e in usage.values()) == reported["cache_creation_input_tokens"]


def test_subagent_calls_are_marked():
    agents = {e.agent for e in _events("claude_rich") if e.kind == "usage"}
    assert "general-purpose" in agents


def test_rejected_call_is_a_call_and_an_error_result():
    events = _events("claude_rich")
    results = {e.ref: e for e in events if e.kind == "tool_result"}
    calls = {e.ref: e for e in events if e.kind == "tool_call"}
    assert len({k for k in calls}) == 5
    assert sum(1 for r in results.values() if r.is_error) == 1
    assert set(results) == set(calls)


def test_tool_output_is_stored():
    outputs = [e.content or "" for e in _events("claude_rich") if e.kind == "tool_result"]
    assert any("KIWI" in o for o in outputs)
    assert any("PINEAPPLE-42" in o for o in outputs)


def test_slash_command_prompt_keeps_the_command_name():
    prompts = [e for e in _events("claude_slash") if e.kind == "prompt"]
    assert len(prompts) == 1
    assert prompts[0].attrs.get("command_name") == "hello"
    assert prompts[0].event_key.startswith("p:")


def test_proxy_session_without_request_ids_keeps_every_call():
    logs = [r for s, b in batches("claude_rich") if s == "logs" for r in decode_logs(b)]
    stripped = []
    for r in logs:
        attrs = {k: v for k, v in r.attrs.items() if k not in ("request_id", "client_request_id")}
        stripped.append(type(r)(service=r.service, resource=r.resource, attrs=attrs, time_ns=r.time_ns))
    with_ids = [e for e in events_from_logs(logs) if e.kind == "usage"]
    without = [e for e in events_from_logs(stripped) if e.kind == "usage"]
    assert len({e.event_key for e in without}) == len({e.event_key for e in with_ids})


def test_every_event_belongs_to_the_session():
    sids = {e.client_session_id for e in _events("claude_rich")}
    assert len(sids) == 1 and sids == {_client("claude_rich")["session_id"]}
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_claude_code.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from src.session_telemetry.events import SessionEvent, make_event, parse_time, usage_key
from src.session_telemetry.otlp import LogRecord, Span

SERVICE = "claude-code"
CLIENT = "claude_code"


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _failed(value: Any) -> bool:
    return str(value).lower() == "false"


def _agent(attrs: dict[str, Any]) -> str | None:
    source = str(attrs.get("query_source") or "")
    if not source.startswith("agent:"):
        return None
    return str(attrs.get("agent.name") or source.rsplit(":", 1)[-1])


def _event_from_log(record: LogRecord) -> SessionEvent | None:
    a = record.attrs
    sid = a.get("session.id")
    name = a.get("event.name")
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not name or at is None:
        return None
    if name == "user_prompt":
        attrs = {"command_name": a["command_name"]} if a.get("command_name") else {}
        key = f"p:{a.get('prompt.id') or a.get('event.sequence')}"
        return make_event(CLIENT, sid, key, "prompt", at, content=a.get("prompt"), attrs=attrs, seq=_int(a.get("event.sequence")))
    if name == "api_request":
        counts = tuple(_int(a.get(k)) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens"))
        start = at - timedelta(milliseconds=_int(a.get("duration_ms")))
        return make_event(
            CLIENT,
            sid,
            usage_key(a.get("request_id"), a.get("model"), counts, start),
            "usage",
            start,
            model=a.get("model"),
            input_tokens=counts[0],
            output_tokens=counts[1],
            cache_read_tokens=counts[2],
            cache_write_tokens=counts[3],
            agent=_agent(a),
            ref=a.get("request_id"),
            seq=_int(a.get("event.sequence")),
        )
    if name == "assistant_response":
        key = f"m:{a['message.uuid']}" if a.get("message.uuid") else f"m:r:{a.get('request_id') or a.get('event.sequence')}"
        return make_event(
            CLIENT, sid, key, "response", at, content=a.get("response"), model=a.get("model"),
            ref=a.get("request_id"), agent=_agent(a), seq=_int(a.get("event.sequence")),
        )
    if name == "tool_result":
        start = at - timedelta(milliseconds=_int(a.get("duration_ms")))
        return make_event(
            CLIENT, sid, f"t:{a.get('tool_use_id')}", "tool_call", start, tool_name=a.get("tool_name"),
            ref=a.get("tool_use_id"), content=a.get("tool_input") or a.get("tool_parameters"),
            is_error=_failed(a.get("success")), seq=_int(a.get("event.sequence")),
        )
    if name == "api_error":
        return make_event(CLIENT, sid, f"e:{a.get('event.sequence')}", "error", at, content=a.get("error"), model=a.get("model"))
    return None


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    return [e for r in records if r.service == SERVICE for e in [_event_from_log(r)] if e is not None]


def _output(span: Span) -> str | None:
    for event in span.events:
        if event.name == "tool.output":
            value = event.attrs.get("content", event.attrs.get("output"))
            return value if isinstance(value, str) else (json.dumps(value) if value is not None else None)
    return None


def events_from_spans(spans: Iterable[Span]) -> list[SessionEvent]:
    spans = [s for s in spans if s.service == SERVICE]
    executed = {
        s.attrs.get("tool_use_id"): not _failed(s.attrs.get("success"))
        for s in spans
        if s.name == "claude_code.tool.execution"
    }
    out: list[SessionEvent] = []
    for span in spans:
        if span.name != "claude_code.tool":
            continue
        a = span.attrs
        sid, tool_id = a.get("session.id"), a.get("tool_use_id")
        if not sid or not tool_id:
            continue
        start, end = parse_time(None, span.start_ns), parse_time(None, span.end_ns)
        command = {"command": a["full_command"]} if a.get("full_command") else None
        out.append(
            make_event(
                CLIENT, sid, f"t:{tool_id}", "tool_call", start, tool_name=a.get("tool_name"), ref=tool_id,
                content=json.dumps(command) if command else None,
            )
        )
        out.append(
            make_event(
                CLIENT, sid, f"r:{tool_id}", "tool_result", end, tool_name=a.get("tool_name"), ref=tool_id,
                content=_output(span), is_error=not executed.get(tool_id, False),
            )
        )
    return out
```

A log `tool_call` and a span `tool_call` share a key. The writer keeps the first and fills empty columns from the second (Task 7), so the log's input wins over the span's command and both arrival orders end in the same row.

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_session_telemetry_claude_code.py -q`
Expected: PASS (7 tests). The token test is the one that matters: if it fails, compare per call against `transcript.jsonl` (one `usage` per `message.id`) before changing any mapping.

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/claude_code.py tests/test_session_telemetry_claude_code.py
git commit -m "feat(session-telemetry): map Claude Code logs and spans to events"
```

---

### Task 5: Codex telemetry to events

**Files:**
- Create: `src/session_telemetry/codex.py`
- Test: `tests/test_session_telemetry_codex.py`

**Interfaces:**
- Consumes: `LogRecord` (Task 3), `make_event`, `usage_key`, `parse_time` (Task 2).
- Produces: `CLIENT = "codex"`, `is_codex(service: str) -> bool`, `events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]`.

Mapping: `codex.user_prompt` → `prompt` (key `p:h:` hash of timestamp and `prompt_length`); `codex.agent_response` → `response` (key `m:<item.id>`, `ref` = `turn.id`); `codex.tool_result` → `tool_call` (key `t:<call_id>`, at timestamp minus `duration_ms`, content `arguments`) and `tool_result` (key `r:<call_id>`, content `output`, `is_error` = `success == "false"`); `codex.sse_event` with `event.kind == "response.completed"` and a `ttft_ms` → `usage` with `input_tokens = input_token_count - cached_token_count`, `cache_read_tokens = cached_token_count`, `cache_write_tokens = 0`. A `response.completed` without `ttft_ms` is the client's warm-up call and is skipped, as the client's own total skips it.

- [ ] **Step 1: Write the failing tests**

```python
import re

from src.session_telemetry.codex import events_from_logs, is_codex
from src.session_telemetry.otlp import decode_logs
from tests.session_telemetry_fixtures import batches, fixture_dir


def _events():
    return events_from_logs([r for s, b in batches("codex_basic") if s == "logs" for r in decode_logs(b)])


def test_service_name_detection():
    assert is_codex("codex_exec") and is_codex("codex-cli") and not is_codex("claude-code")


def test_tokens_equal_the_total_the_client_printed():
    out = (fixture_dir("codex_basic") / "client.out").read_text()
    printed = int(re.sub(r"\D", "", re.search(r"tokens used\s*\n\s*([^\n]+)", out).group(1)))
    usage = [e for e in _events() if e.kind == "usage"]
    assert sum(e.input_tokens + e.output_tokens for e in usage) == printed


def test_transcript_has_prompt_tool_call_result_and_answer():
    kinds = {e.kind for e in _events()}
    assert {"prompt", "tool_call", "tool_result", "response"} <= kinds
    answers = [e.content for e in _events() if e.kind == "response"]
    assert answers[-1].strip() == "The colour of the door is teal."


def test_session_id_is_the_conversation_id():
    out = (fixture_dir("codex_basic") / "client.out").read_text()
    sid = re.search(r"session id: ([0-9a-f-]+)", out).group(1)
    assert {e.client_session_id for e in _events()} == {sid}
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_codex.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from src.session_telemetry.events import SessionEvent, make_event, parse_time, usage_key
from src.session_telemetry.otlp import LogRecord

CLIENT = "codex"


def is_codex(service: str) -> bool:
    return service.startswith("codex")


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _hash(*parts: Any) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:32]


def _events(record: LogRecord) -> list[SessionEvent]:
    a = record.attrs
    sid, name = a.get("conversation.id"), a.get("event.name")
    at = parse_time(a.get("event.timestamp"), record.time_ns)
    if not sid or not name or at is None:
        return []
    if name == "codex.user_prompt":
        return [make_event(CLIENT, sid, f"p:h:{_hash(at.isoformat(), a.get('prompt_length'))}", "prompt", at, content=a.get("prompt"))]
    if name == "codex.agent_response":
        return [
            make_event(
                CLIENT, sid, f"m:{a.get('item.id') or _hash(at.isoformat())}", "response", at,
                content=a.get("response"), model=a.get("model"), ref=a.get("turn.id"),
            )
        ]
    if name == "codex.tool_result":
        call_id = a.get("call_id")
        start = at - timedelta(milliseconds=_int(a.get("duration_ms")))
        failed = str(a.get("success")).lower() == "false"
        return [
            make_event(CLIENT, sid, f"t:{call_id}", "tool_call", start, tool_name=a.get("tool_name"), ref=call_id, content=a.get("arguments")),
            make_event(CLIENT, sid, f"r:{call_id}", "tool_result", at, tool_name=a.get("tool_name"), ref=call_id, content=a.get("output"), is_error=failed),
        ]
    if name == "codex.sse_event" and a.get("event.kind") == "response.completed" and a.get("ttft_ms") is not None:
        cached = _int(a.get("cached_token_count"))
        counts = (_int(a.get("input_token_count")) - cached, _int(a.get("output_token_count")), cached, 0)
        return [
            make_event(
                CLIENT, sid, usage_key(None, a.get("model"), counts, at), "usage", at, model=a.get("model"),
                input_tokens=counts[0], output_tokens=counts[1], cache_read_tokens=counts[2], cache_write_tokens=0,
            )
        ]
    return []


def events_from_logs(records: Iterable[LogRecord]) -> list[SessionEvent]:
    return [e for r in records if is_codex(r.service) for e in _events(r)]
```

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_session_telemetry_codex.py -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/codex.py tests/test_session_telemetry_codex.py
git commit -m "feat(session-telemetry): map Codex logs to events"
```

---

### Task 6: Transcript lines to events

**Files:**
- Create: `src/session_telemetry/transcript.py`
- Test: `tests/test_session_telemetry_transcript.py`

**Interfaces:**
- Consumes: `make_event`, `usage_key`, `parse_time` (Task 2); `services.session_pipeline.codex_rollout.is_codex_rollout` and `convert` (existing).
- Produces: `events_from_transcript(lines: list[dict]) -> tuple[str, str, list[SessionEvent]]` returning `(client, client_session_id, events)`. A Codex rollout is converted to Claude Code line shape first and gets client `codex`.

Rules: a `user` line that is not `isMeta` and has string content or text blocks is a `prompt` keyed `p:<promptId>` (fallback `p:<uuid>`), the first such line per `promptId` wins; a line whose text holds `<command-name>/x</command-name>` stores `command_name` in attrs. An `assistant` line with `message.usage` yields one `usage` per `message.id` (first line wins), keyed `usage_key(requestId, model, counts, at)` with `ref` = `requestId`. Text blocks are `response` rows keyed `m:<uuid>` (several text blocks on one line: `m:<uuid>:<i>` for i > 0), thinking blocks `thinking` rows `m:<uuid>:t<i>`, `tool_use` blocks `tool_call` rows `t:<id>`, `tool_result` blocks `tool_result` rows `r:<tool_use_id>` with `is_error`. Lines of the types the usage code skips (`system`, `summary`, `file-history-snapshot`, `queue-operation`, `progress`) are ignored. `seq` is the line number; `occurred_at` the line timestamp. Tool-result content longer than 1 MB is cut to 1 MB.

- [ ] **Step 1: Write the failing tests**

```python
from src.session_telemetry.transcript import events_from_transcript
from tests.session_telemetry_fixtures import transcript_lines


def test_claude_transcript_keys_meet_the_telemetry_keys():
    from src.session_telemetry.claude_code import events_from_logs, events_from_spans
    from src.session_telemetry.otlp import decode_logs, decode_traces
    from tests.session_telemetry_fixtures import batches

    logs = [r for s, b in batches("claude_rich") if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches("claude_rich") if s == "traces" for x in decode_traces(b)]
    telemetry = {e.event_key for e in events_from_logs(logs) + events_from_spans(spans) if e.agent is None}
    client, sid, events = events_from_transcript(transcript_lines("claude_rich"))
    from_file = {e.event_key for e in events}
    assert client == "claude_code"
    for prefix in ("p:", "u:", "t:", "r:"):
        assert {k for k in telemetry if k.startswith(prefix)} <= {k for k in from_file if k.startswith(prefix)}, prefix


def test_one_usage_row_per_message():
    lines = transcript_lines("claude_rich")
    message_ids = {l["message"]["id"] for l in lines if l.get("type") == "assistant" and l.get("message", {}).get("usage")}
    _, _, events = events_from_transcript(lines)
    assert len([e for e in events if e.kind == "usage"]) == len(message_ids)


def test_slash_command_is_kept():
    _, _, events = events_from_transcript(transcript_lines("claude_slash"))
    prompts = [e for e in events if e.kind == "prompt"]
    assert [p.attrs.get("command_name") for p in prompts] == ["hello"]


def test_codex_rollout_is_converted():
    client, sid, events = events_from_transcript(transcript_lines("codex_basic"))
    assert client == "codex"
    assert {"prompt", "tool_call", "tool_result", "response", "usage"} <= {e.kind for e in events}


def test_keys_are_unique():
    for name in ("claude_rich", "claude_slash", "codex_basic"):
        _, _, events = events_from_transcript(transcript_lines(name))
        keys = [e.event_key for e in events]
        assert len(keys) == len(set(keys)), name
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_transcript.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from services.session_pipeline.codex_rollout import convert, is_codex_rollout
from src.session_telemetry.events import SessionEvent, make_event, parse_time, usage_key

_SKIP = frozenset({"system", "summary", "file-history-snapshot", "queue-operation", "progress"})
_COMMAND = re.compile(r"<command-name>/([A-Za-z][\w:-]*)</command-name>")
_MAX_RESULT = 1024 * 1024
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _text(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
        return "\n".join(parts) if parts else None
    return None


def _result_text(content: Any) -> str:
    text = content if isinstance(content, str) else (_text(content) or json.dumps(content))
    return text[:_MAX_RESULT]


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def events_from_transcript(lines: list[dict]) -> tuple[str, str, list[SessionEvent]]:
    client = "claude_code"
    if lines and is_codex_rollout(lines[0]):
        lines, client = convert(lines), "codex"
    sid = next((str(l["sessionId"]) for l in lines if l.get("sessionId")), "")
    events: dict[str, SessionEvent] = {}

    def add(key: str, kind: str, at: datetime, seq: int, **fields: Any) -> None:
        if key not in events:
            events[key] = make_event(client, sid, key, kind, at, seq=seq, **fields)

    for seq, line in enumerate(lines):
        kind = line.get("type")
        if kind in _SKIP or kind not in ("user", "assistant"):
            continue
        at = parse_time(line.get("timestamp")) or _EPOCH
        message = line.get("message") if isinstance(line.get("message"), dict) else {}
        content = message.get("content")
        uuid = line.get("uuid") or f"line{seq}"
        if kind == "user":
            blocks = content if isinstance(content, list) else []
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    tool_id = block.get("tool_use_id")
                    add(f"r:{tool_id}", "tool_result", at, seq, ref=tool_id, content=_result_text(block.get("content")), is_error=bool(block.get("is_error")))
            text = _text(content)
            if text is not None and not line.get("isMeta"):
                command = _COMMAND.search(text)
                add(
                    f"p:{line.get('promptId') or uuid}", "prompt", at, seq, content=text,
                    attrs={"command_name": command.group(1)} if command else {},
                )
            continue
        model = message.get("model")
        usage = message.get("usage")
        if isinstance(usage, dict) and usage:
            counts = (
                _int(usage.get("input_tokens")),
                _int(usage.get("output_tokens")),
                _int(usage.get("cache_read_input_tokens")),
                _int(usage.get("cache_creation_input_tokens")),
            )
            request = line.get("requestId") or message.get("id") or (uuid if client == "codex" else None)
            key = usage_key(request, model, counts, at)
            if not any(e.kind == "usage" and e.attrs.get("message_id") == message.get("id") and message.get("id") for e in events.values()):
                add(
                    key, "usage", at, seq, model=model, input_tokens=counts[0], output_tokens=counts[1],
                    cache_read_tokens=counts[2], cache_write_tokens=counts[3], ref=line.get("requestId"),
                    attrs={"message_id": message.get("id")} if message.get("id") else {},
                )
        for i, block in enumerate(content if isinstance(content, list) else []):
            if not isinstance(block, dict):
                continue
            suffix = f":{i}" if i else ""
            if block.get("type") == "text":
                add(f"m:{uuid}{suffix}", "response", at, seq, content=block.get("text"), model=model, ref=line.get("requestId"))
            elif block.get("type") == "thinking":
                add(f"m:{uuid}:t{i}", "thinking", at, seq, content=block.get("thinking"), model=model)
            elif block.get("type") == "tool_use":
                add(f"t:{block.get('id')}", "tool_call", at, seq, tool_name=block.get("name"), ref=block.get("id"), content=json.dumps(block.get("input")))
    return client, sid, list(events.values())
```

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_session_telemetry_transcript.py -q`
Expected: PASS (5 tests). If the key test fails on `p:`, print both sets: the telemetry prompt key uses `prompt.id`, the file must use `promptId` of the non-meta line; check the fixture has `promptId` on that line.

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/transcript.py tests/test_session_telemetry_transcript.py
git commit -m "feat(session-telemetry): map transcript lines to events"
```

---

### Task 7: Tables, migration and repository

**Files:**
- Create: `src/models/client_sessions.py`
- Create: `migrations/versions/0190_client_sessions.py`
- Create: `src/repositories/client_sessions_pg.py`
- Modify: `src/models/__init__.py` (import the four models, alphabetical with the other `session_*` imports)
- Modify: `src/repositories/__init__.py` (`__all__` entry, `_REGISTRY` entry next to `session_facets`, factory function next to `session_facets_repo`)
- Modify: `scripts/migrate_duckdb_to_pg/__init__.py` (`_PK_COLUMNS` entries)
- Test: `tests/db_pg/test_client_sessions_pg.py`

**Interfaces:**
- Consumes: `SessionEvent` (Task 2).
- Produces:
  - `@dataclass(frozen=True) class Owner: user_id: str | None; source: str | None; identity_id: str | None = None`
  - `@dataclass(frozen=True) class AppendResult: session_id: str; inserted: int; replaced: int; created: bool`
  - `ClientSessionsPgRepository(engine)` with:
    - `append(events: Sequence[SessionEvent], *, source: str, owner: Owner | None = None, received_at: datetime | None = None, replace_source: str | None = None) -> list[AppendResult]` — groups by `(client, client_session_id)`, one transaction for the whole call; `source` is `telemetry` or `file`; `replace_source` deletes that session's rows of that source first (used for a Codex file).
    - `get(session_id: str) -> dict | None`, `find(client: str, client_session_id: str) -> dict | None`
    - `events(session_id: str) -> list[dict]` ordered by `(occurred_at, rank, seq, event_key)`
    - `ensure_partition(conn, table: str, lower: date, upper: date) -> None`
  - `client_sessions_repo()` in `src/repositories/__init__.py`.

Tables (column types exact):

`client_sessions`: `id` String PK; `client` String not null; `client_session_id` String not null; `part` Date not null; `owner_user_id` String null; `owner_source` String null; `identity_id` String null; `legacy_key` String null unique; `has_telemetry` Boolean not null server default false; `has_file` Boolean not null server default false; `first_event_at`, `last_event_at` DateTime(tz) null; `first_received_at`, `last_received_at` DateTime(tz) not null; `revision` BigInteger not null server default 0; `events` Integer not null server default 0. Unique `(client, client_session_id)` named `uq_client_sessions_client_session`. Index `ix_client_sessions_owner_last` on `(owner_user_id, last_received_at)`.

`client_session_events`, `postgresql_partition_by="RANGE (part)"`: PK `(part, session_id, event_key)`; `part` Date; `session_id` String; `event_key` String; `occurred_at` DateTime(tz) not null; `rank` SmallInteger not null; `seq` BigInteger not null server default 0; `kind` String not null; `model` String null; `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens` BigInteger null; `agent` String null; `tool_name` String null; `ref` String null; `is_error` Boolean null; `attrs` JSONB not null server default `'{}'::jsonb`; `content` Text null; `source` String not null; `received_at` DateTime(tz) not null. Index `ix_client_session_events_order` on `(session_id, occurred_at, rank, seq)`.

`client_identities`: `id` String PK; `kind` String not null; `value` String not null; `user_id` String null; `assigned_by` String null; `assigned_at` DateTime(tz) null; `first_seen_at`, `last_seen_at` DateTime(tz) not null. Unique `(kind, value)` named `uq_client_identities_kind_value`.

`telemetry_batches`, `postgresql_partition_by="RANGE (received_on)"`: PK `(received_on, id)`; `received_on` Date; `id` BigInteger with `Identity()`; `received_at` DateTime(tz) not null; `signal` String not null; `token_id` String null; `owner_user_id` String null; `body` LargeBinary not null.

- [ ] **Step 1: Write the failing repository tests**

```python
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.session_telemetry.events import make_event

T0 = datetime(2026, 10, 3, 8, 0, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_with_schema):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository

    return ClientSessionsPgRepository(pg_engine_with_schema)


def _turn(sid="s1", client="claude_code"):
    return [
        make_event(client, sid, "p:1", "prompt", T0, content="hi"),
        make_event(client, sid, "u:req1", "usage", T0 + timedelta(seconds=1), model="m", input_tokens=1, output_tokens=2, cache_read_tokens=3, cache_write_tokens=4, ref="req1"),
        make_event(client, sid, "t:a", "tool_call", T0 + timedelta(seconds=2), tool_name="Bash", ref="a", content='{"command": "ls"}'),
        make_event(client, sid, "r:a", "tool_result", T0 + timedelta(seconds=3), ref="a", content="out", is_error=False),
        make_event(client, sid, "m:x", "response", T0 + timedelta(seconds=4), ref="req1", content="done"),
    ]


def _state(repo, sid="s1"):
    row = repo.find("claude_code", sid)
    return row["revision"], row["events"], [(e["event_key"], e["content"]) for e in repo.events(row["id"])]


def test_append_creates_session_and_reads_back_in_order(repo):
    [result] = repo.append(_turn(), source="telemetry", received_at=T0)
    assert result.created and result.inserted == 5
    assert [e["event_key"] for e in repo.events(result.session_id)] == ["p:1", "u:req1", "t:a", "r:a", "m:x"]
    row = repo.get(result.session_id)
    assert row["part"] == date(2026, 10, 1) and row["has_telemetry"] and not row["has_file"]


def test_second_delivery_changes_nothing(repo):
    repo.append(_turn(), source="telemetry", received_at=T0)
    before = _state(repo)
    [result] = repo.append(_turn(), source="telemetry", received_at=T0)
    assert result.inserted == 0 and _state(repo) == before


def test_reverse_order_and_parallel_delivery_give_the_same_rows(repo, pg_engine_with_schema):
    repo.append(list(reversed(_turn("s2"))), source="telemetry", received_at=T0)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda e: repo.append([e], source="telemetry", received_at=T0), _turn("s3") * 2))
    keys = lambda sid: [e["event_key"] for e in repo.events(repo.find("claude_code", sid)["id"])]
    assert keys("s2") == keys("s3") == ["p:1", "u:req1", "t:a", "r:a", "m:x"]
    assert repo.find("claude_code", "s3")["events"] == 5


def test_file_row_replaces_telemetry_row_but_not_the_other_way(repo):
    repo.append([make_event("claude_code", "s1", "m:x", "response", T0, content="trunc")], source="telemetry", received_at=T0)
    [r1] = repo.append([make_event("claude_code", "s1", "m:x", "response", T0, content="full text")], source="file", received_at=T0)
    assert r1.replaced == 1
    [r2] = repo.append([make_event("claude_code", "s1", "m:x", "response", T0, content="trunc")], source="telemetry", received_at=T0)
    assert r2.replaced == 0 and r2.inserted == 0
    row = repo.find("claude_code", "s1")
    assert [e["content"] for e in repo.events(row["id"])] == ["full text"]
    assert row["has_file"] and row["has_telemetry"]


def test_same_key_from_log_and_span_fills_empty_columns(repo):
    repo.append([make_event("claude_code", "s1", "t:a", "tool_call", T0, ref="a", content='{"command": "ls"}')], source="telemetry", received_at=T0)
    repo.append([make_event("claude_code", "s1", "t:a", "tool_call", T0, ref="a", tool_name="Bash", content='{"command": "ls -la"}')], source="telemetry", received_at=T0)
    [event] = repo.events(repo.find("claude_code", "s1")["id"])
    assert event["tool_name"] == "Bash" and event["content"] == '{"command": "ls"}'


def test_result_and_answer_are_anchored_to_their_call(repo):
    late_result = make_event("claude_code", "s1", "r:a", "tool_result", T0 + timedelta(seconds=30), ref="a", content="out")
    early_next = make_event("claude_code", "s1", "u:req2", "usage", T0 + timedelta(seconds=10), ref="req2", input_tokens=1, output_tokens=1, cache_read_tokens=0, cache_write_tokens=0)
    call = make_event("claude_code", "s1", "t:a", "tool_call", T0 + timedelta(seconds=5), ref="a", tool_name="Bash")
    repo.append([late_result, early_next], source="telemetry", received_at=T0)
    repo.append([call], source="telemetry", received_at=T0)
    keys = [e["event_key"] for e in repo.events(repo.find("claude_code", "s1")["id"])]
    assert keys == ["t:a", "r:a", "u:req2"]


def test_events_of_a_session_started_last_month_stay_in_its_partition(repo, pg_engine_with_schema):
    repo.append(_turn()[:1], source="telemetry", received_at=datetime(2026, 9, 30, 23, 59, tzinfo=UTC))
    repo.append(_turn()[1:], source="telemetry", received_at=datetime(2026, 10, 1, 0, 1, tzinfo=UTC))
    row = repo.find("claude_code", "s1")
    assert row["part"] == date(2026, 9, 1) and row["events"] == 5
    with pg_engine_with_schema.connect() as conn:
        tables = {r[0] for r in conn.execute(sa.text("select tableoid::regclass::text from client_session_events"))}
    assert tables == {"client_session_events_2026_09"}


def test_replace_source_drops_the_old_rows_of_that_source(repo):
    repo.append(_turn(client="codex"), source="telemetry", received_at=T0)
    repo.append([make_event("codex", "s1", "p:f", "prompt", T0, content="from file")], source="file", received_at=T0, replace_source="telemetry")
    row = repo.find("codex", "s1")
    assert [e["event_key"] for e in repo.events(row["id"])] == ["p:f"] and row["events"] == 1


def test_owner_is_set_once(repo):
    from src.repositories.client_sessions_pg import Owner

    repo.append(_turn()[:1], source="telemetry", owner=Owner("u1", "token"), received_at=T0)
    repo.append(_turn()[1:], source="telemetry", owner=Owner("u2", "token"), received_at=T0)
    assert repo.find("claude_code", "s1")["owner_user_id"] == "u1"


def test_registry_resolves_the_repository(pg_engine_with_schema, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    assert isinstance(client_sessions_repo(), ClientSessionsPgRepository)
```

Check how other `tests/db_pg` tests switch the active backend to Postgres for a factory call (search for a test that calls `session_facets_repo()`), and use the same fixture in `test_registry_resolves_the_repository` instead of the `monkeypatch` line if it differs.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/db_pg/test_client_sessions_pg.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.repositories.client_sessions_pg'`.

- [ ] **Step 3: Write the models**

`src/models/client_sessions.py`:

```python
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Identity,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ClientSession(Base):
    __tablename__ = "client_sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    client: Mapped[str] = mapped_column(String, nullable=False)
    client_session_id: Mapped[str] = mapped_column(String, nullable=False)
    part: Mapped[date] = mapped_column(Date, nullable=False)
    owner_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_source: Mapped[str | None] = mapped_column(String, nullable=True)
    identity_id: Mapped[str | None] = mapped_column(String, nullable=True)
    legacy_key: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    has_telemetry: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    has_file: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    first_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    events: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (
        UniqueConstraint("client", "client_session_id", name="uq_client_sessions_client_session"),
        Index("ix_client_sessions_owner_last", "owner_user_id", "last_received_at"),
    )


class ClientSessionEvent(Base):
    __tablename__ = "client_session_events"

    part: Mapped[date] = mapped_column(Date, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    event_key: Mapped[str] = mapped_column(String, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rank: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    kind: Mapped[str] = mapped_column(String, nullable=False)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_read_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_write_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    agent: Mapped[str | None] = mapped_column(String, nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String, nullable=True)
    ref: Mapped[str | None] = mapped_column(String, nullable=True)
    is_error: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    attrs: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_client_session_events_order", "session_id", "occurred_at", "rank", "seq"),
        {"postgresql_partition_by": "RANGE (part)"},
    )


class ClientIdentity(Base):
    __tablename__ = "client_identities"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_by: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (UniqueConstraint("kind", "value", name="uq_client_identities_kind_value"),)


class TelemetryBatch(Base):
    __tablename__ = "telemetry_batches"

    received_on: Mapped[date] = mapped_column(Date, primary_key=True)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    signal: Mapped[str] = mapped_column(String, nullable=False)
    token_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    body: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = ({"postgresql_partition_by": "RANGE (received_on)"},)
```

Add to `src/models/__init__.py`: `from src.models.client_sessions import ClientIdentity, ClientSession, ClientSessionEvent, TelemetryBatch`, and the four names to its `__all__` if the module has one.

- [ ] **Step 4: Write the migration**

`migrations/versions/0190_client_sessions.py`:

```python
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0190_client_sessions"
down_revision: str | None = "0189_wallet_purchased_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "client_sessions",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("client", sa.String(), nullable=False),
        sa.Column("client_session_id", sa.String(), nullable=False),
        sa.Column("part", sa.Date(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=True),
        sa.Column("owner_source", sa.String(), nullable=True),
        sa.Column("identity_id", sa.String(), nullable=True),
        sa.Column("legacy_key", sa.String(), nullable=True),
        sa.Column("has_telemetry", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("has_file", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("first_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("events", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client", "client_session_id", name="uq_client_sessions_client_session"),
        sa.UniqueConstraint("legacy_key"),
    )
    op.create_index("ix_client_sessions_owner_last", "client_sessions", ["owner_user_id", "last_received_at"])
    op.create_table(
        "client_session_events",
        sa.Column("part", sa.Date(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("event_key", sa.String(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rank", sa.SmallInteger(), nullable=False),
        sa.Column("seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("output_tokens", sa.BigInteger(), nullable=True),
        sa.Column("cache_read_tokens", sa.BigInteger(), nullable=True),
        sa.Column("cache_write_tokens", sa.BigInteger(), nullable=True),
        sa.Column("agent", sa.String(), nullable=True),
        sa.Column("tool_name", sa.String(), nullable=True),
        sa.Column("ref", sa.String(), nullable=True),
        sa.Column("is_error", sa.Boolean(), nullable=True),
        sa.Column("attrs", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("part", "session_id", "event_key"),
        postgresql_partition_by="RANGE (part)",
    )
    op.create_index(
        "ix_client_session_events_order", "client_session_events", ["session_id", "occurred_at", "rank", "seq"]
    )
    op.create_table(
        "client_identities",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("value", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("assigned_by", sa.String(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "value", name="uq_client_identities_kind_value"),
    )
    op.create_table(
        "telemetry_batches",
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signal", sa.String(), nullable=False),
        sa.Column("token_id", sa.String(), nullable=True),
        sa.Column("owner_user_id", sa.String(), nullable=True),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("received_on", "id"),
        postgresql_partition_by="RANGE (received_on)",
    )


def downgrade() -> None:
    op.drop_table("telemetry_batches")
    op.drop_table("client_identities")
    op.drop_index("ix_client_session_events_order", table_name="client_session_events")
    op.drop_table("client_session_events")
    op.drop_index("ix_client_sessions_owner_last", table_name="client_sessions")
    op.drop_table("client_sessions")
```

Add to `_PK_COLUMNS` in `scripts/migrate_duckdb_to_pg/__init__.py`: `"client_session_events": ["part", "session_id", "event_key"]` and `"telemetry_batches": ["received_on", "id"]`.

- [ ] **Step 5: Write the repository**

`src/repositories/client_sessions_pg.py`:

```python
from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine

from src.session_telemetry.events import SessionEvent

_EVENT_COLUMNS = (
    "occurred_at", "rank", "seq", "kind", "model", "input_tokens", "output_tokens", "cache_read_tokens",
    "cache_write_tokens", "agent", "tool_name", "ref", "is_error", "attrs", "content",
)
_FILLABLE = ("model", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "agent", "tool_name", "ref", "is_error", "content")


@dataclass(frozen=True)
class Owner:
    user_id: str | None
    source: str | None
    identity_id: str | None = None


@dataclass(frozen=True)
class AppendResult:
    session_id: str
    inserted: int
    replaced: int
    created: bool


def _month(day: date) -> tuple[date, date]:
    lower = day.replace(day=1)
    upper = date(lower.year + (lower.month == 12), lower.month % 12 + 1, 1)
    return lower, upper


class ClientSessionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def ensure_partition(self, conn: Connection, table: str, lower: date, upper: date) -> None:
        suffix = lower.strftime("%Y_%m") if table == "client_session_events" else lower.strftime("%Y_%m_%d")
        name = f"{table}_{suffix}"
        conn.execute(sa.text("select pg_advisory_xact_lock(hashtext(:n))"), {"n": name})
        conn.execute(
            sa.text(
                f'create table if not exists "{name}" partition of "{table}" '
                f"for values from ('{lower.isoformat()}') to ('{upper.isoformat()}')"
            )
        )

    def append(
        self,
        events: Sequence[SessionEvent],
        *,
        source: str,
        owner: Owner | None = None,
        received_at: datetime | None = None,
        replace_source: str | None = None,
    ) -> list[AppendResult]:
        if source not in ("telemetry", "file"):
            raise ValueError(f"unknown source {source!r}")
        now = received_at or datetime.now(UTC)
        groups: dict[tuple[str, str], list[SessionEvent]] = {}
        for event in events:
            groups.setdefault((event.client, event.client_session_id), []).append(event)
        results: list[AppendResult] = []
        with self._engine.begin() as conn:
            for (client, client_session_id), group in sorted(groups.items()):
                results.append(self._append_session(conn, client, client_session_id, group, source, owner, now, replace_source))
        return results

    def _append_session(
        self,
        conn: Connection,
        client: str,
        client_session_id: str,
        events: list[SessionEvent],
        source: str,
        owner: Owner | None,
        now: datetime,
        replace_source: str | None,
    ) -> AppendResult:
        lower, upper = _month(now.date())
        created_row = conn.execute(
            sa.text(
                "insert into client_sessions (id, client, client_session_id, part, owner_user_id, owner_source, "
                "identity_id, first_received_at, last_received_at) values (:id, :c, :s, :p, :u, :os, :i, :now, :now) "
                "on conflict (client, client_session_id) do nothing returning id"
            ),
            {
                "id": str(uuid.uuid4()), "c": client, "s": client_session_id, "p": lower,
                "u": owner.user_id if owner else None, "os": owner.source if owner else None,
                "i": owner.identity_id if owner else None, "now": now,
            },
        ).first()
        session = conn.execute(
            sa.text("select id, part, owner_user_id from client_sessions where client = :c and client_session_id = :s for update"),
            {"c": client, "s": client_session_id},
        ).mappings().one()
        sid, part = session["id"], session["part"]
        self.ensure_partition(conn, "client_session_events", *_month(part))
        removed = 0
        if replace_source:
            removed = conn.execute(
                sa.text("delete from client_session_events where part = :p and session_id = :sid and source = :src"),
                {"p": part, "sid": sid, "src": replace_source},
            ).rowcount
        inserted = replaced = 0
        for event in events:
            row = {"part": part, "session_id": sid, "event_key": event.event_key, "source": source, "received_at": now}
            row.update({c: getattr(event, c) for c in _EVENT_COLUMNS})
            row["attrs"] = dict(event.attrs)
            outcome = self._upsert_event(conn, row, source)
            inserted += outcome == "inserted"
            replaced += outcome == "replaced"
        refs = sorted({e.ref for e in events if e.ref})
        if refs:
            self._anchor(conn, part, sid, refs)
        changed = inserted + replaced + removed
        conn.execute(
            sa.text(
                "update client_sessions set last_received_at = :now, "
                "revision = revision + case when :changed > 0 then 1 else 0 end, "
                "events = (select count(*) from client_session_events where part = :p and session_id = :sid), "
                "first_event_at = (select min(occurred_at) from client_session_events where part = :p and session_id = :sid), "
                "last_event_at = (select max(occurred_at) from client_session_events where part = :p and session_id = :sid), "
                "has_telemetry = has_telemetry or :tel, has_file = has_file or :file, "
                "owner_user_id = coalesce(owner_user_id, :u), owner_source = coalesce(owner_source, :os), "
                "identity_id = coalesce(identity_id, :i) where id = :sid"
            ),
            {
                "now": now, "changed": changed, "p": part, "sid": sid, "tel": source == "telemetry",
                "file": source == "file", "u": owner.user_id if owner else None,
                "os": owner.source if owner else None, "i": owner.identity_id if owner else None,
            },
        )
        return AppendResult(session_id=sid, inserted=inserted, replaced=replaced, created=created_row is not None)
```

Every statement that binds a row binds `attrs` as JSONB:

```python
    def _upsert_event(self, conn: Connection, row: dict[str, Any], source: str) -> str:
        columns = ", ".join(row)
        values = ", ".join(f":{c}" for c in row)
        statement = sa.text(
            f"insert into client_session_events ({columns}) values ({values}) "
            "on conflict (part, session_id, event_key) do nothing returning 1"
        ).bindparams(sa.bindparam("attrs", type_=JSONB))
        if conn.execute(statement, row).first() is not None:
            return "inserted"
        existing = conn.execute(
            sa.text("select source from client_session_events where part = :part and session_id = :session_id and event_key = :event_key for update"),
            row,
        ).scalar_one()
        if source == "file" and existing == "telemetry":
            assignments = ", ".join(f"{c} = :{c}" for c in (*_EVENT_COLUMNS, "source", "received_at"))
            conn.execute(
                sa.text(
                    f"update client_session_events set {assignments} "
                    "where part = :part and session_id = :session_id and event_key = :event_key"
                ).bindparams(sa.bindparam("attrs", type_=JSONB)),
                row,
            )
            return "replaced"
        fills = ", ".join(f"{c} = coalesce({c}, :{c})" for c in _FILLABLE)
        conn.execute(
            sa.text(
                f"update client_session_events set {fills} where part = :part and session_id = :session_id and event_key = :event_key"
            ).bindparams(sa.bindparam("attrs", type_=JSONB)),
            row,
        )
        return "kept"

    def _anchor(self, conn: Connection, part: date, sid: str, refs: list[str]) -> None:
        conn.execute(
            sa.text(
                "update client_session_events c set occurred_at = p.occurred_at "
                "from client_session_events p where c.part = :p and p.part = :p and c.session_id = :sid "
                "and p.session_id = :sid and c.ref = p.ref and c.ref = any(:refs) and c.source = 'telemetry' "
                "and c.occurred_at <> p.occurred_at and ((c.kind = 'response' and p.kind = 'usage') "
                "or (c.kind = 'tool_result' and p.kind = 'tool_call'))"
            ),
            {"p": part, "sid": sid, "refs": refs},
        )

    def get(self, session_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("select * from client_sessions where id = :id"), {"id": session_id}).mappings().first()
        return dict(row) if row else None

    def find(self, client: str, client_session_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("select * from client_sessions where client = :c and client_session_id = :s"),
                {"c": client, "s": client_session_id},
            ).mappings().first()
        return dict(row) if row else None

    def events(self, session_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select e.* from client_session_events e join client_sessions s on s.id = e.session_id and s.part = e.part "
                    "where s.id = :id order by e.occurred_at, e.rank, e.seq, e.event_key"
                ),
                {"id": session_id},
            ).mappings().all()
        return [dict(r) for r in rows]
```

The fill rule keeps `content` from the first writer, which is what `test_same_key_from_log_and_span_fills_empty_columns` pins. A row's `kind` never changes after insert.

- [ ] **Step 6: Register the repository**

In `src/repositories/__init__.py`: add `"client_sessions_repo"` to `__all__`; add to `_REGISTRY` next to `"session_facets"`:

```python
    "client_sessions": {
        PG: ("src.repositories.client_sessions_pg", "ClientSessionsPgRepository"),
    },
```

and next to `session_facets_repo`:

```python
def client_sessions_repo() -> Any:
    return _build("client_sessions")
```

- [ ] **Step 7: Run the repository tests and the schema guards**

Run: `.venv/bin/pytest tests/db_pg/test_client_sessions_pg.py tests/db_pg/test_alembic_roundtrip.py tests/db_pg/test_data_migration.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py -q -p no:randomly`
Expected: PASS. If `test_no_model_migration_drift` reports a diff for the partitioned tables, read it: a reported `remove_table` for a partition child means a test left a partition behind (none is created by the migration); a reported index or constraint difference means the model and the migration disagree and the model is fixed to match the migration.

- [ ] **Step 8: Commit**

```bash
git add src/models/client_sessions.py src/models/__init__.py migrations/versions/0190_client_sessions.py src/repositories/client_sessions_pg.py src/repositories/__init__.py scripts/migrate_duckdb_to_pg/__init__.py tests/db_pg/test_client_sessions_pg.py
git commit -m "feat(session-telemetry): client session store, partitioned by session month"
```

---

### Task 8: Stored rows back to transcript lines, and equivalence

**Files:**
- Create: `src/session_telemetry/legacy_turns.py`
- Test: `tests/test_session_telemetry_legacy_turns.py`

**Interfaces:**
- Consumes: rows shaped like `ClientSessionsPgRepository.events()` output (dicts with the event columns); `SessionEvent` (tests build rows from events with `rows_from_events`).
- Produces:
  - `legacy_turns(rows: Sequence[Mapping[str, Any]], *, client_session_id: str, include_agents: bool = True) -> list[dict]` — Claude Code transcript-line shape accepted by `services.session_processors.usage_lib.iter_events`, `compute_summary` and `iter_turn_usage`.
  - `rows_from_events(events: Sequence[SessionEvent]) -> list[dict]` — the same ordering and anchoring the repository applies, for tests and for Part 3's dry runs without a database.

Shaping rules: a `prompt` becomes a `user` line with `uuid` = key, `promptId`, and content `<command-name>/<name></command-name>` when `command_name` is set, else the text. A `usage` becomes an `assistant` line with `message.id`, `model`, `usage` (four counts under the Anthropic names) and empty content; it becomes the current assistant line when `agent` is null. `response` and `thinking` rows append a block to the assistant line whose `message.id` equals their `ref`, else to the current one, else to a new assistant line without usage. A `tool_call` appends a `tool_use` block (input parsed from JSON content, `{}` if not JSON) to the current main-thread assistant line. A `tool_result` becomes a `user` line with one `tool_result` block. With `include_agents=False`, rows with an `agent` are dropped. Timestamps are ISO `Z` strings.

- [ ] **Step 1: Write the failing tests**

```python
from services.session_pipeline.codex_rollout import convert
from services.session_processors.usage_lib import compute_summary, iter_events, iter_turn_usage
from src.session_telemetry.claude_code import events_from_logs, events_from_spans
from src.session_telemetry.legacy_turns import legacy_turns, rows_from_events
from src.session_telemetry.otlp import decode_logs, decode_traces
from src.session_telemetry.transcript import events_from_transcript
from tests.session_telemetry_fixtures import batches, transcript_lines

FIELDS = (
    "assistant_messages", "tool_calls", "tool_errors", "skill_invocations", "subagent_dispatches", "mcp_calls",
    "slash_commands", "distinct_tools", "distinct_skills", "primary_model", "input_tokens", "output_tokens",
    "cache_read_tokens", "cache_creation_tokens",
)


def _summary(turns):
    events = [e.__dict__ for e in iter_events(turns)]
    return compute_summary(turns, events)


def _telemetry_turns(name, include_agents):
    logs = [r for s, b in batches(name) if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches(name) if s == "traces" for x in decode_traces(b)]
    events = events_from_logs(logs) + events_from_spans(spans)
    sid = events[0].client_session_id
    return legacy_turns(rows_from_events(events), client_session_id=sid, include_agents=include_agents)


def test_summary_from_telemetry_equals_summary_from_the_file():
    for name in ("claude_rich", "claude_slash"):
        from_file = _summary(transcript_lines(name))
        from_telemetry = _summary(_telemetry_turns(name, include_agents=False))
        assert {k: from_telemetry[k] for k in FIELDS} == {k: from_file[k] for k in FIELDS}, name


def test_subagent_calls_add_tokens_and_turns():
    without = _telemetry_turns("claude_rich", include_agents=False)
    with_agents = _telemetry_turns("claude_rich", include_agents=True)
    assert _summary(with_agents)["input_tokens"] > _summary(without)["input_tokens"]
    assert len(list(iter_turn_usage(with_agents))) > len(list(iter_turn_usage(without)))


def test_file_round_trip_keeps_the_summary():
    for name in ("claude_rich", "claude_slash", "codex_basic"):
        lines = transcript_lines(name)
        client, sid, events = events_from_transcript(lines)
        if client == "codex":
            lines = convert(lines)
        original = _summary(lines)
        rebuilt = _summary(legacy_turns(rows_from_events(events), client_session_id=sid))
        assert {k: rebuilt[k] for k in FIELDS} == {k: original[k] for k in FIELDS}, name


def test_every_usage_turn_has_a_stable_uuid():
    turns = _telemetry_turns("claude_rich", include_agents=True)
    uuids = [t["turn_uuid"] for t in iter_turn_usage(turns)]
    assert all(uuids) and len(uuids) == len(set(uuids))
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/test_session_telemetry_legacy_turns.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from src.session_telemetry.events import SessionEvent

_ANCHORED = {"response": "usage", "tool_result": "tool_call"}


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def rows_from_events(events: Sequence[SessionEvent]) -> list[dict]:
    merged: dict[str, dict] = {}
    for event in events:
        row = dict(event.__dict__)
        row["attrs"] = dict(event.attrs)
        if event.event_key in merged:
            current = merged[event.event_key]
            for column, value in row.items():
                if current.get(column) is None and value is not None:
                    current[column] = value
        else:
            merged[event.event_key] = row
    by_ref = {(r["kind"], r["ref"]): r["occurred_at"] for r in merged.values() if r.get("ref")}
    for row in merged.values():
        parent = _ANCHORED.get(row["kind"])
        if parent and (parent, row.get("ref")) in by_ref:
            row["occurred_at"] = by_ref[(parent, row["ref"])]
    return sorted(merged.values(), key=lambda r: (r["occurred_at"], r["rank"], r["seq"], r["event_key"]))


def _tool_input(content: str | None) -> dict:
    try:
        value = json.loads(content) if content else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def legacy_turns(rows: Sequence[Mapping[str, Any]], *, client_session_id: str, include_agents: bool = True) -> list[dict]:
    lines: list[dict] = []
    by_message: dict[str, dict] = {}
    current: dict | None = None

    def base(kind: str, row: Mapping[str, Any]) -> dict:
        return {"type": kind, "uuid": row["event_key"], "timestamp": _iso(row["occurred_at"]), "sessionId": client_session_id}

    def assistant(row: Mapping[str, Any], message_id: str | None) -> dict:
        line = base("assistant", row)
        line["message"] = {"id": message_id, "role": "assistant", "model": row.get("model"), "content": []}
        lines.append(line)
        if message_id:
            by_message[message_id] = line
        return line

    for row in rows:
        if row.get("agent") and not include_agents:
            continue
        kind = row["kind"]
        if kind == "prompt":
            line = base("user", row)
            line["promptId"] = row["event_key"][2:]
            command = (row.get("attrs") or {}).get("command_name")
            text = f"<command-name>/{command}</command-name>" if command else (row.get("content") or "")
            line["message"] = {"role": "user", "content": text}
            lines.append(line)
        elif kind == "usage":
            line = assistant(row, row.get("ref") or row["event_key"])
            line["message"]["usage"] = {
                "input_tokens": row.get("input_tokens") or 0,
                "output_tokens": row.get("output_tokens") or 0,
                "cache_read_input_tokens": row.get("cache_read_tokens") or 0,
                "cache_creation_input_tokens": row.get("cache_write_tokens") or 0,
            }
            if not row.get("agent"):
                current = line
        elif kind in ("response", "thinking"):
            target = by_message.get(row.get("ref") or "") or current or assistant(row, None)
            block = {"type": "text", "text": row.get("content") or ""} if kind == "response" else {"type": "thinking", "thinking": row.get("content") or ""}
            target["message"]["content"].append(block)
        elif kind == "tool_call":
            target = current or assistant(row, None)
            target["message"]["content"].append(
                {"type": "tool_use", "id": row.get("ref"), "name": row.get("tool_name"), "input": _tool_input(row.get("content"))}
            )
        elif kind == "tool_result":
            line = base("user", row)
            line["message"] = {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": row.get("ref"), "is_error": bool(row.get("is_error")), "content": row.get("content")}],
            }
            lines.append(line)
    return lines
```

- [ ] **Step 4: Run them to see them pass**

Run: `.venv/bin/pytest tests/test_session_telemetry_legacy_turns.py -q`
Expected: PASS (4 tests). If `test_summary_from_telemetry_equals_summary_from_the_file` fails on `tool_calls` or `tool_errors`, print `iter_events` output of both sides; the measured design reached equality with tool calls taken from spans (Task 4), so look for a span-derived call that did not attach to an assistant line.

- [ ] **Step 5: Commit**

```bash
git add src/session_telemetry/legacy_turns.py tests/test_session_telemetry_legacy_turns.py
git commit -m "feat(session-telemetry): rebuild transcript lines from stored events"
```

---

### Task 9: Store round trip, changelog, draft PR

**Files:**
- Test: `tests/db_pg/test_client_sessions_pg.py` (add one test)
- Create: `changelog.d/session-telemetry-store.md`

- [ ] **Step 1: Add the end-to-end store test**

```python
def test_captured_session_through_the_store_keeps_the_summary(repo):
    from services.session_processors.usage_lib import compute_summary, iter_events
    from src.session_telemetry.claude_code import events_from_logs, events_from_spans
    from src.session_telemetry.legacy_turns import legacy_turns
    from src.session_telemetry.otlp import decode_logs, decode_traces
    from tests.session_telemetry_fixtures import batches, transcript_lines

    for signal, body in batches("claude_rich"):
        events = events_from_logs(decode_logs(body)) if signal == "logs" else events_from_spans(decode_traces(body))
        if events:
            repo.append(events, source="telemetry", received_at=T0)
    sid = events_from_logs([r for s, b in batches("claude_rich") if s == "logs" for r in decode_logs(b)])[0].client_session_id
    row = repo.find("claude_code", sid)
    turns = legacy_turns(repo.events(row["id"]), client_session_id=sid, include_agents=False)
    file_turns = transcript_lines("claude_rich")
    a = compute_summary(turns, [e.__dict__ for e in iter_events(turns)])
    b = compute_summary(file_turns, [e.__dict__ for e in iter_events(file_turns)])
    for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens", "tool_calls", "tool_errors"):
        assert a[key] == b[key], key
```

- [ ] **Step 2: Run it**

Run: `.venv/bin/pytest tests/db_pg/test_client_sessions_pg.py -q`
Expected: PASS.

- [ ] **Step 3: Changelog fragment**

`changelog.d/session-telemetry-store.md`:

```markdown
### Internal

- Postgres tables and a repository for storing coding-agent sessions as one row per event, with mappers for Claude Code and Codex telemetry and for transcript files. Nothing reads or writes them yet.
```

- [ ] **Step 4: Verify and open the draft PR**

Run: `python3 scripts/verify_syncmap.py` and `.venv/bin/pytest tests/test_session_telemetry_*.py tests/db_pg/test_client_sessions_pg.py tests/db_pg/test_alembic_roundtrip.py tests/test_changelog_integrity.py -q`
Expected: clean and PASS.

```bash
git add tests/db_pg/test_client_sessions_pg.py changelog.d/session-telemetry-store.md
git commit -m "test(session-telemetry): captured session survives the store"
git push -u origin HEAD
gh pr create --draft --title "Session telemetry store: tables, mappers, reader" --body-file <body file>
```

The PR body states what the PR does, that nothing calls the new code yet, the measurements from the spec's appendix that the design rests on, and ends with the generated-with footer. Watch CI with `gh pr checks <n> --watch` and fix failures from its logs.

---

## Part 2 — Endpoint, tokens, ownership (PR 2)

Expanded into its own plan: `docs/superpowers/plans/2026-10-04-session-telemetry-ingest-part2.md`. The list below is the original outline.

Expanded into steps once Part 1 has merged. Part 1 changed the writer interface: the route calls `ensure_month(received_at)` and `ensure_day(received_at)` (each its own short transaction), then, in ONE transaction, `SET LOCAL synchronous_commit = off`, inserts the raw body into `telemetry_batches`, and calls `append_in(conn, events, source="telemetry", owner=..., received_at=...)`. `append_in` applies the owner rule under the session lock and raises `SessionOwnerConflict` for a second verified owner; `AppendResult.changed` decides which sessions get a projection job. First commit of Part 2: clamp token counts in `transcript.py` with `as_count`, and reject `replace_source="file"` on a telemetry write. Tasks:

1. **`telemetry` token scope.** `app/api/tokens.py::mint_pat` accepts `expires_in_days=None` only when `scope == "telemetry"`; `app/auth/pat_resolver.py::resolve_token_to_user` refuses a `telemetry` scope unless a new `allow_telemetry_scope=True` is passed, the same pattern as `allow_data_app_git_scope`. Tests: every route outside the OTLP routes refuses it (pinned route set, as `tests/test_data_app_service_scope.py` does); minting a non-expiring token with any other scope still returns `400`.
2. **Owner resolution.** `src/session_telemetry/ownership.py`: `resolve_owner(token_user, resource_attrs, record_attrs) -> Owner` implementing the spec's five-row table and `client_identities` upsert by strongest identifier. The replacement rule already lives in `append_in` (Part 1). Decide whether a `SessionOwnerConflict` rolls back the whole request or skips that session. Tests: one per table row.
3. **Routes.** `app/api/otlp.py`: `POST /api/otlp/v1/logs|traces|metrics`, mounted in the API role; gzip with a streaming 8 MB cap; an `asyncio.Semaphore(8)` taken before the body is read with a 5 second wait, then `503` + `Retry-After: 5`; `401/413/415/400` as in the spec; raw body into `telemetry_batches` (daily partition via `ensure_partition`) and events through the repository in one transaction with `SET LOCAL synchronous_commit = off`; protobuf `Export*ServiceResponse` body. The typed `501` on a DuckDB instance. Audit posture: exempt, with a reason from `EXEMPT_REASONS`. Tests: each status code; replay of all fixture batches gives the same rows as Part 1's store test; the slot limit with 9 concurrent requests.
4. **Identity operations.** REST `GET /api/admin/telemetry/ingest`, `GET/PUT/DELETE /api/admin/telemetry/identities…` (`require_admin`, assignment audited via `log_safe` with new catalog actions), CLI `agnes admin telemetry ingest-status|identities|assign|unassign`, MCP tools `admin_telemetry_ingest_status`, `admin_telemetry_identities`, `admin_telemetry_identity_assign`, `admin_telemetry_identity_unassign`, API reference rows, PG smoke coverage. Assigning re-owns existing sessions of that identity.
5. **Purge and retention.** `src/session_purge.py`: account purge deletes the account's `client_sessions` rows and their events; transcript retention drops whole expired months and deletes expired sessions by row in a month held back past 31 days; a daily job drops `telemetry_batches` partitions older than 7 days. Tests in `tests/db_pg/test_session_purge_pg.py`.
6. **Linux load check.** Repeat the measured burst (100 and 300 bodies of 4 MB at once) against the route in the `python:3.13-slim` image; record peak memory and failures in the PR body.

## Part 3 — Projection into the overviews (PR 3)

Expanded into steps once Part 2 has merged. Tasks:

1. **Projection job.** `app/worker/kinds_client_session_projection.py`: a light-lane job keyed by the session id, enqueued after commit with a 30 second `run_after`; it reads `events()`, runs `legacy_turns` and the existing `iter_events`, `compute_summary`, `iter_turn_usage`, and writes `usage_session_summary`, `usage_turns` (with the new `agent` column) and `usage_events` under the session's `legacy_key` (`telemetry/<client>-<client_session_id>.jsonl` for a new session).
2. **Columns.** Alembic revision: `usage_session_summary.origin` (nullable String), `usage_turns.agent` (nullable String), both Postgres-only; models updated.
3. **Merge with uploaded files.** `services/session_processors/usage.py`: before processing, look the file's session up in the store; when found, write the file through `events_from_transcript` + `append(source="file", replace_source="telemetry" if client == "codex" else None)` and stop. When the first telemetry batch arrives for a session that already has a summary row from a file, the session adopts that row's `session_file` as `legacy_key` and the file is written into the store. A session with two summary rows is reported in the ingest status. Tests: the spec's three merge cases each end in one summary row.
4. **Overviews.** `src/repositories/usage_pg.py` and `app/api/admin_sessions.py`: `source`, `client`, `identity`, `subagent_tokens` on every row; filter values `upload` and `telemetry` beside `chat` and `cli`; KPI split by source; the same fields in `cli/commands/admin_sessions.py` and the MCP `activity` tool; the upload-only label "does not include subagents".
5. **Viewer fallback.** Transcript, search and download find a store session when no file exists, render it through `_render_transcript(legacy_turns(...))`, and keep the `session.transcript_view` audit entry.
6. **Documentation and terms.** A user documentation page under `app/user_docs/` (requires the Postgres backend), `GLOSSARY.md` entries for session source, client identity and claimed identity, the changelog fragment.
7. **Per-subagent split.** Tool rows of a subagent carry its `agent_id` (from the `claude_code.tool` span), usage and response rows its name (`agent.name` on the log). Make the value one name everywhere: resolve the tool span's name in the batch from the `claude_code.llm_request` span with the same `agent_id` or the parent Agent call's `subagent_type`, keep `agent_id` in `attrs`. Then give `legacy_turns` a current assistant line per agent, so a subagent's tool calls attach to the subagent's own model call, not the main thread's Agent call; `usage_turns.agent` relies on both. Without traces, subagent tool calls stay on the main thread.
8. **Live check.** Real Claude Code and Codex sessions against a development instance; numbers in the overview compared with the clients' own reports.
