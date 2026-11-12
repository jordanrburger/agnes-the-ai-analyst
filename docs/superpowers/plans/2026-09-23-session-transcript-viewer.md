# Session Transcript Viewer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `/admin/sessions/{username}/{session_file}` into a turn-based,
trace-explorer-style viewer: turns with waterfalls, readable inputs/outputs,
loud errors, per-item attributes, and a "Hide tool calls" toggle.

**Architecture:** The server serializer (`_render_transcript` in
`app/api/admin_sessions.py`) passes through metadata it currently drops and adds
`session_meta` + `turn_costs`. The client splits into two static files. The
first, `session_transcript_model.js`, is pure and DOM-free: grouping, turns,
waterfall maths, content classification and CSV parsing, all unit-tested
through node. The second, `session_transcript.js`, handles DOM rendering and
mounts on the template shell. Markdown renders through the existing
`AgnesIssueMarkdown.render()` (`app/web/static/js/issue_markdown.js`), which
builds nodes and never produces an HTML string.

**Tech Stack:** FastAPI, Jinja2, vanilla ES5-style JS (no build step), pytest
with node for JS behaviour tests.

**Spec:** `docs/superpowers/specs/2026-09-23-session-transcript-viewer-design.md`

## Global Constraints

- No schema change, no new route, no new repository. Response keys `summary`,
  `tokens`, `counts`, `events`, `freshness` keep their current shape. New keys
  are only added.
- Transcript content is untrusted. Render it with `textContent` /
  `createElement` only. Never assign file-derived strings to `innerHTML`.
  Markdown goes only through `window.AgnesIssueMarkdown.render(text)`, which
  returns a `DocumentFragment` (this supersedes the spec's `renderMarkdownSafe`
  mention, which exists only inside `chat.js`).
- CSS uses `--ds-*` tokens only and no raw hex in new rules. Page CSS stays in
  `{% block head_extra %}`.
- Waterfall colours: assistant `--ds-primary`, tool `--ds-accent-warn-line`,
  user `--ds-kind-agent`, error `--ds-accent-danger-line`.
- Detection runs on the first 256 KiB only (`MAX_CLASSIFY = 262144`). Tables are
  capped at 200 rows.
- URL: `?tools=hidden` is the new toggle. Legacy `?view=conversation` maps to
  hidden, and `?view=all|tools` maps to shown. `#ev-N` permalinks keep working.
- Missing metadata is omitted, never rendered as `undefined` / `null`.
- Tests: run inside the activated venv (`source .venv/bin/activate`). Node
  tests skip when `node` is absent.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Claude Code writes one assistant message across several JSONL lines,
   each repeating the same `message.id` and `usage`.** Per-turn tokens and
   cost must count each `message.id` once. Pinned in Task 1
   (`test_usage_attached_once_per_message_id`) and Task 2.
2. **Injected user lines (`isMeta: true`, e.g. `<command-name>` caveats) must
   not start a turn.** Otherwise a slash command splits a turn in two. Pinned
   in Task 1 (`is_meta` passthrough), Task 2 (server) and Task 3 (client).
3. **A user line with two text blocks must stay one turn** (same line uuid).
   Pinned in Task 3 (`test_two_text_blocks_one_line_one_turn`) and in the
   server/client agreement test.
4. **Prose that happens to contain commas must not render as a table.**
   Pinned in Task 3 (`test_prose_with_commas_is_not_csv`).
5. **A chat export with identical timestamps must not draw zero-width bars
   labelled as measurements.** Sequence mode applies. Pinned in Task 3
   (`test_sequence_mode_when_no_wall_time`).

---

## File Structure

- Modify `app/api/admin_sessions.py`: extend `_render_transcript` with metadata
  passthrough. Add `_session_meta(turns)` and `_turn_costs(turns)`, then wire
  both into `transcript()`.
- Create `app/web/static/js/session_transcript_model.js`: pure helpers exported
  as `AgnesTranscriptModel` (moves `buildCards`, adds the rest).
- Create `app/web/static/js/session_transcript.js`: the DOM view (the moved
  IIFE, rewritten).
- Modify `app/web/templates/admin_session_detail.html`: shell, CSS and script
  tags only.
- Create `tests/_transcript_js.py`: a shared node runner for the model file.
- Modify these tests:
  - `tests/test_admin_sessions_transcript.py`
  - `tests/test_session_transcript_grouping_behavior.py`
  - `tests/test_session_transcript_tool_pairing.py`
  - `tests/test_session_detail_tokens.py`
  - `tests/test_session_tool_call_totals.py`
- Create `tests/test_session_transcript_model.py`: node behaviour tests for the
  new helpers.
- Create `changelog.d/session-transcript-viewer.md`.

---

### Task 1: Server — pass metadata through `_render_transcript`, add `session_meta`

**Files:**
- Modify: `app/api/admin_sessions.py` (`_render_transcript` ~L1433-1530; `transcript()` ~L1822-1919)
- Test: `tests/test_admin_sessions_transcript.py`

**Interfaces:**
- Produces: every event may now carry `parent_uuid: str`,
  `is_sidechain: bool`, `is_meta: bool` (only when `True`). Assistant-line
  events may carry `model: str`, `message_id: str` and `stop_reason: str`. The
  first event of the first line of each `message.id` carries `usage: {input,
  output, cache_read, cache_creation}` (ints). `tool_result` events may carry
  `duration_ms: int|float`.
- Produces: `_session_meta(turns: list[dict]) -> dict` with optional keys
  `session_id`, `cwd`, `git_branch`, `cli_version`, `models: list[str]`.
  The response adds `"session_meta"`.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_admin_sessions_transcript.py`)

```python
from app.api.admin_sessions import _session_meta


def _line(ltype, uuid, content, **extra):
    msg = {"role": "assistant" if ltype == "assistant" else "user", "content": content}
    for k in ("model", "id", "stop_reason", "usage"):
        if k in extra:
            msg[k] = extra.pop(k)
    return {"type": ltype, "uuid": uuid, "timestamp": "2026-09-22T10:00:00.000Z", "message": msg, **extra}


USAGE = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 7}


class TestMetadataPassthrough:
    def test_assistant_event_carries_model_stop_reason_and_ids(self):
        events = _render_transcript(
            [
                _line(
                    "assistant",
                    "a1",
                    [{"type": "text", "text": "hi"}],
                    model="claude-opus-4-8",
                    id="msg_1",
                    stop_reason="end_turn",
                    usage=USAGE,
                    parentUuid="u0",
                    isSidechain=False,
                )
            ]
        )
        ev = events[0]
        assert ev["model"] == "claude-opus-4-8"
        assert ev["message_id"] == "msg_1"
        assert ev["stop_reason"] == "end_turn"
        assert ev["parent_uuid"] == "u0"
        assert ev["is_sidechain"] is False
        assert ev["usage"] == {"input": 10, "output": 5, "cache_read": 100, "cache_creation": 7}

    def test_usage_attached_once_per_message_id(self):
        """Claude Code splits one message over several lines with the SAME id
        and the SAME usage; attaching it per line would double-count."""
        events = _render_transcript(
            [
                _line("assistant", "a1", [{"type": "text", "text": "x"}], id="msg_1", usage=USAGE),
                _line(
                    "assistant",
                    "a2",
                    [{"type": "tool_use", "id": "tu", "name": "Bash", "input": {}}],
                    id="msg_1",
                    usage=USAGE,
                ),
            ]
        )
        assert [("usage" in e) for e in events] == [True, False]

    def test_usage_once_per_line_when_no_message_id(self):
        events = _render_transcript(
            [
                _line(
                    "assistant",
                    "a1",
                    [{"type": "text", "text": "x"}, {"type": "text", "text": "y"}],
                    usage=USAGE,
                ),
                _line("assistant", "a2", [{"type": "text", "text": "z"}], usage=USAGE),
            ]
        )
        assert [("usage" in e) for e in events] == [True, False, True]

    def test_tool_result_duration_ms_only_when_numeric(self):
        good = _line(
            "user",
            "u1",
            [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}],
            toolUseResult={"durationMs": 1234},
        )
        bad = _line(
            "user",
            "u2",
            [{"type": "tool_result", "tool_use_id": "t2", "content": "ok"}],
            toolUseResult={"durationMs": "slow"},
        )
        not_dict = _line(
            "user",
            "u3",
            [{"type": "tool_result", "tool_use_id": "t3", "content": "ok"}],
            toolUseResult="Error: boom",
        )
        events = _render_transcript([good, bad, not_dict])
        assert events[0]["duration_ms"] == 1234
        assert "duration_ms" not in events[1]
        assert "duration_ms" not in events[2]

    def test_is_meta_only_present_when_true(self):
        events = _render_transcript(
            [
                _line("user", "u1", "<command-name>/clear</command-name>", isMeta=True),
                _line("user", "u2", "real question"),
            ]
        )
        assert events[0]["is_meta"] is True
        assert "is_meta" not in events[1]

    def test_malformed_metadata_is_dropped_not_passed(self):
        events = _render_transcript(
            [
                _line(
                    "assistant",
                    "a1",
                    [{"type": "text", "text": "x"}],
                    model=42,
                    stop_reason=["x"],
                    usage="lots",
                    parentUuid={"a": 1},
                )
            ]
        )
        ev = events[0]
        for k in ("model", "stop_reason", "usage", "parent_uuid"):
            assert k not in ev


class TestSessionMeta:
    def test_first_value_wins_and_models_in_first_use_order(self):
        turns = [
            {"type": "summary", "summary": "x"},
            {"type": "user", "sessionId": "s-1", "cwd": "/w", "gitBranch": "main", "version": "2.1.0", "message": {}},
            {"type": "assistant", "cwd": "/other", "message": {"model": "claude-sonnet-5"}},
            {"type": "assistant", "message": {"model": "claude-opus-4-8"}},
            {"type": "assistant", "message": {"model": "claude-sonnet-5"}},
        ]
        assert _session_meta(turns) == {
            "session_id": "s-1",
            "cwd": "/w",
            "git_branch": "main",
            "cli_version": "2.1.0",
            "models": ["claude-sonnet-5", "claude-opus-4-8"],
        }

    def test_absent_fields_are_omitted(self):
        assert _session_meta([{"type": "user", "message": {"content": "hi"}}]) == {}

    def test_non_string_values_ignored(self):
        assert _session_meta([{"type": "user", "cwd": 5, "gitBranch": None}]) == {}
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `source .venv/bin/activate && pytest tests/test_admin_sessions_transcript.py -q`
Expected: FAIL. You'll see `ImportError: cannot import name '_session_meta'` (or, if that import is removed, the passthrough assertions fail).

- [ ] **Step 3: Implement.** In `app/api/admin_sessions.py`, add these helpers above `_render_transcript`:

```python
def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _usage_block(usage: Any) -> dict | None:
    """Map a raw ``message.usage`` onto the viewer's four token kinds, or None
    when it is absent or malformed (same field mapping as
    ``_sum_usage_from_turns``)."""
    if not isinstance(usage, dict) or not usage:
        return None
    out = {}
    for src_key, out_key in (
        ("input_tokens", "input"),
        ("output_tokens", "output"),
        ("cache_read_input_tokens", "cache_read"),
        ("cache_creation_input_tokens", "cache_creation"),
    ):
        v = usage.get(src_key)
        out[out_key] = v if isinstance(v, int) and not isinstance(v, bool) else 0
    return out


def _line_meta(turn: dict) -> dict:
    """Per-line metadata copied onto every event emitted from ``turn``.
    Only well-typed values are copied; anything else is omitted."""
    meta: dict[str, Any] = {}
    parent = _str_or_none(turn.get("parentUuid"))
    if parent:
        meta["parent_uuid"] = parent
    if isinstance(turn.get("isSidechain"), bool):
        meta["is_sidechain"] = turn["isSidechain"]
    if turn.get("isMeta") is True:
        meta["is_meta"] = True
    if turn.get("type") == "assistant":
        msg = turn.get("message") or {}
        if isinstance(msg, dict):
            for src, dst in (("model", "model"), ("id", "message_id"), ("stop_reason", "stop_reason")):
                v = _str_or_none(msg.get(src))
                if v:
                    meta[dst] = v
    return meta


def _session_meta(turns: list[dict]) -> dict:
    """Session-level facts for the viewer header: the FIRST line carrying each
    field wins; ``models`` lists distinct assistant models in first-use order.
    Absent fields are omitted rather than null-filled."""
    meta: dict[str, Any] = {}
    models: list[str] = []
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        for src, dst in (("sessionId", "session_id"), ("cwd", "cwd"), ("gitBranch", "git_branch"), ("version", "cli_version")):
            if dst not in meta:
                v = _str_or_none(turn.get(src))
                if v:
                    meta[dst] = v
        if turn.get("type") == "assistant":
            msg = turn.get("message") or {}
            model = _str_or_none(msg.get("model")) if isinstance(msg, dict) else None
            if model and model not in models:
                models.append(model)
    if models:
        meta["models"] = models
    return meta
```

Then change `_render_transcript`'s second loop. Replace the loop body from `for turn in turns:` through the end of the function with the version below. It keeps every existing branch and adds `**meta`, usage-once and `duration_ms`:

```python
    events: list[dict] = []
    usage_seen: set[str] = set()
    for turn in turns:
        ttype = turn.get("type")
        if ttype not in ("user", "assistant"):
            continue
        ts = turn.get("timestamp")
        uuid = turn.get("uuid")
        msg = turn.get("message", {}) or {}
        role = msg.get("role") or ttype
        content = msg.get("content")
        meta = _line_meta(turn)

        # Usage belongs to the MESSAGE, not the line: Claude Code writes one
        # assistant message across several lines that repeat the same id and
        # the same usage. Attach it to the first event of the first line of
        # each message id (per line when there is no id), so a client-side sum
        # never double-counts.
        usage = _usage_block(msg.get("usage")) if ttype == "assistant" else None
        if usage is not None:
            usage_key = meta.get("message_id") or f"line:{id(turn)}"
            if usage_key in usage_seen:
                usage = None
            else:
                usage_seen.add(usage_key)

        duration_ms = None
        tur = turn.get("toolUseResult")
        if isinstance(tur, dict):
            d = tur.get("durationMs")
            if isinstance(d, (int, float)) and not isinstance(d, bool):
                duration_ms = d

        line_events: list[dict] = []
        if isinstance(content, str):
            line_events.append({"kind": "text", "role": role, "text": content, "ts": ts, "uuid": uuid})
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    # Same unvalidated input as _flatten_text_content above. This
                    # branch never raised, it just passed a non-string straight
                    # into an event field the API documents as text (the UI then
                    # renders it by coercion). Drop the block instead.
                    text = block.get("text")
                    if not isinstance(text, str):
                        continue
                    line_events.append({"kind": "text", "role": role, "text": text, "ts": ts, "uuid": uuid})
                elif btype == "tool_use":
                    line_events.append(
                        {
                            "kind": "tool_use",
                            "tool_name": block.get("name"),
                            "input": block.get("input"),
                            "tool_use_id": block.get("id"),
                            "ts": ts,
                            "uuid": uuid,
                        }
                    )
                elif btype == "tool_result":
                    ev = {
                        "kind": "tool_result",
                        "tool_use_id": block.get("tool_use_id"),
                        "tool_name": tool_names.get(block.get("tool_use_id") or "") or None,
                        "is_error": bool(block.get("is_error", False)),
                        "text": _flatten_text_content(block.get("content")),
                        "ts": ts,
                        "uuid": uuid,
                    }
                    if duration_ms is not None:
                        ev["duration_ms"] = duration_ms
                    line_events.append(ev)
        for i, ev in enumerate(line_events):
            ev.update(meta)
            if i == 0 and usage is not None:
                ev["usage"] = usage
        events.extend(line_events)
    return events
```

Note on `f"line:{id(turn)}"`: the key exists only for the lifetime of this
call, where `turn` stays alive, so `id()` is unique. Add a one-line comment
saying so.

In `transcript()`, after `counts = _count_tools_from_events(events)` add
`session_meta = _session_meta(turns)`. Add `"session_meta": session_meta,` to
`body` right after `"events": events,`.

Also update the `_render_transcript` docstring. Add one paragraph: "Each event
also carries its line's metadata (`parent_uuid`, `is_sidechain`, `is_meta`, and
for assistant lines `model` / `message_id` / `stop_reason`); `usage` rides once
per message id; `tool_result` events carry `duration_ms` from
`toolUseResult.durationMs` when numeric."

- [ ] **Step 4: Run the tests to verify they pass, plus the neighbours**

Run: `pytest tests/test_admin_sessions_transcript.py tests/test_session_transcript_tool_pairing.py tests/test_session_detail_tokens.py -q`
Expected: PASS. If an existing test compares a full event dict with `==`, it
fails only because of the added keys. Update that expected dict to include the
new keys and don't weaken the assertion.

- [ ] **Step 5: Commit**

```bash
git add app/api/admin_sessions.py tests/test_admin_sessions_transcript.py
git commit -m "Session transcript: pass per-line metadata and session_meta through

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Server — per-turn cost (`turn_costs`)

**Files:**
- Modify: `app/api/admin_sessions.py`
- Test: `tests/test_admin_sessions_transcript.py`

**Interfaces:**
- Consumes: `_usage_block`, `_str_or_none` (Task 1); `src.llm_pricing.cost_usd(*, model, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens) -> float` and `resolve_price_key(model) -> str | None`.
- Produces: `_is_turn_start_line(turn: dict) -> bool` and
  `_turn_costs(turns: list[dict]) -> list[dict]`. The latter returns
  `[{"turn_key": str, "cost_usd": float | None}]` in turn order. `turn_key` is
  the starting user line's `uuid`, or `"_start"` for lines before the first
  user message. Turns whose starting line has no uuid are skipped. Response
  key: `"turn_costs"`.
- Turn-start rule (must match Task 3's client rule exactly): a line with
  `type == "user"`, NOT `isMeta is True`, and whose `message.content` is a
  non-empty string OR a list containing at least one `{"type": "text"}` block
  with a string `text`.

- [ ] **Step 1: Write the failing tests**

```python
from app.api.admin_sessions import _turn_costs


class TestTurnCosts:
    def _asst(self, uuid, mid, model="claude-opus-4-8", usage=None):
        return _line(
            "assistant",
            uuid,
            [{"type": "text", "text": "r"}],
            id=mid,
            model=model,
            usage=usage or {"input_tokens": 1_000_000, "output_tokens": 0},
        )

    def test_two_turns_priced_separately_and_message_id_counted_once(self):
        from src.llm_pricing import cost_usd

        turns = [
            _line("user", "u1", "first"),
            self._asst("a1", "m1"),
            self._asst("a1b", "m1"),  # same message split over two lines
            _line("user", "tr", [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]),
            _line("user", "u2", [{"type": "text", "text": "second"}]),
            self._asst("a2", "m2"),
        ]
        one = cost_usd(model="claude-opus-4-8", input_tokens=1_000_000)
        out = _turn_costs(turns)
        assert [t["turn_key"] for t in out] == ["u1", "u2"]
        assert out[0]["cost_usd"] == round(one, 6)
        assert out[1]["cost_usd"] == round(one, 6)

    def test_lines_before_first_user_form_start_turn(self):
        out = _turn_costs([self._asst("a0", "m0"), _line("user", "u1", "q")])
        assert [t["turn_key"] for t in out] == ["_start", "u1"]

    def test_meta_user_line_does_not_start_a_turn(self):
        out = _turn_costs(
            [
                _line("user", "u1", "q"),
                _line("user", "m", "<command-name>/x</command-name>", isMeta=True),
                self._asst("a1", "m1"),
            ]
        )
        assert [t["turn_key"] for t in out] == ["u1"]

    def test_unpriceable_model_gives_null_cost(self):
        out = _turn_costs([_line("user", "u1", "q"), self._asst("a1", "m1", model="gpt-something")])
        assert out == [{"turn_key": "u1", "cost_usd": None}]

    def test_turn_without_usage_gives_null_cost(self):
        out = _turn_costs([_line("user", "u1", "q")])
        assert out == [{"turn_key": "u1", "cost_usd": None}]
```

- [ ] **Step 2: Run to verify fail**

Run: `pytest tests/test_admin_sessions_transcript.py -k TurnCosts -q`
Expected: FAIL with `ImportError: cannot import name '_turn_costs'`.

- [ ] **Step 3: Implement** (below `_session_meta`)

```python
def _is_turn_start_line(turn: dict) -> bool:
    """A real user message opens a turn: tool-result echoes and injected
    ``isMeta`` lines (slash-command caveats) do not. MIRRORED by
    ``isTurnStart`` in static/js/session_transcript_model.js — the two must
    agree, and tests/test_session_transcript_model.py asserts they do."""
    if turn.get("type") != "user" or turn.get("isMeta") is True:
        return False
    content = (turn.get("message") or {}).get("content") if isinstance(turn.get("message"), dict) else None
    if isinstance(content, str):
        return bool(content)
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) for b in content)
    return False


def _turn_costs(turns: list[dict]) -> list[dict]:
    """USD cost per turn, priced by ``src.llm_pricing`` so the browser never
    carries its own price table. Usage counts once per ``message.id`` (see
    ``_render_transcript``). ``cost_usd`` is None when the turn has no usage
    or uses a model the price table does not know — an unknown model would
    otherwise be priced at the default tier and read as a measurement."""
    from src.llm_pricing import cost_usd, resolve_price_key

    out: list[dict] = []
    current: dict | None = None
    seen: set[str] = set()
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        if _is_turn_start_line(turn):
            key = _str_or_none(turn.get("uuid"))
            current = {"turn_key": key, "by_model": {}, "priceable": True}
            out.append(current)
            continue
        if turn.get("type") != "assistant":
            continue
        if current is None:
            current = {"turn_key": "_start", "by_model": {}, "priceable": True}
            out.append(current)
        msg = turn.get("message") or {}
        if not isinstance(msg, dict):
            continue
        usage = _usage_block(msg.get("usage"))
        if usage is None:
            continue
        mid = _str_or_none(msg.get("id")) or f"line:{id(turn)}"
        if mid in seen:
            continue
        seen.add(mid)
        model = _str_or_none(msg.get("model"))
        if resolve_price_key(model) is None:
            current["priceable"] = False
        agg = current["by_model"].setdefault(model, {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0})
        for k in agg:
            agg[k] += usage[k]
    result = []
    for t in out:
        if t["turn_key"] is None:
            continue
        cost = None
        if t["by_model"] and t["priceable"]:
            cost = round(
                sum(
                    cost_usd(
                        model=m,
                        input_tokens=u["input"],
                        output_tokens=u["output"],
                        cache_read_tokens=u["cache_read"],
                        cache_creation_tokens=u["cache_creation"],
                    )
                    for m, u in t["by_model"].items()
                ),
                6,
            )
        result.append({"turn_key": t["turn_key"], "cost_usd": cost})
    return result
```

In `transcript()`, add `turn_costs = _turn_costs(turns)` and `"turn_costs": turn_costs,` to `body`.

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_admin_sessions_transcript.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/api/admin_sessions.py tests/test_admin_sessions_transcript.py
git commit -m "Session transcript: price each turn server-side

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Client model — `session_transcript_model.js`

**Files:**
- Create: `app/web/static/js/session_transcript_model.js`
- Create: `tests/_transcript_js.py`
- Create: `tests/test_session_transcript_model.py`
- Modify: `tests/test_session_transcript_grouping_behavior.py` (load from the model file)

**Interfaces:**
- Consumes: event shape from Tasks 1–2; `_is_turn_start_line`, `_turn_costs`, `_render_transcript`.
- Produces `window.AgnesTranscriptModel` (also `globalThis`) with:
  - `buildCards(events) -> Card[]`, unchanged semantics. Text cards are
    `{group:'text', ev, idx, callIdx:null, resultIdx:null}` and tool cards are
    `{group:'tool', call, callIdx, result, resultIdx, idx:null}`.
  - `cardKey(card) -> number`, the card's first event index.
  - `isTurnStart(card) -> bool`
  - `buildTurns(cards) -> Turn[]`, where `Turn = {key, index, cards, models[],
    usage|null, toolCount, errorCount, prompt|null, reply|null, startMs|null,
    endMs|null, wallMs}`.
  - `computeWaterfall(cards) -> {mode:'timed'|'sequence', totalMs,
    rows:[{key, kind:'user'|'assistant'|'tool', label, error, startMs, durMs}]}`.
    Times are relative to the turn start. In sequence mode `startMs = i`,
    `durMs = 1` and `totalMs = rows.length`.
  - `toolRuns(cards) -> Segment[]`, where each segment is `{type:'card', card}`
    or `{type:'run', cards, errors}` (consecutive tool cards).
  - `classifyContent(text) -> {type:'json', value} | {type:'csv', header,
    rows, total} | {type:'markdown'} | {type:'text', oversized?:true}`
  - `parseCsv(text, delim) -> string[][]`
  - `inputFields(input) -> [{key|null, kind:'code'|'json'|'value', value}]`
  - `fmtMs(ms)`, `fmtTokens(n)`, `fmtUsd(n)`, `axisTicks(totalMs) -> number[]`
    (five values from 0 to totalMs)
  - `MAX_CLASSIFY = 262144`, `MAX_TABLE_ROWS = 200`

- [ ] **Step 1: Create the node runner** `tests/_transcript_js.py`

```python
"""Run the shipped, DOM-free transcript model through node.

The model file is an IIFE that assigns ``AgnesTranscriptModel`` onto the
global object, so node can evaluate it as-is: no DOM, no copy of the source."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODEL_JS = Path("app/web/static/js/session_transcript_model.js")


def run_model(expr: str, **inputs) -> object:
    """Evaluate ``expr`` (JS, may reference ``M`` = the model and each
    keyword in ``inputs`` as a JSON-decoded variable) and return its
    JSON-decoded value."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    decls = "".join(f"const {k} = {json.dumps(v)};\n" for k, v in inputs.items())
    script = (
        MODEL_JS.read_text(encoding="utf-8")
        + "\nconst M = globalThis.AgnesTranscriptModel;\n"
        + decls
        + f"console.log(JSON.stringify({expr}));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)
```

- [ ] **Step 2: Write the failing tests** `tests/test_session_transcript_model.py`

```python
"""Behaviour of the transcript viewer's pure helpers, run as shipped via node."""

from __future__ import annotations

from app.api.admin_sessions import _render_transcript, _turn_costs
from tests._transcript_js import run_model


def ev_text(role, text, uuid, ts="2026-09-22T10:00:00.000Z", **kw):
    return {"kind": "text", "role": role, "text": text, "uuid": uuid, "ts": ts, **kw}


def ev_use(tuid, ts, name="Bash", **kw):
    return {"kind": "tool_use", "tool_use_id": tuid, "tool_name": name, "input": {}, "ts": ts, "uuid": "a-" + tuid, **kw}


def ev_res(tuid, ts, is_error=False, **kw):
    return {"kind": "tool_result", "tool_use_id": tuid, "text": "out", "is_error": is_error, "ts": ts, "uuid": "r-" + tuid, **kw}


T0 = "2026-09-22T10:00:00.000Z"
T1 = "2026-09-22T10:00:01.000Z"
T3 = "2026-09-22T10:00:03.000Z"
T4 = "2026-09-22T10:00:04.000Z"


class TestBuildTurns:
    def test_turns_start_at_user_text_and_count_tools_and_errors(self):
        events = [
            ev_text("user", "q1", "u1", T0),
            ev_use("t1", T1),
            ev_res("t1", T3, is_error=True),
            ev_text("assistant", "a1", "a1", T4, model="m", usage={"input": 3, "output": 2, "cache_read": 0, "cache_creation": 1}),
            ev_text("user", "q2", "u2", T4),
        ]
        turns = run_model("M.buildTurns(M.buildCards(events)).map(t => ({key:t.key, n:t.cards.length, tools:t.toolCount, errs:t.errorCount, prompt:t.prompt, reply:t.reply, wall:t.wallMs, usage:t.usage, models:t.models}))", events=events)
        assert turns[0] == {
            "key": "u1", "n": 3, "tools": 1, "errs": 1, "prompt": "q1", "reply": "a1", "wall": 4000,
            "usage": {"input": 3, "output": 2, "cache_read": 0, "cache_creation": 1}, "models": ["m"],
        }
        assert turns[1]["key"] == "u2" and turns[1]["usage"] is None and turns[1]["wall"] == 0

    def test_cards_before_first_user_form_start_turn(self):
        events = [ev_text("assistant", "hello", "a0"), ev_text("user", "q", "u1")]
        keys = run_model("M.buildTurns(M.buildCards(events)).map(t => [t.key, t.prompt])", events=events)
        assert keys == [["_start", None], ["u1", "q"]]

    def test_meta_user_text_does_not_start_a_turn(self):
        events = [ev_text("user", "q", "u1"), ev_text("user", "<command-name>", "m1", is_meta=True)]
        assert run_model("M.buildTurns(M.buildCards(events)).length", events=events) == 1

    def test_two_text_blocks_one_line_one_turn(self):
        events = [ev_text("user", "part 1", "u1"), ev_text("user", "part 2", "u1")]
        assert run_model("M.buildTurns(M.buildCards(events)).length", events=events) == 1

    def test_tool_results_never_start_turns(self):
        events = [ev_text("user", "q", "u1"), ev_res("orphan", T1)]
        assert run_model("M.buildTurns(M.buildCards(events)).length", events=events) == 1


class TestServerClientTurnAgreement:
    def test_same_turn_keys_on_a_mixed_fixture(self):
        def line(ltype, uuid, content, **extra):
            msg = {"role": "assistant" if ltype == "assistant" else "user", "content": content}
            msg.update(extra.pop("msg", {}))
            return {"type": ltype, "uuid": uuid, "timestamp": T0, "message": msg, **extra}

        usage = {"input_tokens": 1, "output_tokens": 1}
        turns = [
            line("assistant", "a0", [{"type": "text", "text": "pre"}], msg={"id": "m0", "model": "claude-opus-4-8", "usage": usage}),
            line("user", "u1", "first"),
            line("user", "meta", "<command-name>/x</command-name>", isMeta=True),
            line("assistant", "a1", [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}], msg={"id": "m1", "model": "claude-opus-4-8", "usage": usage}),
            line("user", "tr", [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]),
            line("user", "u2", [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]),
            line("assistant", "a2", [{"type": "text", "text": "done"}], msg={"id": "m2", "model": "claude-opus-4-8", "usage": usage}),
        ]
        server = [t["turn_key"] for t in _turn_costs(turns)]
        client = run_model("M.buildTurns(M.buildCards(events)).map(t => t.key)", events=_render_transcript(turns))
        assert server == client == ["_start", "u1", "u2"]


class TestWaterfall:
    def test_timed_mode_uses_duration_ms_then_ts_delta(self):
        events = [
            ev_text("user", "q", "u1", T0),
            ev_use("t1", T1), ev_res("t1", T4, duration_ms=500),
            ev_use("t2", T1), ev_res("t2", T3),
            ev_text("assistant", "a", "a1", T4),
        ]
        wf = run_model("M.computeWaterfall(M.buildCards(events))", events=events)
        assert wf["mode"] == "timed" and wf["totalMs"] == 4000
        rows = [(r["kind"], r["startMs"], r["durMs"], r["error"]) for r in wf["rows"]]
        assert rows == [
            ("user", 0, 0, False),
            ("tool", 1000, 500, False),
            ("tool", 1000, 2000, False),
            ("assistant", 3000, 1000, False),
        ]

    def test_sequence_mode_when_no_wall_time(self):
        events = [ev_text("user", "q", "u1", T0), ev_use("t1", T0), ev_res("t1", T0, is_error=True)]
        wf = run_model("M.computeWaterfall(M.buildCards(events))", events=events)
        assert wf["mode"] == "sequence" and wf["totalMs"] == 2
        assert [(r["startMs"], r["durMs"], r["error"]) for r in wf["rows"]] == [(0, 1, False), (1, 1, True)]

    def test_axis_ticks(self):
        assert run_model("M.axisTicks(4000)") == [0, 1000, 2000, 3000, 4000]


class TestToolRuns:
    def test_consecutive_tool_cards_group_and_count_errors(self):
        events = [
            ev_text("user", "q", "u1"),
            ev_use("a", T1), ev_res("a", T1, is_error=True),
            ev_use("b", T1), ev_res("b", T1),
            ev_text("assistant", "x", "a1"),
            ev_use("c", T1),
        ]
        segs = run_model("M.toolRuns(M.buildCards(events)).map(s => s.type === 'run' ? ['run', s.cards.length, s.errors] : ['card'])", events=events)
        assert segs == [["card"], ["run", 2, 1], ["card"], ["run", 1, 0]]


class TestClassifyContent:
    def test_json_object(self):
        assert run_model("M.classifyContent(t).type", t='{"a": 1}') == "json"

    def test_invalid_json_falls_through(self):
        assert run_model("M.classifyContent(t).type", t="{not json}") == "text"

    def test_csv_table_with_quotes(self):
        out = run_model("M.classifyContent(t)", t='name,amount\n"Acme, Inc",10\nBeta,20\n')
        assert out == {"type": "csv", "header": ["name", "amount"], "rows": [["Acme, Inc", "10"], ["Beta", "20"]], "total": 2}

    def test_tsv(self):
        assert run_model("M.classifyContent(t).type", t="a\tb\n1\t2") == "csv"

    def test_prose_with_commas_is_not_csv(self):
        t = "Well, I looked at it, and it works.\nThen, after that, I checked again."
        assert run_model("M.classifyContent(t).type", t=t) == "text"

    def test_markdown(self):
        assert run_model("M.classifyContent(t).type", t="## Done\n\n- one\n- two") == "markdown"

    def test_plain_text(self):
        assert run_model("M.classifyContent(t).type", t="0 rows affected") == "text"

    def test_oversized_is_text(self):
        out = run_model("M.classifyContent('#'.repeat(M.MAX_CLASSIFY + 1))")
        assert out == {"type": "text", "oversized": True}

    def test_non_string_is_text(self):
        assert run_model("M.classifyContent(null).type") == "text"

    def test_csv_capped_at_max_rows(self):
        t = "a,b\n" + "\n".join(f"{i},{i}" for i in range(250))
        out = run_model("(r => [r.rows.length, r.total])(M.classifyContent(t))", t=t)
        assert out == [200, 250]


class TestInputFields:
    def test_code_keys_long_strings_and_nested(self):
        fields = run_model(
            "M.inputFields(i)",
            i={"sql_query": "SELECT 1", "justification": "short", "note": "x" * 81, "opts": {"a": 1}, "n": 3},
        )
        assert [(f["key"], f["kind"]) for f in fields] == [
            ("sql_query", "code"), ("justification", "value"), ("note", "code"), ("opts", "json"), ("n", "value"),
        ]

    def test_non_object_input(self):
        assert run_model("M.inputFields(i)", i=[1, 2]) == [{"key": None, "kind": "json", "value": [1, 2]}]


class TestFormatters:
    def test_fmt(self):
        assert run_model("[M.fmtMs(450), M.fmtMs(12800), M.fmtMs(66000), M.fmtTokens(84621), M.fmtUsd(0.004), M.fmtUsd(3.456)]") == [
            "450ms", "12.8s", "1.1m", "84.6k", "<$0.01", "$3.46",
        ]
```

- [ ] **Step 3: Run to verify fail**

Run: `pytest tests/test_session_transcript_model.py -q`
Expected: FAIL. `node -e` errors on `AgnesTranscriptModel` of undefined, because the file doesn't exist yet.

- [ ] **Step 4: Implement** `app/web/static/js/session_transcript_model.js`

```js
/* session_transcript_model.js — the DOM-free half of the admin session
 * transcript viewer (/admin/sessions/{user}/{file}).
 *
 * Grouping, turns, waterfall maths and content classification live here so
 * tests/test_session_transcript_model.py can run the SHIPPED functions under
 * node. session_transcript.js is the DOM half and the only caller.
 *
 * isTurnStart MIRRORS app/api/admin_sessions.py::_is_turn_start_line — the
 * server prices turns by the same boundary, and a test asserts the two agree.
 */
(function (global) {
  'use strict';

  var MAX_CLASSIFY = 262144;
  var MAX_TABLE_ROWS = 200;
  var CODE_KEYS = ['sql', 'query', 'sql_query', 'command', 'code', 'content',
                   'new_string', 'old_string', 'prompt'];
  var MD_RE = /(^|\n) {0,3}(#{1,6}\s|[-*+]\s|\d+\.\s|```|>\s|\|.+\|)|\[[^\]\n]+\]\([^)\s]+\)|\*\*[^*\n]+\*\*/;
  var HEADER_CELL_RE = /^[\w .#()\/%-]{1,64}$/;

  function tsMs(iso) {
    if (!iso) return null;
    var t = Date.parse(iso);
    return isNaN(t) ? null : t;
  }

  // ---- Grouping (moved verbatim from the template) ------------------------
  // The payload is a FLAT chronological event list, and a call is never
  // adjacent to its answer: an assistant turn emits all of its tool_use
  // blocks before any tool_result arrives. So: one card per tool CALL,
  // carrying its own result. Three shapes must survive, because each is
  // evidence: a call with no result (interrupted), a result with no call
  // (truncated JSONL), a duplicate result echo (first merges, later stand
  // alone). Nothing is ever dropped for lack of a partner.
  function buildCards(events) {
    var firstResultIdx = Object.create(null);
    events.forEach(function (ev, i) {
      if (ev.kind === 'tool_result' && ev.tool_use_id && !(ev.tool_use_id in firstResultIdx)) {
        firstResultIdx[ev.tool_use_id] = i;
      }
    });
    var consumed = new Set();
    var cards = [];
    events.forEach(function (ev, i) {
      if (ev.kind === 'tool_use') {
        var ri = ev.tool_use_id ? firstResultIdx[ev.tool_use_id] : undefined;
        // Only a result that arrives AFTER the call can be this call's answer.
        var merged = ri !== undefined && ri > i;
        if (merged) consumed.add(ri);
        cards.push({
          group: 'tool', call: ev, callIdx: i,
          result: merged ? events[ri] : null, resultIdx: merged ? ri : null, idx: null
        });
      } else if (ev.kind === 'tool_result') {
        // Already merged into its call above; its index resolves there too.
        if (consumed.has(i)) return;
        cards.push({ group: 'tool', call: null, callIdx: null, result: ev, resultIdx: i, idx: null });
      } else {
        cards.push({ group: 'text', ev: ev, callIdx: null, resultIdx: null, idx: i });
      }
    });
    return cards;
  }

  function cardKey(card) {
    return card.group === 'text' ? card.idx : (card.callIdx != null ? card.callIdx : card.resultIdx);
  }

  function cardEvents(card) {
    return card.group === 'text' ? [card.ev] : [card.call, card.result].filter(Boolean);
  }

  function isTurnStart(card) {
    return card.group === 'text' && card.ev.role === 'user' && !card.ev.is_meta;
  }

  function isError(card) {
    return !!(card.result && card.result.is_error);
  }

  // ---- Turns --------------------------------------------------------------
  function buildTurns(cards) {
    var turns = [];
    var cur = null;
    cards.forEach(function (card) {
      // Two text blocks on ONE user line share its uuid and stay one turn.
      var startsNew = isTurnStart(card) && !(cur && card.ev.uuid && cur.key === card.ev.uuid);
      if (startsNew) {
        cur = { key: card.ev.uuid || ('_idx' + card.idx), cards: [] };
        turns.push(cur);
      } else if (!cur) {
        cur = { key: '_start', cards: [] };
        turns.push(cur);
      }
      cur.cards.push(card);
    });
    turns.forEach(function (t, i) { summarizeTurn(t, i, turns); });
    return turns;
  }

  function summarizeTurn(t, i, turns) {
    // "_start" is Turn 0; real turns count from 1 whether or not it exists.
    t.index = t.key === '_start' ? 0 : i + (turns[0].key === '_start' ? 0 : 1);
    t.models = [];
    t.usage = null;
    t.toolCount = 0;
    t.errorCount = 0;
    t.prompt = null;
    t.reply = null;
    var times = [];
    t.cards.forEach(function (card) {
      if (card.group === 'tool') {
        if (card.call) t.toolCount++;
        if (isError(card)) t.errorCount++;
      } else if (card.ev.role === 'user' && t.key !== '_start' && card.ev.uuid === t.key) {
        t.prompt = t.prompt == null ? card.ev.text : t.prompt + '\n' + card.ev.text;
      } else if (card.ev.role === 'assistant') {
        t.reply = card.ev.text;
      }
      cardEvents(card).forEach(function (ev) {
        var ms = tsMs(ev.ts);
        if (ms != null) times.push(ms);
        if (ev.model && t.models.indexOf(ev.model) < 0) t.models.push(ev.model);
        if (ev.usage) {
          if (!t.usage) t.usage = { input: 0, output: 0, cache_read: 0, cache_creation: 0 };
          ['input', 'output', 'cache_read', 'cache_creation'].forEach(function (k) {
            t.usage[k] += ev.usage[k] || 0;
          });
        }
      });
    });
    t.startMs = times.length ? Math.min.apply(null, times) : null;
    t.endMs = times.length ? Math.max.apply(null, times) : null;
    t.wallMs = times.length ? t.endMs - t.startMs : 0;
  }
  // ---- Waterfall ----------------------------------------------------------
  function rowFor(card) {
    if (card.group === 'text') {
      return { kind: card.ev.role === 'user' ? 'user' : 'assistant', label: card.ev.role || 'message' };
    }
    var name = (card.call && card.call.tool_name) || (card.result && card.result.tool_name) || 'tool';
    return { kind: 'tool', label: name };
  }

  function computeWaterfall(cards) {
    var times = [];
    cards.forEach(function (c) {
      cardEvents(c).forEach(function (ev) { var ms = tsMs(ev.ts); if (ms != null) times.push(ms); });
    });
    var t0 = times.length ? Math.min.apply(null, times) : null;
    var wall = times.length ? Math.max.apply(null, times) - t0 : 0;
    if (!(wall > 0)) {
      return {
        mode: 'sequence',
        totalMs: cards.length,
        rows: cards.map(function (c, i) {
          var r = rowFor(c);
          return { key: cardKey(c), kind: r.kind, label: r.label, error: isError(c), startMs: i, durMs: 1 };
        })
      };
    }
    var prevEnd = 0;
    var rows = cards.map(function (c) {
      var r = rowFor(c);
      var start, dur;
      if (c.group === 'tool') {
        var callMs = c.call ? tsMs(c.call.ts) : null;
        var resMs = c.result ? tsMs(c.result.ts) : null;
        start = (callMs != null ? callMs : (resMs != null ? resMs : t0)) - t0;
        if (c.result && typeof c.result.duration_ms === 'number') dur = c.result.duration_ms;
        else if (callMs != null && resMs != null) dur = Math.max(0, resMs - callMs);
        else dur = 0;
      } else {
        var ms = tsMs(c.ev.ts);
        var at = (ms != null ? ms : t0) - t0;
        if (r.kind === 'assistant') {
          start = Math.min(prevEnd, at);
          dur = Math.max(0, at - start);
        } else {
          start = at;
          dur = 0;
        }
      }
      prevEnd = Math.max(prevEnd, start + dur);
      return { key: cardKey(c), kind: r.kind, label: r.label, error: isError(c), startMs: start, durMs: dur };
    });
    return { mode: 'timed', totalMs: wall, rows: rows };
  }

  function axisTicks(totalMs) {
    return [0, 1, 2, 3, 4].map(function (i) { return Math.round((totalMs * i) / 4); });
  }

  // ---- Tool runs (for "Hide tool calls") ----------------------------------
  function toolRuns(cards) {
    var segs = [];
    var run = null;
    cards.forEach(function (c) {
      if (c.group === 'tool') {
        if (!run) { run = { type: 'run', cards: [], errors: 0 }; segs.push(run); }
        run.cards.push(c);
        if (isError(c)) run.errors++;
      } else {
        run = null;
        segs.push({ type: 'card', card: c });
      }
    });
    return segs;
  }

  // ---- Content classification ---------------------------------------------
  function parseCsv(text, delim) {
    var rows = [];
    var row = [];
    var field = '';
    var q = false;
    for (var i = 0; i < text.length; i++) {
      var ch = text[i];
      if (q) {
        if (ch === '"') {
          if (text[i + 1] === '"') { field += '"'; i++; } else { q = false; }
        } else {
          field += ch;
        }
      } else if (ch === '"' && field === '') {
        q = true;
      } else if (ch === delim) {
        row.push(field); field = '';
      } else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && text[i + 1] === '\n') i++;
        row.push(field); field = '';
        rows.push(row); row = [];
      } else {
        field += ch;
      }
    }
    if (field !== '' || row.length) { row.push(field); rows.push(row); }
    return rows.filter(function (r) { return !(r.length === 1 && r[0] === ''); });
  }

  function detectCsv(t) {
    var delims = ['\t', ','];
    for (var d = 0; d < delims.length; d++) {
      if (t.indexOf(delims[d]) < 0) continue;
      var rows = parseCsv(t, delims[d]);
      if (rows.length < 2) continue;
      var width = rows[0].length;
      if (width < 2) continue;
      if (!rows.every(function (r) { return r.length === width; })) continue;
      if (!rows[0].every(function (h) { return HEADER_CELL_RE.test(h.trim()); })) continue;
      var body = rows.slice(1);
      return { type: 'csv', header: rows[0], rows: body.slice(0, MAX_TABLE_ROWS), total: body.length };
    }
    return null;
  }

  function classifyContent(text) {
    if (typeof text !== 'string' || !text.trim()) return { type: 'text' };
    if (text.length > MAX_CLASSIFY) return { type: 'text', oversized: true };
    var t = text.trim();
    var first = t[0], last = t[t.length - 1];
    if ((first === '{' && last === '}') || (first === '[' && last === ']')) {
      try {
        var v = JSON.parse(t);
        if (v !== null && typeof v === 'object') return { type: 'json', value: v };
      } catch (e) { /* not JSON — fall through */ }
    }
    var csv = detectCsv(t);
    if (csv) return csv;
    if (MD_RE.test(t)) return { type: 'markdown' };
    return { type: 'text' };
  }

  function inputFields(input) {
    if (input === null || typeof input !== 'object' || Array.isArray(input)) {
      return [{ key: null, kind: 'json', value: input }];
    }
    return Object.keys(input).map(function (k) {
      var v = input[k];
      var kind;
      if (v !== null && typeof v === 'object') kind = 'json';
      else if (typeof v === 'string' && (v.length > 80 || v.indexOf('\n') >= 0 || CODE_KEYS.indexOf(k) >= 0)) kind = 'code';
      else kind = 'value';
      return { key: k, kind: kind, value: v };
    });
  }

  // ---- Formatters ---------------------------------------------------------
  function fmtMs(ms) {
    if (ms == null || isNaN(ms)) return '';
    if (ms < 1000) return Math.round(ms) + 'ms';
    if (ms < 60000) return (ms / 1000).toFixed(1) + 's';
    return (ms / 60000).toFixed(1) + 'm';
  }
  function fmtTokens(n) {
    if (n == null) return '—';
    if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
    return String(n);
  }
  function fmtUsd(n) {
    if (n == null) return '';
    if (n < 0.01) return '<$0.01';
    return '$' + n.toFixed(2);
  }

  global.AgnesTranscriptModel = {
    MAX_CLASSIFY: MAX_CLASSIFY, MAX_TABLE_ROWS: MAX_TABLE_ROWS,
    buildCards: buildCards, cardKey: cardKey, isTurnStart: isTurnStart, isError: isError,
    buildTurns: buildTurns, computeWaterfall: computeWaterfall, axisTicks: axisTicks,
    toolRuns: toolRuns, classifyContent: classifyContent, parseCsv: parseCsv,
    inputFields: inputFields, fmtMs: fmtMs, fmtTokens: fmtTokens, fmtUsd: fmtUsd
  };
})(typeof window !== 'undefined' ? window : globalThis);
```

- [ ] **Step 5: Repoint the grouping test.** In `tests/test_session_transcript_grouping_behavior.py`, replace `TEMPLATE`, `_build_cards_source` and `_group` with:

```python
from tests._transcript_js import run_model


def _group(events: list[dict]) -> list[dict]:
    """Run the real ``buildCards`` (static/js/session_transcript_model.js)."""
    return run_model(
        "M.buildCards(events).map(c => ({group: c.group, callIdx: c.callIdx, resultIdx: c.resultIdx, idx: c.idx}))",
        events=events,
    )
```

Update the module docstring's "run the SHIPPED function" paragraph so it names
`static/js/session_transcript_model.js` instead of the template, and remove the
now-unused `shutil` / `subprocess` / `Path` imports.

- [ ] **Step 6: Run to verify pass**

Run: `pytest tests/test_session_transcript_model.py tests/test_session_transcript_grouping_behavior.py -q`
Expected: PASS (all).

- [ ] **Step 7: Commit**

```bash
git add app/web/static/js/session_transcript_model.js tests/_transcript_js.py tests/test_session_transcript_model.py tests/test_session_transcript_grouping_behavior.py
git commit -m "Session transcript: DOM-free model for turns, waterfall and content

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Client view — `session_transcript.js` + template shell

This task replaces the inline IIFE. Everything the old page did must still
work (meta header, pairing, permalinks, Next error, freshness warning, empty
state). On top of that it adds turns, waterfall, mini timeline, readable
content, attributes, error styling and "Hide tool calls".

**Files:**
- Create: `app/web/static/js/session_transcript.js`
- Modify: `app/web/templates/admin_session_detail.html`
- Modify: `tests/test_session_transcript_tool_pairing.py` (`TestDetailPagePairsCallsWithResults`)
- Modify: `tests/test_session_detail_tokens.py` (`TestDetailPageRendersTokens`)
- Modify: `tests/test_session_tool_call_totals.py` (`test_detail_header_totals_and_breaks_down_calls`)

**Interfaces:**
- Consumes: `window.AgnesTranscriptModel` (Task 3), `window.AgnesIssueMarkdown.render(text) -> DocumentFragment`, and the response keys `summary`, `tokens`, `counts`, `events`, `freshness`, `session_meta`, `turn_costs`.
- Produces: DOM hooks `#td-root[data-username][data-session-file]`, `#td-events[data-tools="shown|hidden"]`, `.td-turn[data-turn-key]`, `.td-run`, `.td-event[data-idx][data-group]`, and `#td-hide-tools` (checkbox).

- [ ] **Step 1: Update the source-assertion tests first** (they fail until the view exists)

In `tests/test_session_transcript_tool_pairing.py`, change `_template()` to
read the page and both JS files. Replace the two filter tests with the
hide-tools contract:

```python
    @staticmethod
    def _template() -> str:
        root = Path("app/web")
        return "\n".join(
            p.read_text(encoding="utf-8")
            for p in (
                root / "templates/admin_session_detail.html",
                root / "static/js/session_transcript.js",
                root / "static/js/session_transcript_model.js",
            )
        )

    def test_hide_tool_calls_toggle_lives_in_the_url(self):
        t = self._template()
        assert 'id="td-hide-tools"' in t, "the page must offer a single Hide tool calls toggle"
        assert "tools=hidden" in t or "'tools', 'hidden'" in t, "the toggle must persist as ?tools=hidden"
        assert "replaceState" in t, "flipping the toggle must not stack history entries"
        assert "fbar-seg__btn" not in t, "the All/Conversation/Tools segmented control is retired"

    def test_legacy_view_links_still_resolve(self):
        t = self._template()
        assert "'conversation'" in t and "get('view')" in t, "old ?view=conversation links must map to hidden tool calls"

    def test_hidden_tool_calls_leave_a_pill_that_admits_failures(self):
        t = self._template()
        assert "td-run-pill" in t, "hidden tool calls must collapse to a pill, not vanish"
        assert "failed" in t, "the pill must say how many of the hidden calls failed"
```

Delete `test_filter_has_three_states_and_lives_in_the_url` and
`test_a_filtered_view_admits_what_it_hides`. Keep
`test_a_filter_never_strands_the_reader` as it is (`isHidden`, `revealCard`
remain). Keep all the other tests in that class unchanged. Their strings
(`buildCards`, `consumed`, `dataset.tuid`, `No result`,
`Call not in this transcript`, `td-duration`, `delta > 0`, `cardByIdx`, `#ev-`,
`hashchange`, `renderMeta(d.summary, d.tokens, d.counts)`, `MCP)`,
`/admin/activity?user_id=`) must appear in the new view or model file.

Add error and readability contracts to the same class:

```python
    def test_failed_calls_are_marked_everywhere(self):
        t = self._template()
        assert "td-out-error" in t, "a failed call's output block must be styled as an error"
        assert "td-wf-bar is-error" in t or "is-error" in t, "the waterfall bar of a failed call must be red"
        assert "td-turn-errors" in t, "a turn header must badge its failures"

    def test_markdown_goes_through_the_node_building_renderer(self):
        t = self._template()
        assert "AgnesIssueMarkdown.render" in t
        assert "issue_markdown.js" in t
        assert "marked.parse" not in t, "transcript text must never go through marked -> innerHTML"
```

In `tests/test_session_detail_tokens.py::test_detail_template_renders_the_token_line`
and `tests/test_session_tool_call_totals.py::test_detail_header_totals_and_breaks_down_calls`,
read the template plus `app/web/static/js/session_transcript.js`, joined with a
newline, instead of the template alone. `fmtTokens` may come from the model
file, so read that too in the tokens test.

- [ ] **Step 2: Run to verify they fail**

Run: `pytest tests/test_session_transcript_tool_pairing.py tests/test_session_detail_tokens.py tests/test_session_tool_call_totals.py -q`
Expected: FAIL (FileNotFoundError for `session_transcript.js`).

- [ ] **Step 3: Rewrite the template** `app/web/templates/admin_session_detail.html`. Keep lines 1–6 and the existing CSS rules at lines 13–65 and 87–97, which are still used. Delete the `filter_toolbar.css` link, the `.td-events[data-view=…]` rules (84–85), `.td-filter-note` / `.td-show-all` (71–73, 81–83) and the `.fbar-seg` markup. Append this CSS inside the `<style>`:

```css
/* ---- Turns ---- */
.td-turn { border: 1px solid var(--ds-border); border-radius: 10px; background: var(--ds-surface);
  margin-bottom: 12px; overflow: hidden; }
.td-turn.has-errors { border-color: var(--ds-accent-danger-line); }
.td-turn-head { display: grid; grid-template-columns: auto 1fr auto; gap: 4px 12px; align-items: start;
  padding: 10px 14px; background: var(--ds-surface-sunken); cursor: pointer; border: 0; width: 100%;
  text-align: left; font: inherit; color: inherit; }
.td-turn-title { font-weight: 600; color: var(--ds-primary); white-space: nowrap; }
.td-turn-prompt, .td-turn-reply { margin: 0; font-size: 13px; overflow: hidden; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical; word-break: break-word; }
.td-turn-reply { grid-column: 2; color: var(--ds-text-secondary); }
.td-turn-chips { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; font-size: 11px; }
.td-chip { padding: 1px 8px; border-radius: var(--ds-radius-pill); background: var(--ds-surface);
  border: 1px solid var(--ds-border); color: var(--ds-text-secondary); white-space: nowrap;
  font-variant-numeric: tabular-nums; }
.td-chip.cost { color: var(--ds-accent-success-ink); border-color: var(--ds-accent-success-line); }
.td-turn-errors { background: var(--ds-accent-danger-bg); color: var(--ds-accent-danger-ink);
  border-color: var(--ds-accent-danger-line); }
.td-turn-body { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.td-turn.is-collapsed .td-turn-body { display: none; }

/* ---- Waterfall ---- */
.td-wf { border: 1px solid var(--ds-border-light); border-radius: 8px; padding: 8px 10px; font-size: 11px; }
.td-wf-axis, .td-wf-row { display: grid; grid-template-columns: 180px 1fr; gap: 8px; align-items: center; }
.td-wf-axis .td-wf-ticks { display: flex; justify-content: space-between; color: var(--ds-text-muted);
  font-variant-numeric: tabular-nums; }
.td-wf-row { cursor: pointer; padding: 2px 0; border: 0; background: none; font: inherit; color: inherit;
  text-align: left; width: 100%; }
.td-wf-row:hover { background: var(--ds-surface-sunken); }
.td-wf-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-family: var(--ds-font-mono); }
.td-wf-track { position: relative; height: 12px; background: var(--ds-surface-sunken); border-radius: 3px; }
.td-wf-bar { position: absolute; top: 0; bottom: 0; min-width: 2px; border-radius: 3px; }
.td-wf-bar.user { background: var(--ds-kind-agent); }
.td-wf-bar.assistant { background: var(--ds-primary); }
.td-wf-bar.tool { background: var(--ds-accent-warn-line); }
.td-wf-bar.is-error { background: var(--ds-accent-danger-line); }
.td-wf-note { color: var(--ds-text-muted); font-style: italic; }

/* ---- Session mini timeline ---- */
.td-timeline { display: flex; gap: 2px; height: 10px; margin: 10px 0 0; }
.td-timeline-seg { flex-basis: 0; min-width: 6px; border: 0; padding: 0; border-radius: 2px;
  background: var(--ds-primary-light); cursor: pointer; }
.td-timeline-seg.is-error { background: var(--ds-accent-danger-line); }
.td-session-chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; font-size: 11px; }
.td-session-chips .td-chip { font-family: var(--ds-font-mono); }

/* ---- Readable content ---- */
.td-block { position: relative; }
.td-block-tools { display: flex; gap: 10px; justify-content: flex-end; margin: 0 0 4px; }
.td-block-tools button { background: none; border: 0; padding: 0; font-size: 11px;
  color: var(--ds-primary); cursor: pointer; }
.td-md { font-size: 13px; line-height: 1.55; max-height: 320px; overflow: auto; }
.td-event.expanded .td-md, .td-event.expanded .td-table-wrap, .td-event.expanded .td-json { max-height: none; }
.td-table-wrap { max-height: 320px; overflow: auto; border: 1px solid var(--ds-border-light); border-radius: 6px; }
.td-table { border-collapse: collapse; font-size: 12px; width: 100%; }
.td-table th, .td-table td { border-bottom: 1px solid var(--ds-border-light); padding: 4px 8px;
  text-align: left; vertical-align: top; white-space: nowrap; }
.td-table th { background: var(--ds-surface-sunken); position: sticky; top: 0; }
.td-table-note { font-size: 11px; color: var(--ds-text-muted); margin: 4px 0 0; }
.td-json { font: 12px/1.5 var(--ds-font-mono); max-height: 320px; overflow: auto;
  background: var(--ds-code-bg); color: var(--ds-code-ink); border-radius: 6px; padding: 8px 10px; }
.td-json details { margin-left: 14px; }
.td-json summary { cursor: pointer; margin-left: -14px; }
.td-json .k { color: var(--ds-code-keyword); }
.td-json .s { color: var(--ds-code-string); white-space: pre-wrap; word-break: break-word; }
.td-json .n { color: var(--ds-code-literal); }
.td-fields { display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; font-size: 12px; }
.td-fields dt { color: var(--ds-text-secondary); font-family: var(--ds-font-mono); }
.td-fields dd { margin: 0; min-width: 0; word-break: break-word; }
.td-out-error { background: var(--ds-accent-danger-bg); color: var(--ds-accent-danger-ink);
  border: 1px solid var(--ds-accent-danger-line); }
.td-event.is-error { border-left: 4px solid var(--ds-accent-danger-line); }

/* ---- Attributes drawer ---- */
.td-attrs { margin-top: 10px; font-size: 12px; }
.td-attrs summary { cursor: pointer; color: var(--ds-text-secondary); }
.td-attrs h4 { margin: 8px 0 2px; font-size: 10px; letter-spacing: 0.4px; text-transform: uppercase; }
.td-attrs h4.meta { color: var(--ds-kind-agent); }
.td-attrs h4.tokens { color: var(--ds-primary); }
.td-attrs h4.model { color: var(--ds-accent-info-ink); }

/* ---- Hide tool calls ---- */
.td-run-pill { display: none; align-self: flex-start; border: 1px solid var(--ds-border);
  background: var(--ds-surface-sunken); border-radius: var(--ds-radius-pill); padding: 2px 10px;
  font-size: 12px; color: var(--ds-text-secondary); cursor: pointer; }
.td-run-pill.has-errors { border-color: var(--ds-accent-danger-line); color: var(--ds-accent-danger-ink);
  background: var(--ds-accent-danger-bg); }
.td-run { display: flex; flex-direction: column; gap: 8px; }
.td-events[data-tools="hidden"] .td-run:not(.is-open) > .td-event { display: none; }
.td-events[data-tools="hidden"] .td-run:not(.is-open) > .td-run-pill { display: inline-block; }
.td-hide-tools { display: inline-flex; gap: 6px; align-items: center; font-size: 13px; cursor: pointer; }
```

Replace the `td-controls` section and the whole `<script>…</script>` with:

```html
  <section class="td-controls" id="td-controls" hidden>
    <label class="td-hide-tools"><input type="checkbox" id="td-hide-tools"> Hide tool calls</label>
    {{ ds.button('Collapse all', variant='secondary', size='sm', type='button', id='td-collapse-all') }}
    {{ ds.button('Expand all', variant='secondary', size='sm', type='button', id='td-expand-all') }}
  </section>

  <section class="td-events" id="td-events" data-tools="shown">
    <div class="obs-empty" id="td-loading">Loading transcript…</div>
  </section>
</div>

<script src="{{ static_url('js/issue_markdown.js') }}"></script>
<script src="{{ static_url('js/session_transcript_model.js') }}"></script>
<script src="{{ static_url('js/session_transcript.js') }}"></script>
```

Change the opening `<div class="obs-page">` to
`<div class="obs-page" id="td-root" data-username="{{ username }}" data-session-file="{{ session_file }}">`.
Jinja autoescape covers the attribute values. After `<div class="td-meta" id="td-meta"></div>`
add `<div id="td-session-chips" class="td-session-chips"></div><div id="td-timeline" class="td-timeline" hidden></div>`.
Update the header comment (lines 9–10) so it describes the new toggle instead of
`.fbar-seg`.

- [ ] **Step 4: Create** `app/web/static/js/session_transcript.js`

Port these pieces verbatim from the old inline IIFE (template lines 158–255 and
423–439, plus the fetch/error/freshness/empty-state handling at 520–622), with
the changes listed below:
`escapeHtml`, `fmtTime`, `fmtDuration`, `renderMeta`, `activityLinkHtml`,
`note`, `section`, `flashCard`, `fmtCallDuration`, and the fetch handler's
non-2xx / freshness / empty-state branches with their comments. `fmtTokens` now
comes from the model (`var M = window.AgnesTranscriptModel; var fmtTokens = M.fmtTokens;`).
Config comes from `document.getElementById('td-root').dataset` (`username`,
`sessionFile`) instead of Jinja `tojson`. New and changed code:

```js
/* session_transcript.js — DOM half of the admin session transcript viewer.
 * Pure logic lives in session_transcript_model.js (AgnesTranscriptModel);
 * markdown renders through AgnesIssueMarkdown.render(), which builds nodes
 * and never produces an HTML string. Transcript content is untrusted: every
 * file-derived string reaches the DOM via textContent / createElement. */
(function () {
  'use strict';
  var M = window.AgnesTranscriptModel;
  var MD = window.AgnesIssueMarkdown;
  var root = document.getElementById('td-root');
  var username = root.dataset.username;
  var sessionFile = root.dataset.sessionFile;
  var eventsRoot = document.getElementById('td-events');
  var loading = document.getElementById('td-loading');
  var metaRoot = document.getElementById('td-meta');
  var chipsRoot = document.getElementById('td-session-chips');
  var timelineRoot = document.getElementById('td-timeline');
  var nextErrBtn = document.getElementById('td-prev-err');
  var controls = document.getElementById('td-controls');
  var hideTools = document.getElementById('td-hide-tools');
  // Every ORIGINAL event index -> the card that now renders it. A merged
  // result shares its call's card, which is what keeps #ev-N permalinks
  // shared before the merge resolving onto something.
  var cardByIdx = new Map();
  var fmtTokens = M.fmtTokens;

  /* … ported helpers: escapeHtml, fmtTime, fmtDuration, renderMeta,
     activityLinkHtml, note, section, flashCard, fmtCallDuration … */

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // ---- Readable content ---------------------------------------------------
  function renderJsonTree(value, depth, key) {
    var wrap = document.createDocumentFragment();
    if (key != null) { wrap.appendChild(el('span', 'k', JSON.stringify(String(key)))); wrap.appendChild(document.createTextNode(': ')); }
    if (value === null || typeof value !== 'object') {
      if (typeof value === 'string' && key != null && /csv/i.test(String(key))) {
        var c = M.classifyContent(value);
        if (c.type === 'csv') { wrap.appendChild(renderTable(c)); return wrap; }
      }
      wrap.appendChild(el('span', typeof value === 'string' ? 's' : 'n', JSON.stringify(value)));
      return wrap;
    }
    var isArr = Array.isArray(value);
    var keys = Object.keys(value);
    var det = document.createElement('details');
    if (depth < 2) det.open = true;
    det.appendChild(el('summary', null, (isArr ? '[' : '{') + ' ' + keys.length + (isArr ? ' items ]' : ' keys }')));
    keys.forEach(function (k) {
      var line = el('div');
      line.appendChild(renderJsonTree(value[k], depth + 1, isArr ? null : k));
      det.appendChild(line);
    });
    wrap.appendChild(det);
    return wrap;
  }

  function renderTable(c) {
    var wrap = el('div', 'td-table-wrap');
    var table = el('table', 'td-table');
    var thead = el('thead'); var tr = el('tr');
    c.header.forEach(function (h) { tr.appendChild(el('th', null, h)); });
    thead.appendChild(tr); table.appendChild(thead);
    var tbody = el('tbody');
    c.rows.forEach(function (r) {
      var row = el('tr');
      r.forEach(function (v) { row.appendChild(el('td', null, v)); });
      tbody.appendChild(row);
    });
    table.appendChild(tbody); wrap.appendChild(table);
    if (c.total > c.rows.length) {
      var frag = document.createDocumentFragment();
      frag.appendChild(wrap);
      frag.appendChild(el('p', 'td-table-note', 'showing ' + c.rows.length + ' of ' + c.total + ' rows'));
      return frag;
    }
    return wrap;
  }

  function renderPretty(text) {
    var c = M.classifyContent(text);
    if (c.type === 'json') { var j = el('div', 'td-json'); j.appendChild(renderJsonTree(c.value, 0, null)); return j; }
    if (c.type === 'csv') return renderTable(c);
    if (c.type === 'markdown' && MD) { var md = el('div', 'td-md'); md.appendChild(MD.render(text)); return md; }
    return el('pre', 'td-pre', text);
  }

  function renderInput(input) {
    var dl = el('dl', 'td-fields');
    M.inputFields(input).forEach(function (f) {
      dl.appendChild(el('dt', null, f.key == null ? 'input' : f.key));
      var dd = el('dd');
      if (f.kind === 'code') dd.appendChild(el('pre', 'td-pre', f.value));
      else if (f.kind === 'json') { var j = el('div', 'td-json'); j.appendChild(renderJsonTree(f.value, 1, null)); dd.appendChild(j); }
      else dd.textContent = String(f.value);
      dl.appendChild(dd);
    });
    return dl;
  }

  // A block with Pretty/Raw + Copy. `raw` is the exact source text.
  function block(pretty, raw, extraCls) {
    var wrap = el('div', 'td-block');
    var tools = el('div', 'td-block-tools');
    var toggle = el('button', null, 'Raw'); toggle.type = 'button';
    var copy = el('button', null, 'Copy'); copy.type = 'button';
    tools.appendChild(toggle); tools.appendChild(copy);
    var rawPre = el('pre', 'td-pre' + (extraCls ? ' ' + extraCls : ''), raw);
    rawPre.hidden = true;
    if (extraCls) pretty.classList.add(extraCls);
    toggle.addEventListener('click', function () {
      var showRaw = rawPre.hidden;
      rawPre.hidden = !showRaw; pretty.hidden = showRaw;
      toggle.textContent = showRaw ? 'Pretty' : 'Raw';
    });
    copy.addEventListener('click', function () {
      if (navigator.clipboard) navigator.clipboard.writeText(raw).then(function () {
        copy.textContent = 'Copied'; setTimeout(function () { copy.textContent = 'Copy'; }, 1200);
      });
    });
    wrap.appendChild(tools); wrap.appendChild(pretty); wrap.appendChild(rawPre);
    return wrap;
  }

  // ---- Attributes drawer --------------------------------------------------
  function attrsDrawer(card) {
    var src = card.group === 'text' ? card.ev : card.call || card.result;
    var res = card.result;
    var sections = [
      ['meta', 'Metadata', [
        ['uuid', src.uuid], ['parent_uuid', src.parent_uuid],
        ['sidechain', src.is_sidechain == null ? null : String(src.is_sidechain)],
        ['message_id', src.message_id],
        ['tool_use_id', card.call ? card.call.tool_use_id : (res && res.tool_use_id)],
        ['duration', res && typeof res.duration_ms === 'number' ? M.fmtMs(res.duration_ms) : null]
      ]],
      ['tokens', 'Tokens', src.usage ? [
        ['input', src.usage.input], ['output', src.usage.output],
        ['cache_read', src.usage.cache_read], ['cache_creation', src.usage.cache_creation]
      ] : []],
      ['model', 'Model', [['model', src.model], ['stop_reason', src.stop_reason]]]
    ];
    var det = document.createElement('details');
    det.className = 'td-attrs';
    det.appendChild(el('summary', null, 'Attributes'));
    var any = false;
    sections.forEach(function (s) {
      var rows = s[2].filter(function (r) { return r[1] != null && r[1] !== ''; });
      if (!rows.length) return;
      any = true;
      det.appendChild(el('h4', s[0], s[1]));
      var dl = el('dl', 'td-fields');
      rows.forEach(function (r) { dl.appendChild(el('dt', null, r[0])); dl.appendChild(el('dd', null, String(r[1]))); });
      det.appendChild(dl);
    });
    return any ? det : null;
  }

  // ---- Card -----------------------------------------------------------------
  function renderCard(card) {
    // (Port renderCard from the old template lines 314–421 with three changes:)
    //  1. Text body: `body.appendChild(block(renderPretty(head.text || ''), head.text || ''))`
    //     instead of the <pre class="td-text">.
    //  2. Tool input: `section(body, 'Input'); body.appendChild(block(renderInput(card.call.input),
    //     card.call.input == null ? '—' : JSON.stringify(card.call.input, null, 2)));`
    //  3. Tool output: `section(body, card.result.is_error ? 'Tool output (error)' : 'Tool output');
    //     body.appendChild(block(renderPretty(card.result.text || '—'), card.result.text || '—',
    //     card.result.is_error ? 'td-out-error' : null));`
    //  Then, before the Expand toggle: `var a = attrsDrawer(card); if (a) body.appendChild(a);`
    //  Keep: dataset.group / dataset.idx / id 'ev-' + idx / is-error class / dataset.tuid,
    //  the error / 'no result' / 'orphan result' chips, the td-duration
    //  (`delta > 0`) logic, the #ev-N timestamp permalink, the 'Call not in this
    //  transcript' and 'No result' notes, and the Expand/Collapse toggle.
  }

  // ---- Waterfall ------------------------------------------------------------
  function renderWaterfall(turn) {
    var wf = M.computeWaterfall(turn.cards);
    var box = el('div', 'td-wf');
    var axis = el('div', 'td-wf-axis');
    axis.appendChild(el('span', null, 'Span'));
    var ticks = el('div', 'td-wf-ticks');
    if (wf.mode === 'timed') M.axisTicks(wf.totalMs).forEach(function (t) { ticks.appendChild(el('span', null, M.fmtMs(t))); });
    else ticks.appendChild(el('span', 'td-wf-note', 'timing not recorded'));
    axis.appendChild(ticks); box.appendChild(axis);
    var total = wf.totalMs || 1;
    wf.rows.forEach(function (r) {
      var row = el('button', 'td-wf-row'); row.type = 'button';
      row.appendChild(el('span', 'td-wf-label', r.label));
      var track = el('span', 'td-wf-track');
      var bar = el('span', 'td-wf-bar ' + r.kind + (r.error ? ' is-error' : ''));
      bar.style.left = (100 * r.startMs / total) + '%';
      bar.style.width = (100 * r.durMs / total) + '%';
      if (wf.mode === 'timed') bar.title = M.fmtMs(r.durMs);
      track.appendChild(bar); row.appendChild(track);
      row.addEventListener('click', function () {
        var target = cardByIdx.get(r.key);
        if (target) revealCard(target);
      });
      box.appendChild(row);
    });
    return box;
  }

  // ---- Turn -----------------------------------------------------------------
  function renderTurn(turn, costByKey) {
    var sec = el('section', 'td-turn' + (turn.errorCount ? ' has-errors' : ''));
    sec.dataset.turnKey = turn.key;
    sec.id = 'turn-' + turn.index;
    var head = el('button', 'td-turn-head'); head.type = 'button';
    head.setAttribute('aria-expanded', 'true');
    head.appendChild(el('span', 'td-turn-title', turn.key === '_start' ? 'Session start' : 'Turn ' + turn.index));
    head.appendChild(el('p', 'td-turn-prompt', turn.prompt || ''));
    var chips = el('span', 'td-turn-chips');
    function chip(text, cls, title) { var c = el('span', 'td-chip' + (cls ? ' ' + cls : ''), text); if (title) c.title = title; chips.appendChild(c); }
    turn.models.forEach(function (m) { chip(m); });
    if (turn.usage) chip(fmtTokens(turn.usage.input) + ' / ' + fmtTokens(turn.usage.output) + ' tok', null,
      'cache read ' + fmtTokens(turn.usage.cache_read) + ' · cache write ' + fmtTokens(turn.usage.cache_creation));
    var cost = costByKey[turn.key];
    if (cost != null) chip(M.fmtUsd(cost), 'cost');
    if (turn.wallMs > 0) chip(M.fmtMs(turn.wallMs));
    if (turn.toolCount) chip(turn.toolCount + (turn.toolCount === 1 ? ' tool' : ' tools'));
    if (turn.errorCount) chip(turn.errorCount + (turn.errorCount === 1 ? ' error' : ' errors'), 'td-turn-errors');
    head.appendChild(chips);
    if (turn.reply) head.appendChild(el('p', 'td-turn-reply', turn.reply));
    head.addEventListener('click', function () { setTurnCollapsed(sec, !sec.classList.contains('is-collapsed')); });
    sec.appendChild(head);

    var body = el('div', 'td-turn-body');
    body.appendChild(renderWaterfall(turn));
    M.toolRuns(turn.cards).forEach(function (seg) {
      if (seg.type === 'card') { body.appendChild(registerCard(seg.card)); return; }
      var run = el('div', 'td-run');
      var pill = el('button', 'td-run-pill' + (seg.errors ? ' has-errors' : ''),
        seg.cards.length + (seg.cards.length === 1 ? ' tool call' : ' tool calls') +
        (seg.errors ? ' · ' + seg.errors + ' failed' : ''));
      pill.type = 'button';
      pill.addEventListener('click', function () { run.classList.add('is-open'); });
      run.appendChild(pill);
      seg.cards.forEach(function (c) { run.appendChild(registerCard(c)); });
      body.appendChild(run);
    });
    sec.appendChild(body);
    return sec;
  }

  function registerCard(card) {
    var node = renderCard(card);
    // Register EVERY original event index this card now speaks for,
    // including that of a result merged into its call.
    [card.idx, card.callIdx, card.resultIdx].forEach(function (i) { if (i != null) cardByIdx.set(i, node); });
    return node;
  }

  function setTurnCollapsed(sec, collapsed) {
    sec.classList.toggle('is-collapsed', collapsed);
    sec.querySelector('.td-turn-head').setAttribute('aria-expanded', collapsed ? 'false' : 'true');
  }

  // ---- Hide tool calls ------------------------------------------------------
  // `?tools=hidden` carries the toggle; `#ev-N` still owns the hash. Legacy
  // `?view=conversation` links (the retired three-state filter) map to hidden.
  function toolsHiddenFromUrl() {
    var p = new URLSearchParams(location.search);
    if (p.get('tools') === 'hidden') return true;
    return p.get('view') === 'conversation';
  }

  function setToolsHidden(hidden, opts) {
    eventsRoot.dataset.tools = hidden ? 'hidden' : 'shown';
    hideTools.checked = hidden;
    if (!hidden) eventsRoot.querySelectorAll('.td-run.is-open').forEach(function (r) { r.classList.remove('is-open'); });
    if (opts && opts.silent) return;
    // replaceState, not pushState: flipping a toggle is not a navigation.
    var url = new URL(location.href);
    url.searchParams.delete('view');
    if (hidden) url.searchParams.set('tools', 'hidden'); else url.searchParams.delete('tools');
    history.replaceState(null, '', url.toString());
  }

  // Does the current state hide this card? A hidden tool run, or a collapsed turn.
  function isHidden(node) {
    var run = node.closest('.td-run');
    var turn = node.closest('.td-turn');
    return !!((run && eventsRoot.dataset.tools === 'hidden' && !run.classList.contains('is-open')) ||
              (turn && turn.classList.contains('is-collapsed')));
  }

  // Navigating to a card that is hidden must never scroll to nothing: open
  // its turn and its run first, then flash.
  function revealCard(node, tokenName) {
    if (isHidden(node)) {
      var turn = node.closest('.td-turn');
      if (turn) setTurnCollapsed(turn, false);
      var run = node.closest('.td-run');
      if (run) run.classList.add('is-open');
    }
    flashCard(node, tokenName);
  }

  hideTools.addEventListener('change', function () { setToolsHidden(hideTools.checked); });
  document.getElementById('td-collapse-all').addEventListener('click', function () {
    eventsRoot.querySelectorAll('.td-turn').forEach(function (s) { setTurnCollapsed(s, true); });
  });
  document.getElementById('td-expand-all').addEventListener('click', function () {
    eventsRoot.querySelectorAll('.td-turn').forEach(function (s) { setTurnCollapsed(s, false); });
  });

  // ---- Session header extras ------------------------------------------------
  function renderSessionChips(meta) {
    if (!meta) return;
    [['session', meta.session_id], ['cwd', meta.cwd], ['branch', meta.git_branch],
     ['cli', meta.cli_version]].forEach(function (p) {
      if (p[1]) chipsRoot.appendChild(el('span', 'td-chip', p[0] + ': ' + p[1]));
    });
    (meta.models || []).forEach(function (m) { chipsRoot.appendChild(el('span', 'td-chip', m)); });
  }

  function renderTimeline(turns) {
    if (turns.length < 2) return;
    var timed = turns.some(function (t) { return t.wallMs > 0; });
    turns.forEach(function (t) {
      var seg = el('button', 'td-timeline-seg' + (t.errorCount ? ' is-error' : ''));
      seg.type = 'button';
      seg.style.flexGrow = String(timed ? Math.max(t.wallMs, 1) : 1);
      seg.title = (t.key === '_start' ? 'Session start' : 'Turn ' + t.index) + (t.wallMs > 0 ? ' · ' + M.fmtMs(t.wallMs) : '');
      seg.addEventListener('click', function () {
        var sec = document.getElementById('turn-' + t.index);
        if (sec) { setTurnCollapsed(sec, false); sec.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
      });
      timelineRoot.appendChild(seg);
    });
    timelineRoot.hidden = false;
  }

  // ---- Load -----------------------------------------------------------------
  // (Port the fetch(...) chain from old lines 520–622. Replace the
  //  `buildCards` / `renderCard` loop and the seg-count block with:)
  //
  //   renderMeta(d.summary, d.tokens, d.counts);
  //   renderSessionChips(d.session_meta);
  //   … freshness warning, unchanged …
  //   var events = d.events || [];
  //   var turns = M.buildTurns(M.buildCards(events));
  //   var costByKey = {};
  //   (d.turn_costs || []).forEach(function (c) { costByKey[c.turn_key] = c.cost_usd; });
  //   turns.forEach(function (t) { eventsRoot.appendChild(renderTurn(t, costByKey)); });
  //   renderTimeline(turns);
  //   if (turns.length) controls.hidden = false;
  //   setToolsHidden(toolsHiddenFromUrl(), { silent: true });
  //   … followHash (cardByIdx + revealCard) and hashchange, unchanged …
  //   … Next error: errorCount = number of `.td-event.is-error` cards;
  //     the click handler cycles them with revealCard(errs[cursor], '--ds-accent-danger-line') …
  //   … empty state, unchanged …
})();
```

The commented "port" blocks name exact source lines and exact edits. The
implementer copies those lines from the current template (still available via
`git show HEAD:app/web/templates/admin_session_detail.html`) and applies the
stated edits. No other behaviour changes.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pytest tests/test_session_transcript_tool_pairing.py tests/test_session_detail_tokens.py tests/test_session_tool_call_totals.py tests/test_session_transcript_model.py tests/test_session_transcript_grouping_behavior.py tests/test_design_system_contract.py -q`
Expected: PASS. If `test_design_system_contract.py` flags a class in a
`ds.*` macro call, or a missing CSS rule, fix the template instead of the test.

- [ ] **Step 6: Syntax-check both JS files**

Run: `node --check app/web/static/js/session_transcript.js && node --check app/web/static/js/session_transcript_model.js`
Expected: no output, exit 0.

- [ ] **Step 7: Commit**

```bash
git add app/web/static/js/session_transcript.js app/web/templates/admin_session_detail.html tests/test_session_transcript_tool_pairing.py tests/test_session_detail_tokens.py tests/test_session_tool_call_totals.py
git commit -m "Session transcript: turn-based view with waterfall, readable content, attributes

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Changelog, browser verification, lanes

**Files:**
- Create: `changelog.d/session-transcript-viewer.md`

- [ ] **Step 1: Write the fragment**

```markdown
### Changed

- The admin session transcript viewer (`/admin/sessions/<user>/<file>`) is now organised by turn. Each user message heads a collapsible turn showing its prompt, reply preview, models, tokens, cost and wall time, and a waterfall of its steps; a mini timeline across turns sits in the header. Tool inputs and outputs render as readable JSON trees, tables (CSV, including CSV fields inside tool results) or markdown, each with a Raw toggle and copy. Every item has an Attributes drawer (model, stop reason, token breakdown, ids, durations), and the header shows session id, working directory, git branch and CLI version. Failed tool calls are marked red on the card, the output, the waterfall and the turn header. The All / Conversation / Tools filter is replaced by a "Hide tool calls" toggle that collapses tool runs to a pill (`?tools=hidden`; old `?view=` links still resolve).
- The transcript API (`GET /api/admin/sessions/{username}/{session_file}/transcript`) adds `session_meta` and `turn_costs`, and each event now carries its line's metadata (`model`, `message_id`, `stop_reason`, `usage` once per message, `parent_uuid`, `is_sidechain`, `is_meta`, `duration_ms`). Existing keys are unchanged.
```

- [ ] **Step 2: Run the doc/changelog guards**

Run: `python3 scripts/verify_syncmap.py && pytest tests/test_changelog_integrity.py -q`
Expected: PASS

- [ ] **Step 3: Verify in the Browser pane.** Load the `verify-agnes-app` skill to
start the server locally. Write a fixture session into the session data
directory: set `SESSION_DATA_DIR` to a scratch dir and create
`<dir>/<user-id>/demo.jsonl`. It should have:
  - two user turns
  - a Bash call that takes 3 s and fails (`is_error: true`)
  - an MCP result whose text is `{"query_name":"x","csv_data":"a,b\n1,2"}`
  - a markdown assistant reply
  - one `isMeta` line
  - two assistant lines sharing one `message.id`

Open `/admin/sessions/<user-id>/demo.jsonl` and check each of these:
  - two turns, with the meta line not starting a third
  - token count not doubled for the split message
  - red bar, red output and an error badge
  - the CSV table rendered inside the JSON tree
  - markdown rendered
  - Attributes opens
  - "Hide tool calls" collapses runs to pills showing "1 failed"
  - `?view=conversation` loads with tools hidden
  - `#ev-N` and "Next error" reveal hidden cards
  - no console errors (`read_console_messages`)

Take a screenshot as proof. Repeat on a `chat-*.jsonl` fixture where every
timestamp is equal, and check that sequence mode shows "timing not recorded".

- [ ] **Step 4: Run the lanes**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`, then `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`
Expected: PASS. For failures unrelated to this diff, confirm them on a
detached `origin/main` worktree and note them in the PR.

- [ ] **Step 5: Commit**

```bash
git add changelog.d/session-transcript-viewer.md
git commit -m "Changelog: session transcript viewer

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
