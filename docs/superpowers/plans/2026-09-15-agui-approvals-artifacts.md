# Approvals, questions and artifacts on the agent-session API — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a turn driven over `POST /api/v1/sessions/{id}/messages` answerable by a human — approval cards, AskUserQuestion cards and the tool-budget confirmation reach the SSE stream as AG-UI events, two REST routes carry the answer back, and both CLI surfaces (`agnes chat` REPL and `--jsonl`) can render and answer them.

**Architecture:** Five new AG-UI event types are added to the pure mapper (`app/api/agent_sse.py`) with the internal frames' own field names. The SSE caller opts in per request with `"interactive": true`, which sets `supports_approvals` on that turn's `StreamingSink` — the manager's existing `_approval_attended` derivation then treats the turn as attended without any new latched state. Two `202` answer routes reuse `require_session_principal` and hand the decision to `ChatManager.deliver_approval_decision` / `deliver_question_answer`, which are upgraded from `None` to a `Delivery` result so the route can report what it observed. The streaming generator gains a tick loop that renews the turn lease, emits SSE keepalive comments, and stretches the idle allowance while a human-input card is pending.

**Tech Stack:** Python 3.11+ (`requires-python = ">=3.11,<3.14"`), FastAPI + Starlette `StreamingResponse`, `asyncio`, pydantic v2 models, pytest (no `pytest-asyncio` — use `asyncio.run`), Typer/Click for the CLI.

**Spec:** [`docs/superpowers/specs/2026-09-15-agui-approvals-artifacts-design.md`](../specs/2026-09-15-agui-approvals-artifacts-design.md) — binding; its numbered Decisions are cited per task. Read it alongside this plan.

## Global Constraints

Every task's requirements implicitly include this section.

- **Local AG-UI vocabulary, exact spelling:** `APPROVAL_REQUEST`, `APPROVAL_RESOLVED`, `QUESTION_REQUEST`, `QUESTION_RESOLVED`, `CONFIRMATION_REQUIRED`. None is terminal — `SSE_TERMINAL_TYPES` stays `{"RUN_FINISHED", "RUN_ERROR"}` (Decision 1).
- **Event field names are the internal frames' own** — `request_id`, `tool`, `command`, `reason`, `timeout_seconds`, `decision`, `remembered`, `questions`, `answers`, `budget`. `attended` is server-internal and is NEVER forwarded (Wire contract).
- **`interactive` defaults to `false`** everywhere it appears (request body, JSONL `send`, REPL for `--once`/non-TTY). `false` must keep today's behavior byte-for-byte (Decision 2).
- **`delivered` means acceptance, never application** — "accepted by the runner's stdin or by the control stream" (Decision 4). No `409` on either answer route.
- **`RUN_ERROR.code` rule:** `code` if it is a non-empty string, else `kind` if it is a non-empty string, else absent. Internal categories are forwarded unmapped and documented as unstable/informational (Decision 9).
- **Timing constants (exact values):** `_TURN_LOCK_TTL_S = 600`, `_TURN_LOCK_RENEW_S = 60`, `_SSE_HEARTBEAT_S = 15`, `_IDLE_TIMEOUT_S = 300.0`, `_HITL_GRACE_S = 30`, `_STDIN_DELIVERY_TIMEOUT_S = 5.0`, CLI SSE read timeout `320.0` (existing, `cli/client.py:559`).
- **Protocol major stays `1`** for `agnes chat --jsonl` (Decision 11) — the new ops are additive.
- **Audit:** every new action string is registered in `src/audit_events.py::CATALOG`; every new mutating route declares a posture in `src/audit_posture.py`. Answer text is never audited — only `request_id`, the normalized decision/`dismissed` flag, and the outcome.
- **Security playbook** (`.claude/skills/agnes-conventions/references/security.md`): `request_id` is caller-supplied and lands in a URL path — percent-encode it on the CLI side (`urllib.parse.quote(rid, safe="")`) and never interpolate it into anything but a path segment.
- **Vendor-agnostic:** no customer names, domains, project ids or internal hostnames anywhere in code, tests, docs, commit messages or PR text.
- **CHANGELOG:** exactly one new fragment, `changelog.d/agui-approvals.md`, added in Task 11. Never edit `CHANGELOG.md`.
- **Branch:** `pd/agui-approvals-artifacts`, stacked on `pd/cli-chat-jsonl-protocol` (PR #2486). Work only in the worktree `.worktrees/pd-agui-approvals-artifacts`.

## Verification (run per task, in this order)

```bash
scripts/verify_syncmap.py                                                   # instant; sync-map rows no test guards
.venv/bin/pytest <the test files this task touched> -q                      # the task's own gate
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q   # what the diff touches
```

Before the final push only (once, after Task 11):

```bash
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```

Never run the full suite locally — CI runs it on the push.

## File Structure

| File | Responsibility | Task |
|---|---|---|
| `app/api/agent_sse.py` | pure frame→AG-UI mapper; five new branches + the `RUN_ERROR.code` rule | 1 |
| `app/chat/kai_engine_provider.py` | literal `remembered` emission (1); pending-approval claim + reordered question-failure path (3) | 1, 3 |
| `app/chat/streaming_sink.py` | `supports_approvals` constructor flag | 2 |
| `app/chat/manager.py` | `DeliveryOutcome`/`Delivery`; local helpers report write success; bounded stdin delivery | 4 |
| `app/api/agent_sessions.py` | `interactive` body field + sink flag (2); two answer routes (5); lease renewal (6); heartbeat + pending-deadline idle logic (7) | 2, 5, 6, 7 |
| `src/audit_events.py`, `src/audit_posture.py` | two new cataloged actions + two posture entries | 5 |
| `tests/test_documentation_api_triple_surface.py` | two `_EXEMPT` entries + corrected artifact reason | 5 |
| `docs/api-reference.md`, `tests/snapshots/openapi.json` | route docs + inventory; regenerated snapshot | 5 |
| `cli/commands/chat_jsonl.py` | `send.interactive`, `approve`, `answer`, `artifacts`, `HELLO.capabilities` | 9 |
| `cli/commands/chat.py` | `_LineSource`, `_CardOwner`, interactive `_send_turn` | 10 |
| `docs/cli-chat-jsonl.md`, `changelog.d/agui-approvals.md` | docs + changelog fragment | 11 |

---

### Task 1: AG-UI mapper — five new branches, `RUN_ERROR.code`, drift guard

**Files:**
- Modify: `app/api/agent_sse.py:11-22` (module docstring mapping table), `app/api/agent_sse.py:56-85` (`frame_to_agui`)
- Modify: `app/chat/kai_engine_provider.py:817-826` (`_post_approval`'s closing frame — build the `remembered` key as a dict LITERAL)
- Test: `tests/test_agent_sse.py` (new cases in `TestFrameToAgui`, extended `TestMapperFieldsMatchRealEmitters`)

**Why the `kai_engine_provider.py` edit lives in THIS task and not Task 3:** the drift guard
(`tests/test_agent_sse.py::test_every_field_the_mapper_reads_is_written_by_an_emitter`) only sees dict
literals — `_emitted_frame_fields` walks `ast.Dict` nodes with a constant `"type"` key. The provider
currently writes `resolved["remembered"] = True` as a dynamic assignment, so the moment this task's
mapper reads `frame.get("remembered")` the guard fails. The literal emission is part of shipping the
guard, not part of Task 3's pending-claim work (spec Decision 8).

**Interfaces:**
- Produces: `frame_to_agui(frame: dict[str, Any]) -> Optional[dict[str, Any]]` — unchanged signature; five additional non-`None` returns, and the `error` branch may now carry `"code"`.
- Produces: `SSE_TERMINAL_TYPES` unchanged (`{"RUN_FINISHED", "RUN_ERROR"}`).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_sse.py`, inside `class TestFrameToAgui`:

```python
    def test_approval_request_maps_to_approval_request(self):
        # Field names are the runner frame's own (app/chat/runner.py's
        # ApprovalGate.__call__ emits exactly these five).
        frame = {
            "type": "approval_request",
            "request_id": "appr-1-abc",
            "tool": "Bash",
            "command": "rm -rf /tmp/x",
            "reason": "destructive",
            "timeout_seconds": 300,
            "attended": True,
        }
        assert frame_to_agui(frame) == {
            "type": "APPROVAL_REQUEST",
            "request_id": "appr-1-abc",
            "tool": "Bash",
            "command": "rm -rf /tmp/x",
            "reason": "destructive",
            "timeout_seconds": 300,
        }

    def test_approval_request_never_forwards_attended(self):
        # `attended` is server-internal bookkeeping (ChatManager._approval_attended);
        # a client must never read it as a claim about itself.
        assert "attended" not in frame_to_agui({"type": "approval_request", "attended": False})

    def test_approval_resolved_minimal(self):
        assert frame_to_agui({"type": "approval_resolved", "request_id": "a1", "decision": "allow"}) == {
            "type": "APPROVAL_RESOLVED",
            "request_id": "a1",
            "decision": "allow",
        }

    def test_approval_resolved_with_reason_and_remembered(self):
        frame = {
            "type": "approval_resolved",
            "request_id": "a1",
            "decision": "allow_session",
            "reason": "the sandbox restarted before this was answered",
            "remembered": True,
        }
        assert frame_to_agui(frame) == {
            "type": "APPROVAL_RESOLVED",
            "request_id": "a1",
            "decision": "allow_session",
            "reason": "the sandbox restarted before this was answered",
            "remembered": True,
        }

    def test_approval_resolved_omits_absent_optionals(self):
        out = frame_to_agui({"type": "approval_resolved", "request_id": "a1", "decision": "deny"})
        assert "reason" not in out and "remembered" not in out

    def test_question_request_forwards_questions_verbatim(self):
        questions = [
            {
                "question": "Which environment?",
                "header": "Target",
                "options": [{"label": "staging", "description": "safe"}, {"label": "prod"}],
                "multiSelect": False,
            }
        ]
        assert frame_to_agui({"type": "question_request", "request_id": "q1", "questions": questions,
                              "timeout_seconds": 300}) == {
            "type": "QUESTION_REQUEST",
            "request_id": "q1",
            "questions": questions,
            "timeout_seconds": 300,
        }

    def test_question_resolved_answered_carries_answers(self):
        assert frame_to_agui({"type": "question_resolved", "request_id": "q1", "decision": "answered",
                              "answers": {"Which environment?": "staging"}}) == {
            "type": "QUESTION_RESOLVED",
            "request_id": "q1",
            "decision": "answered",
            "answers": {"Which environment?": "staging"},
        }

    def test_question_resolved_dismissed_omits_answers(self):
        out = frame_to_agui({"type": "question_resolved", "request_id": "q1", "decision": "dismissed"})
        assert out == {"type": "QUESTION_RESOLVED", "request_id": "q1", "decision": "dismissed"}

    def test_confirmation_required_maps_with_int_budget(self):
        # `budget` is the integer tool_calls_per_turn, not a string label.
        assert frame_to_agui({"type": "confirmation_required", "reason": "tool_call_budget", "budget": 25}) == {
            "type": "CONFIRMATION_REQUIRED",
            "reason": "tool_call_budget",
            "budget": 25,
        }

    def test_confirmation_required_is_not_terminal(self):
        assert "CONFIRMATION_REQUIRED" not in SSE_TERMINAL_TYPES

    def test_run_error_code_prefers_code_over_kind(self):
        assert frame_to_agui({"type": "error", "message": "m", "code": "stream_overflow", "kind": "k"}) == {
            "type": "RUN_ERROR",
            "message": "m",
            "code": "stream_overflow",
        }

    def test_run_error_code_falls_back_to_kind(self):
        assert frame_to_agui({"type": "error", "message": "m", "kind": "engine_approval_failed"}) == {
            "type": "RUN_ERROR",
            "message": "m",
            "code": "engine_approval_failed",
        }

    def test_run_error_omits_code_when_neither_is_a_non_empty_string(self):
        assert frame_to_agui({"type": "error", "message": "m"}) == {"type": "RUN_ERROR", "message": "m"}
        assert frame_to_agui({"type": "error", "message": "m", "code": "", "kind": ""}) == {
            "type": "RUN_ERROR",
            "message": "m",
        }
        assert frame_to_agui({"type": "error", "message": "m", "code": 7, "kind": None}) == {
            "type": "RUN_ERROR",
            "message": "m",
        }
```

Extend the drift guard in the same file, replacing `test_the_guard_actually_sees_both_sides`'s body and adding one case:

```python
class TestMapperFieldsMatchRealEmitters:
    def test_the_guard_actually_sees_both_sides(self):
        # A drift check that reads nothing asserts nothing. Pin that both
        # AST extractors found the frame types this mapper is built around,
        # so a parser that silently stops matching (a refactor to a dispatch
        # dict, a renamed parameter) fails loudly instead of passing empty.
        reads = _mapper_reads()
        emitted = _emitted_frame_fields()
        human_input = {
            "approval_request",
            "approval_resolved",
            "question_request",
            "question_resolved",
            "confirmation_required",
        }
        assert {"token", "assistant_message", "tool_call", "tool_result", "error"} | human_input <= set(reads)
        assert reads["token"], "extractor found no field read for the token branch"
        assert {"token", "assistant_message", "tool_call", "tool_result"} | human_input <= set(emitted)

    def test_remembered_is_emitted_as_a_dict_literal(self):
        # The engine provider used to set this key dynamically
        # (`resolved["remembered"] = True`), which `_emitted_frame_fields`
        # cannot see — so the mapper could read a field no emitter appeared
        # to write. Pinned here because the guard above is only as honest as
        # the literal it can parse (spec Decision 8).
        assert "remembered" in _emitted_frame_fields()["approval_resolved"]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_sse.py -q`
Expected: FAIL — the new `TestFrameToAgui` cases get `None` from `frame_to_agui`, and `test_remembered_is_emitted_as_a_dict_literal` fails with a `KeyError`/missing-key assertion.

- [ ] **Step 3: Make `remembered` a dict literal in the engine provider**

In `app/chat/kai_engine_provider.py`, replace the tail of `_post_approval` (currently at `:817-826`):

```python
        if silent:
            return
        # Built as ONE dict literal (never `resolved["remembered"] = True`
        # afterwards): `tests/test_agent_sse.py`'s emitter/mapper drift guard
        # parses this module's AST and only sees literal keys, so a key set
        # dynamically is invisible to it and the mapper could read a field no
        # emitter appears to write (spec Decision 8).
        if remembered:
            self.stdout.feed_frame(
                {
                    "type": "approval_resolved",
                    "request_id": request_id,
                    "decision": "deny" if not approved else decision,
                    "remembered": True,
                }
            )
            return
        self.stdout.feed_frame(
            {
                "type": "approval_resolved",
                "request_id": request_id,
                "decision": "deny" if not approved else decision,
            }
        )
```

- [ ] **Step 4: Write the mapper branches**

In `app/api/agent_sse.py`, insert immediately before the `if ftype == "done":` line, and replace the `error` branch:

```python
    if ftype == "approval_request":
        # Field names are the runner's own (ApprovalGate.__call__). `attended`
        # is deliberately absent: it is ChatManager's internal record of who
        # was attached when the card was RAISED, not a statement to a client.
        return {
            "type": "APPROVAL_REQUEST",
            "request_id": frame.get("request_id"),
            "tool": frame.get("tool"),
            "command": frame.get("command"),
            "reason": frame.get("reason"),
            "timeout_seconds": frame.get("timeout_seconds"),
        }
    if ftype == "approval_resolved":
        resolved: dict[str, Any] = {
            "type": "APPROVAL_RESOLVED",
            "request_id": frame.get("request_id"),
            "decision": frame.get("decision"),
        }
        # Optional on the wire, not null-filled: a client reconciling cards by
        # request_id checks presence, and a `reason: null` on every clean
        # resolution is noise on the most frequent event of the pair.
        if frame.get("reason") is not None:
            resolved["reason"] = frame.get("reason")
        if frame.get("remembered"):
            resolved["remembered"] = True
        return resolved
    if ftype == "question_request":
        # `questions` is forwarded verbatim — the item schema (question,
        # header, options[{label, description}], multiSelect) is whatever the
        # AskUserQuestion tool produced, and the web composer
        # (app/web/static/js/chat.js::renderQuestionRequest) consumes exactly
        # that shape. Re-projecting it here would be a second, drifting copy.
        return {
            "type": "QUESTION_REQUEST",
            "request_id": frame.get("request_id"),
            "questions": frame.get("questions"),
            "timeout_seconds": frame.get("timeout_seconds"),
        }
    if ftype == "question_resolved":
        answered: dict[str, Any] = {
            "type": "QUESTION_RESOLVED",
            "request_id": frame.get("request_id"),
            "decision": frame.get("decision"),
        }
        if frame.get("answers") is not None:
            answered["answers"] = frame.get("answers")
        if frame.get("reason") is not None:
            answered["reason"] = frame.get("reason")
        return answered
    if ftype == "confirmation_required":
        # `budget` is the integer tool_calls_per_turn. NOT terminal — the
        # runner's own `done` follows it.
        return {
            "type": "CONFIRMATION_REQUIRED",
            "reason": frame.get("reason"),
            "budget": frame.get("budget"),
        }
```

and replace the existing `error` branch with:

```python
    if ftype == "error":
        # `code` rule (spec Decision 9): `code` when it is a non-empty string,
        # else `kind` when it is a non-empty string, else absent. Internal
        # categories (`engine_approval_failed`, `stream_overflow`, ...) are
        # forwarded UNMAPPED and documented as unstable/informational —
        # clients tolerate unknown codes and never infer execution state from
        # one.
        run_error: dict[str, Any] = {"type": "RUN_ERROR", "message": frame.get("message")}
        code = frame.get("code")
        if not (isinstance(code, str) and code):
            code = frame.get("kind")
        if isinstance(code, str) and code:
            run_error["code"] = code
        return run_error
```

Update the module docstring's mapping table (`app/api/agent_sse.py:11-22`) — replace the `- ``error``` line and add five rows before the "anything else" row:

```
- ``error``             -> ``RUN_ERROR`` (message, + code per the code/kind rule)
- ``approval_request``  -> ``APPROVAL_REQUEST``
- ``approval_resolved`` -> ``APPROVAL_RESOLVED``
- ``question_request``  -> ``QUESTION_REQUEST``
- ``question_resolved`` -> ``QUESTION_RESOLVED``
- ``confirmation_required`` -> ``CONFIRMATION_REQUIRED``
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sse.py tests/test_agent_sse_contract.py -q`
Expected: PASS (the contract test is unaffected — its canned frames map as before).

- [ ] **Step 6: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/api/agent_sse.py app/chat/kai_engine_provider.py tests/test_agent_sse.py
git commit -m "feat(api): map approval, question and confirmation frames to AG-UI events"
```

---

### Task 2: `StreamingSink.supports_approvals` + the `interactive` request field

**Files:**
- Modify: `app/chat/streaming_sink.py:65-80` (`__init__`)
- Modify: `app/api/agent_sessions.py:109-137` (`SendSessionMessageBody`), `app/api/agent_sessions.py:311` (sink construction)
- Test: `tests/test_streaming_sink.py` (flag default + explicit), `tests/test_agent_sessions_api.py` (flag reaches the sink), `tests/test_chat_manager.py` (attended vs unattended, disconnect with a pending card)

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `StreamingSink(*, maxsize: int = DEFAULT_MAXSIZE, put_timeout_s: float = DEFAULT_PUT_TIMEOUT_S, supports_approvals: bool = False)` with a public instance attribute `supports_approvals: bool`.
- Produces: `SendSessionMessageBody.interactive: bool = False`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_streaming_sink.py`:

```python
def test_streaming_sink_is_not_approval_capable_by_default():
    # Opt-in on purpose: ChatManager._approval_attended reads this attribute
    # off every attached sink, and a sink that cannot carry a decision back
    # must never claim a card nobody can answer.
    assert StreamingSink().supports_approvals is False


def test_streaming_sink_advertises_approvals_when_asked():
    assert StreamingSink(supports_approvals=True).supports_approvals is True
```

Append to `tests/test_agent_sessions_api.py` (after `test_post_message_accepts_response_format_without_error`):

```python
class _SinkRecordingManager(FakeManager):
    """Records the `supports_approvals` flag of the sink seated for the turn."""

    def __init__(self):
        super().__init__()
        self.seated_supports_approvals: list[bool] = []

    async def attach(self, chat_id, sink, is_primary: bool = True) -> None:
        self.seated_supports_approvals.append(getattr(sink, "supports_approvals", False))
        await super().attach(chat_id, sink)


def test_interactive_true_makes_the_turn_sink_approval_capable(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _SinkRecordingManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert manager.seated_supports_approvals == [True]


def test_interactive_defaults_to_false(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _SinkRecordingManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert manager.seated_supports_approvals == [False]


def test_interactive_must_be_a_boolean(env, monkeypatch):
    # NOT `"yes"`: pydantic v2's lax bool validator accepts "yes"/"on"/"1"
    # and would coerce it to True, so that value proves nothing. A list is
    # rejected by every mode.
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, FakeManager())
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": ["maybe"]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 422
```

Append to `tests/test_chat_manager.py`, next to `test_agent_api_one_shot_denies_approval_immediately`:

```python
def test_interactive_streaming_sink_keeps_an_api_session_attended(manager: ChatManager):
    """An API-origin session whose caller opted in (`"interactive": true`)
    seats a card-capable StreamingSink, so the request is NOT auto-denied —
    the same derivation that lets a Slack session continued on the web
    approve (spec Decision 2). Attendance is derived from the attached sinks,
    never latched at spawn time."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", StreamingSink(supports_approvals=True), surface=Surface.API.value
        )
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == [], "an interactive API turn must not be auto-denied"
        pending = list(live.pending_approvals.values())
        assert pending and pending[0]["attended"] is True

    asyncio.run(_run())


def test_non_interactive_streaming_sink_still_denies_immediately(manager: ChatManager):
    """`interactive` omitted keeps today's behavior byte-for-byte: the sink is
    push-only, so the API-origin fast deny fires."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", StreamingSink(), surface=Surface.API.value
        )
        await _pump_one_approval_request(manager, live)

        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}
        ]

    asyncio.run(_run())


def test_interactive_client_disconnect_with_a_pending_card_denies_as_unattended(manager: ChatManager):
    """Disconnect policy, unchanged and documented (spec Decision 3): the sink
    is pruned by detach_sink, _renotify_unattended_approvals re-derives
    attendance, and an API-origin session resolves the card immediately as
    `unattended`. No grace period is promised — the client can resend the
    prompt."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        sink = StreamingSink(supports_approvals=True)
        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", sink, surface=Surface.API.value)
        await _pump_one_approval_request(manager, live)
        assert _approval_decisions_written(live.handle) == []

        await manager.detach_sink(s.id, sink)

        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}
        ]

    asyncio.run(_run())
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_streaming_sink.py tests/test_agent_sessions_api.py -k "approval or interactive" tests/test_chat_manager.py -k "interactive" -q`
Expected: FAIL — `StreamingSink()` has no `supports_approvals`, and `interactive` is silently ignored by the body model.

- [ ] **Step 3: Add the sink flag**

In `app/chat/streaming_sink.py`, change `__init__`:

```python
    def __init__(
        self,
        *,
        maxsize: int = DEFAULT_MAXSIZE,
        put_timeout_s: float = DEFAULT_PUT_TIMEOUT_S,
        supports_approvals: bool = False,
    ) -> None:
        #: Whether the SSE caller that owns this sink opted in to answering
        #: approval/question cards (`POST .../messages` body `"interactive":
        #: true`). Read by `ChatManager._approval_attended` off every attached
        #: sink — an instance attribute rather than a class attribute
        #: precisely because it is per-REQUEST here, unlike the web wrapper
        #: (`app.chat.replay.GapReplayGate.supports_approvals = True`), which
        #: is capable by construction. Default False keeps every existing
        #: caller (one-shot `/responses`, a plain `/messages` POST) on the
        #: push-only path it has today.
        self.supports_approvals = supports_approvals
        self._queue: "asyncio.Queue[Any]" = asyncio.Queue(maxsize=maxsize)
```

(leave the remaining body of `__init__` unchanged).

- [ ] **Step 4: Add the request field and wire it**

In `app/api/agent_sessions.py`, add to `SendSessionMessageBody` after `response_format`:

```python
    #: Opt-in interactivity (spec Decision 2). When true, THIS request's
    #: `StreamingSink` advertises `supports_approvals`, so an approval or
    #: question raised during the turn is treated as attended and reaches the
    #: caller as an `APPROVAL_REQUEST`/`QUESTION_REQUEST` event instead of
    #: being auto-resolved as `unattended`. Attended-ness is still DERIVED
    #: from the attached sinks on every read (`ChatManager._approval_attended`)
    #: and never latched: if this client disconnects while a card is pending,
    #: the sink is pruned and the card resolves as `unattended` immediately —
    #: an answer route exists, but no grace period is promised (Decision 3).
    #: Default false keeps today's behavior byte-for-byte.
    interactive: bool = False
```

and change the sink construction (`app/api/agent_sessions.py:311`):

```python
    sink = StreamingSink(supports_approvals=body.interactive)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_streaming_sink.py tests/test_agent_sessions_api.py tests/test_chat_manager.py -q`
Expected: PASS.

- [ ] **Step 6: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/chat/streaming_sink.py app/api/agent_sessions.py tests/test_streaming_sink.py tests/test_agent_sessions_api.py tests/test_chat_manager.py
git commit -m "feat(api): interactive SSE turns seat an approval-capable streaming sink"
```

---

### Task 3: Engine provider — pending-approval claim and resolution-before-error

**Files:**
- Modify: `app/chat/kai_engine_provider.py:756-830` (`_post_approval`: claim membership before any await; new `knows_approval` helper on the handle)
- Modify: `app/chat/kai_engine_provider.py:618-700` (`_resolve_question`: emit the resolution BEFORE the terminal error)
- Test: `tests/test_kai_engine_provider.py`

**Interfaces:**
- Consumes: the literal `approval_resolved` emission from Task 1.
- Produces: `KaiEngineHandle.knows_approval(request_id: str) -> bool` — synchronous, no await, `True` iff the in-flight turn still has that id parked in `state.pending_approvals`. Task 4's manager calls it through `getattr(live.handle, "knows_approval", None)` so the native runner handle (which has no such method) is unaffected.
- Produces: `_post_approval` returns early (no engine POST, no frames) for an id it does not hold.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_kai_engine_provider.py` (match the file's existing fixture/helper names when wiring the handle — the assertions below are what matters):

```python
def test_a_duplicate_approval_decision_is_dropped_before_the_engine_post(engine_handle, posted):
    """Today every non-empty request_id is posted upstream. A second decision
    for one parked call (a Submit racing the timeout, a reconnected client
    resending) produced a second POST, and a 404/409 from it fed a terminal
    `error` frame (`engine_approval_failed`) that ends the whole stream. The
    pending set IS the single-resolution claim — mirroring _resolve_question
    (spec Decision 5)."""

    async def _run():
        state = engine_handle._turn_state
        state.pending_approvals.add("call-1")

        await engine_handle._post_approval("call-1", "allow")
        await engine_handle._post_approval("call-1", "allow")

        assert len(posted) == 1, "the duplicate reached the engine"
        resolutions = [f for f in engine_handle.stdout.frames if f["type"] == "approval_resolved"]
        assert len(resolutions) == 1, "the client saw two resolutions for one card"
        assert not [f for f in engine_handle.stdout.frames if f["type"] == "error"]

    asyncio.run(_run())


def test_an_unknown_approval_id_is_dropped_locally(engine_handle, posted):
    async def _run():
        await engine_handle._post_approval("never-raised", "allow")
        assert posted == []
        assert engine_handle.stdout.frames == []

    asyncio.run(_run())


def test_knows_approval_reports_pending_membership(engine_handle):
    engine_handle._turn_state.pending_approvals.add("call-1")
    assert engine_handle.knows_approval("call-1") is True
    assert engine_handle.knows_approval("call-2") is False


def test_a_question_answer_that_cannot_be_delivered_resolves_before_it_errors(engine_handle, failing_post):
    """`_event_stream` and the CLI both stop on the first RUN_ERROR, so a
    resolution emitted AFTER the terminal error never reaches the client and
    the card stays live forever with dead buttons. Every terminal event
    retires outstanding cards, so the resolution must come first (spec
    Decision 8)."""

    async def _run():
        state = engine_handle._turn_state
        state.pending_questions.add("call-q")
        await engine_handle._resolve_question(state, "call-q", "answered", answers={"Q": "A"})

        types = [f["type"] for f in engine_handle.stdout.frames]
        assert types == ["question_resolved", "error"], types
        assert engine_handle.stdout.frames[0]["decision"] == "cancelled"
        assert engine_handle.stdout.frames[1]["kind"] == "engine_question_failed"

    asyncio.run(_run())
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_kai_engine_provider.py -q`
Expected: FAIL — two POSTs and two resolutions for the duplicate; `AttributeError: knows_approval`; the failure path emits `error` then `question_resolved`.

- [ ] **Step 3: Claim membership in `_post_approval`**

In `app/chat/kai_engine_provider.py`, replace the head of `_post_approval`'s body (everything from `approved = decision in (...)` down to and including the `try:`/`except` block's `return`) with:

```python
        approved = decision in ("allow", "allow_session")
        # The pending-set membership check is the single-resolution claim —
        # the same one `_resolve_question` already makes. Claimed BEFORE any
        # await, so two decisions that race (a Submit against the expiry, a
        # duplicate from a reconnected client, an answer for a card this turn
        # never raised) cannot both get past it. Without it every non-empty id
        # was posted upstream, and the second post's 404 fed a terminal
        # `engine_approval_failed` error frame that ends the whole stream
        # (spec Decision 5).
        #
        # `silent`/`remembered` callers answer a call NO card was raised for,
        # so they legitimately hold no pending entry — they pass their own id
        # in and are exempt from the claim.
        state = self._turn_state
        claimed = silent or remembered
        if not claimed:
            if state is None or request_id not in state.pending_approvals:
                logger.info(
                    "kai engine handle: approval decision for unknown/already-resolved request %s — dropped",
                    request_id,
                )
                return
            state.pending_approvals.discard(request_id)
        try:
            token = await self._bearer()
            resp = await self._client.post(
                f"{self._base_url}/api/chat/{self._chat_id}/approval",
                headers={"Authorization": f"Bearer {token}"},
                json={"toolUseId": request_id, "approved": approved},
            )
            resp.raise_for_status()
        except Exception:  # noqa: BLE001 - resolution frame must still go out
            logger.warning("kai engine handle: approval post failed for %s", self._chat_id, exc_info=True)
            self.stdout.feed_frame(
                {
                    "type": "error",
                    "kind": "engine_approval_failed",
                    "message": "The approval decision could not be delivered to the engine.",
                }
            )
            return
        # The card was retired from the turn's pending set by the claim above
        # (or was never in it, for the silent/remembered callers), so the
        # engine's later tool-output — or turn end — cannot resolve it a
        # second time with a contradicting decision.
        if state is not None and decision == "allow_session":
            key = state.approval_keys.get(request_id)
            if key:
                self._session_approved.add(key)
```

Then add the read-only membership probe next to it:

```python
    def knows_approval(self, request_id: str) -> bool:
        """Whether this handle still holds ``request_id`` parked and unresolved.

        Synchronous and side-effect free, so `ChatManager.deliver_approval_
        decision` can ask BEFORE writing to stdin and report an honest
        `unknown_request` instead of an `accepted_local` for a decision this
        handle is about to drop on the floor (spec Decision 5). Duck-typed:
        the native runner handle has no such method and the manager's
        `getattr` lookup leaves it on today's path, where a duplicate answer
        is a harmless no-op at the gate.
        """
        state = self._turn_state
        return state is not None and request_id in state.pending_approvals
```

- [ ] **Step 4: Reorder `_resolve_question`'s failure path**

In `app/chat/kai_engine_provider.py`, inside `_resolve_question`'s `except` block, swap the two `feed_frame` calls so the resolution goes first:

```python
        except Exception:  # noqa: BLE001 - the card must still be retired
            logger.warning("kai engine handle: question answer post failed for %s", self._chat_id, exc_info=True)
            # Resolution BEFORE the terminal error, not after: `app.api.
            # agent_sessions._event_stream` and `cli/commands/chat.py::
            # _send_turn` both stop consuming at the first RUN_ERROR, so a
            # resolution emitted after one never reaches the client and the
            # card stays on screen with live buttons over a tool call that
            # will never receive the answer. Retired as "cancelled" because
            # this call claimed the request above — nothing else will resolve
            # it (spec Decision 8).
            self.stdout.feed_frame(
                {
                    "type": "question_resolved",
                    "request_id": request_id,
                    "decision": "cancelled",
                    "reason": "the answer could not be delivered to the engine",
                }
            )
            self.stdout.feed_frame(
                {
                    "type": "error",
                    "kind": "engine_question_failed",
                    "message": "The answer could not be delivered to the engine.",
                }
            )
            return
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_kai_engine_provider.py tests/test_agent_sse.py -q`
Expected: PASS.

- [ ] **Step 6: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/chat/kai_engine_provider.py tests/test_kai_engine_provider.py
git commit -m "fix(chat): engine approvals claim the pending id, and a failed answer resolves before it errors"
```

---

### Task 4: `Delivery` result in the manager + bounded stdin delivery

**Files:**
- Modify: `app/chat/manager.py` — new module-level `DeliveryOutcome`/`Delivery`/`_STDIN_DELIVERY_TIMEOUT_S` near `_RECORDED_APPROVAL_DECISIONS` (`:512-515`); `deliver_approval_decision` (`:3176-3234`); `_deliver_local_approval` (`:3334-3355`); `deliver_question_answer` (`:3375-3444`); `_deliver_local_question` (`:3445-3484`)
- Test: `tests/test_chat_manager.py`

**Interfaces:**
- Consumes: `KaiEngineHandle.knows_approval(request_id) -> bool` from Task 3 (duck-typed, optional).
- Produces:
  - `class DeliveryOutcome(StrEnum)` with members `ACCEPTED_LOCAL = "accepted_local"`, `PUBLISHED = "published"`, `NO_DESTINATION = "no_destination"`, `FAILED = "failed"`.
  - `class Delivery(NamedTuple)` with `outcome: DeliveryOutcome` and `reason: str | None`; `Delivery.delivered` property → `outcome in (ACCEPTED_LOCAL, PUBLISHED)`.
  - `ChatManager.deliver_approval_decision(chat_id, request_id, decision, *, sender_email=None) -> Delivery`
  - `ChatManager.deliver_question_answer(chat_id, request_id, *, answers=None, dismissed=False, sender_email=None) -> Delivery`
  - `ChatManager._deliver_local_approval(live, request_id, decision) -> bool` (True = written and drained)
  - `ChatManager._deliver_local_question(live, request_id, *, answers=None, dismissed=False, unattended=False) -> bool`

**Why `Delivery` and not a bare `DeliveryOutcome`:** the spec's Decision 5 requires the route to report
`outcome: "failed"` **with `reason: "unknown_request"`** for an engine id the handle no longer holds,
which a four-member enum cannot express. `Delivery` carries the enum plus that optional reason; the
WS handlers in `app/api/chat.py` keep ignoring the return value either way.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_chat_manager.py`:

```python
def test_local_approval_delivery_reports_accepted_local(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        result = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        assert result.delivered is True
        assert result.reason is None
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}
        ]

    asyncio.run(_run())


def test_a_failed_stdin_write_reports_failed_not_accepted(manager: ChatManager):
    """The local helper used to swallow the exception and return None, so the
    caller could not tell a delivered decision from a lost one (spec
    Decision 3)."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        class _DeadStdin:
            def write(self, b):
                raise BrokenPipeError("sandbox went away")

            async def drain(self):
                return None

        class _DeadHandle:
            stdin = _DeadStdin()

        live.handle = _DeadHandle()
        result = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.FAILED
        assert result.delivered is False

    asyncio.run(_run())


def test_a_stalled_drain_is_bounded_and_reports_failed(manager: ChatManager, monkeypatch):
    """`await drain()` against a sandbox whose pipe is full blocks the HTTP
    route's own event loop for as long as the peer stays stuck. Bounded by
    `_STDIN_DELIVERY_TIMEOUT_S` (spec Decision 3)."""

    async def _run():
        import app.chat.manager as manager_mod
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        monkeypatch.setattr(manager_mod, "_STDIN_DELIVERY_TIMEOUT_S", 0.05)

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())

        class _StalledStdin:
            def write(self, b):
                return None

            async def drain(self):
                await asyncio.sleep(30)

        class _StalledHandle:
            stdin = _StalledStdin()

        live.handle = _StalledHandle()
        started = asyncio.get_running_loop().time()
        result = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.FAILED
        assert asyncio.get_running_loop().time() - started < 5.0

    asyncio.run(_run())


def test_no_live_runner_and_no_owner_reports_no_destination(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome

        result = await manager.deliver_approval_decision("no-such-session", "appr-1", "deny", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.NO_DESTINATION
        assert result.delivered is False

    asyncio.run(_run())


def test_an_engine_id_the_handle_no_longer_holds_reports_unknown_request(manager: ChatManager):
    """Decision 5: the engine provider drops an unknown/duplicate id locally.
    The manager asks the handle first (duck-typed `knows_approval`) so the
    route reports the drop instead of an `accepted_local` for a decision that
    goes nowhere."""

    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        real_handle = live.handle

        class _EngineHandle:
            stdin = real_handle.stdin

            def knows_approval(self, request_id: str) -> bool:
                return request_id == "call-live"

        live.handle = _EngineHandle()
        result = await manager.deliver_approval_decision(s.id, "call-gone", "allow", sender_email="u@x")
        assert result.outcome is DeliveryOutcome.FAILED
        assert result.reason == "unknown_request"
        assert _approval_decisions_written(real_handle) == [], "a dropped decision must not reach stdin"

        ok = await manager.deliver_approval_decision(s.id, "call-live", "allow", sender_email="u@x")
        assert ok.outcome is DeliveryOutcome.ACCEPTED_LOCAL

    asyncio.run(_run())


def test_question_answer_delivery_reports_accepted_local(manager: ChatManager):
    async def _run():
        from app.chat.manager import DeliveryOutcome
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        result = await manager.deliver_question_answer(
            s.id, "ques-1", answers={"Which environment?": "staging"}, sender_email="u@x"
        )
        assert result.outcome is DeliveryOutcome.ACCEPTED_LOCAL
        written = [
            json.loads(line)
            for line in b"".join(live.handle._stdin_buf).decode().splitlines()
            if line.strip()
        ]
        assert written == [
            {"type": "question_answer", "request_id": "ques-1", "answers": {"Which environment?": "staging"}}
        ]

    asyncio.run(_run())


def test_unattended_resolution_still_works_when_delivery_reports(manager: ChatManager):
    """`_resolve_if_unattended` ignores the new return value — the API-origin
    fast deny must be unchanged."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = _attach_fake_live_with_fake_handle(
            manager, s.id, "u@x", StreamingSink(), surface=Surface.API.value
        )
        await _pump_one_approval_request(manager, live)
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}
        ]

    asyncio.run(_run())
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_chat_manager.py -q`
Expected: FAIL — `ImportError: cannot import name 'DeliveryOutcome'`.

- [ ] **Step 3: Add the result types and the bound**

In `app/chat/manager.py`, right after `_RECORDED_APPROVAL_DECISIONS` (`:515`), add:

```python
#: Bound on one stdin delivery of an approval decision / question answer.
#: These writes run on an HTTP route's own event loop; `await drain()` against
#: a sandbox whose pipe is full blocks it for as long as the peer stays stuck,
#: so a decision nobody can deliver must cost 5 seconds, not the request
#: (spec Decision 3). `write()` fills the transport buffer synchronously and
#: only `drain()` awaits, so a timeout here never leaves a HALF-WRITTEN line
#: on the runner's stdin — the bytes are already whole in the buffer and flush
#: when the peer recovers.
_STDIN_DELIVERY_TIMEOUT_S = 5.0


class DeliveryOutcome(StrEnum):
    """What the manager OBSERVED while routing one human answer.

    Never a claim that the decision was applied: the manager cannot prove a
    runner is still parked on that request, and the answer routes say so
    (`delivered` is acceptance, not application — spec Decision 4).
    """

    #: Written to the owning runner's stdin and drained.
    ACCEPTED_LOCAL = "accepted_local"
    #: Handed to the inbound control stream for the gateway that owns the session.
    PUBLISHED = "published"
    #: No live runner here and no other gateway owns the session — the pending
    #: request died with it.
    NO_DESTINATION = "no_destination"
    #: A destination existed and the write/publish failed, or the destination
    #: rejected the id outright (see `Delivery.reason`).
    FAILED = "failed"


class Delivery(NamedTuple):
    """`DeliveryOutcome` plus the optional machine-readable reason a FAILED
    outcome carries (`"unknown_request"` — spec Decision 5)."""

    outcome: DeliveryOutcome
    reason: str | None = None

    @property
    def delivered(self) -> bool:
        return self.outcome in (DeliveryOutcome.ACCEPTED_LOCAL, DeliveryOutcome.PUBLISHED)
```

Add the imports this needs to the module's import block: `from enum import StrEnum` and `NamedTuple` to the existing `typing` import.

- [ ] **Step 4: Make the local helpers report success, bounded**

Replace `_deliver_local_approval` in `app/chat/manager.py`:

```python
    async def _deliver_local_approval(self, live: LiveSession, request_id: str, decision: str) -> bool:
        """Write one ``approval_decision`` frame to the runner's stdin.

        Returns whether the write reached the pipe. It used to swallow the
        failure and return ``None``, which is fine for the WebSocket caller
        (the gate's own timeout is the backstop) but leaves an HTTP answer
        route unable to tell a delivered decision from a lost one — so the
        outcome is propagated and the callers decide what to do with it
        (spec Decision 3).
        """
        payload = json.dumps({"type": "approval_decision", "request_id": request_id, "decision": decision}) + "\n"

        async def _write() -> None:
            async with live._stdin_lock:
                live.handle.stdin.write(payload.encode("utf-8"))
                await live.handle.stdin.drain()

        try:
            await asyncio.wait_for(_write(), timeout=_STDIN_DELIVERY_TIMEOUT_S)
        except Exception:
            # Same posture as the cross-gateway forward: a sandbox that died
            # or was paused between rendering the card and the click must cost
            # the answer, not the caller's chat window. The gate's own timeout
            # resolves the pending request either way.
            logger.warning(
                "approval decision for %s could not be written to the sandbox; "
                "the pending request will fall through to the gate's own timeout",
                live.chat_id,
                exc_info=True,
            )
            return False
        live.last_activity = datetime.now(UTC)
        return True
```

Replace the tail of `_deliver_local_question` the same way — change the signature to `-> bool`, wrap the write in the identical `_write()` + `asyncio.wait_for(..., timeout=_STDIN_DELIVERY_TIMEOUT_S)` shape, `return False` in the `except`, and `return True` after `live.last_activity = datetime.now(UTC)`. Keep its `unattended`/`dismissed`/`answers` frame construction exactly as it is.

- [ ] **Step 5: Return `Delivery` from the two public methods**

In `deliver_approval_decision`, change the signature to `-> Delivery` and replace everything from `live = self._live.get(chat_id)` onward:

```python
        live = self._live.get(chat_id)
        if live is not None and live.handle is not None:
            # Ask the handle first, when it can answer: the engine provider
            # drops an id it no longer holds (a duplicate, or a card this turn
            # never raised) without posting anything upstream, so writing to
            # stdin and reporting `accepted_local` would be a lie the route
            # then repeats to its caller (spec Decision 5). The native runner
            # handle has no such method, and there a duplicate is a harmless
            # no-op at the gate — its `delivered: true` is honest.
            knows = getattr(live.handle, "knows_approval", None)
            if knows is not None and not knows(request_id):
                return Delivery(DeliveryOutcome.FAILED, "unknown_request")
            ok = await self._deliver_local_approval(live, request_id, decision)
            return Delivery(DeliveryOutcome.ACCEPTED_LOCAL if ok else DeliveryOutcome.FAILED)
        # No local runner. Forward over the inbound control stream ONLY if
        # another gateway positively owns the session (mirror the kill/cancel
        # + send_user_message owner check). Otherwise the session is dead or
        # finished and its pending approval died with it — drop with a log
        # rather than writing a junk queue entry that, if coordination is
        # down, would raise out and knock the caller's WS offline (review
        # finding on #1145).
        try:
            owner = await asyncio.to_thread(routing.owner_of, chat_id)
        except Exception:
            owner = None
        if owner is not None and owner != routing.this_gateway_id():
            try:
                await inbound.publish_control(
                    chat_id,
                    "approval",
                    extra={"request_id": request_id, "decision": decision, "sender": sender_email or ""},
                )
            except inbound.InboundPublishFailed:
                logger.warning(
                    "cross-gateway approval decision for %s could not be published (owner %s); "
                    "the pending request will fall through to the gate's own timeout",
                    chat_id,
                    owner,
                )
                return Delivery(DeliveryOutcome.FAILED)
            return Delivery(DeliveryOutcome.PUBLISHED)
        logger.info(
            "approval decision for %s dropped — no live runner and no other gateway owns it",
            chat_id,
        )
        return Delivery(DeliveryOutcome.NO_DESTINATION)
```

Apply the identical shape to `deliver_question_answer` (signature `-> Delivery`; local branch returns `ACCEPTED_LOCAL`/`FAILED` off `_deliver_local_question`'s bool; publish branch returns `PUBLISHED`/`FAILED`; the tail returns `NO_DESTINATION`). `deliver_question_answer` gets NO `knows_*` probe — the engine's question path already claims membership in `_resolve_question` and a question id sent to the approvals route is simply unknown there.

Update `deliver_approval_decision`'s and `deliver_question_answer`'s docstrings to state the return value and that it is acceptance, never application.

`_resolve_if_unattended` calls both local helpers and ignores their bool — leave it exactly as it is.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_chat_manager.py tests/test_chat_ws.py -q`
Expected: PASS (the WS handlers in `app/api/chat.py` ignore the return value, so they need no change).

- [ ] **Step 7: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add app/chat/manager.py tests/test_chat_manager.py
git commit -m "feat(chat): approval and answer delivery reports what it observed, bounded on stdin"
```

---

### Task 5: The two answer routes — auth, audit, posture, docs, snapshot, exemptions

**Files:**
- Modify: `app/api/agent_sessions.py` — two new body models next to `SendSessionMessageBody` (`:109-137`), two routes after `post_session_message` (`:358`)
- Modify: `src/audit_events.py:474-485` (the `agent.session.*` block — append two entries)
- Modify: `src/audit_posture.py:331-335` (the `app.api.agent_sessions` block — append two entries)
- Modify: `tests/test_documentation_api_triple_surface.py:1093-1098` (two `_EXEMPT` rows) and `:619-630` (`_AGENT_ARTIFACTS_REASON`'s "no CLI caller" claim)
- Modify: `docs/api-reference.md:4414-4442` (the agent-session + artifacts sections and their inventory lists)
- Modify: `tests/snapshots/openapi.json` (regenerated)
- Test: `tests/test_agent_sessions_api.py`

**Interfaces:**
- Consumes: `Delivery`, `DeliveryOutcome` from Task 4.
- Produces:
  - `POST /api/v1/sessions/{session_id}/approvals/{request_id}` body `{"decision": "allow"|"allow_session"|"deny"}` → `202 {"delivered": bool, "outcome": str, "reason"?: str}`
  - `POST /api/v1/sessions/{session_id}/questions/{request_id}` body exactly one of `{"answers": {...}}` / `{"dismissed": true}` → same response shape
  - Audit actions `agent.session.approval`, `agent.session.question`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_sessions_api.py`:

```python
# ---------------------------------------------------------------------------
# POST /api/v1/sessions/{id}/approvals/{request_id}
# POST /api/v1/sessions/{id}/questions/{request_id}
# ---------------------------------------------------------------------------


class _AnsweringManager(FakeManager):
    """Records answer routing and replays a scripted `Delivery`."""

    def __init__(self, delivery=None):
        super().__init__()
        from app.chat.manager import Delivery, DeliveryOutcome

        self.delivery = delivery if delivery is not None else Delivery(DeliveryOutcome.ACCEPTED_LOCAL)
        self.approvals: list[tuple] = []
        self.questions: list[tuple] = []

    async def deliver_approval_decision(self, chat_id, request_id, decision, *, sender_email=None):
        self.approvals.append((chat_id, request_id, decision, sender_email))
        return self.delivery

    async def deliver_question_answer(self, chat_id, request_id, *, answers=None, dismissed=False, sender_email=None):
        self.questions.append((chat_id, request_id, answers, dismissed, sender_email))
        return self.delivery


def test_approval_route_returns_202_with_outcome_and_threads_the_sender(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/appr-1",
        json={"decision": "allow_session"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json() == {"delivered": True, "outcome": "accepted_local"}
    assert manager.approvals == [(session_id, "appr-1", "allow_session", "owner@test.com")]


@pytest.mark.parametrize(
    "outcome_name,delivered",
    [("ACCEPTED_LOCAL", True), ("PUBLISHED", True), ("NO_DESTINATION", False), ("FAILED", False)],
)
def test_approval_route_reports_every_outcome(env, monkeypatch, outcome_name, delivered):
    from app.chat.manager import Delivery, DeliveryOutcome

    session_id = _create_session(env, monkeypatch)
    outcome = getattr(DeliveryOutcome, outcome_name)
    _patch_manager(monkeypatch, _AnsweringManager(Delivery(outcome)))

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/appr-1",
        json={"decision": "deny"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json() == {"delivered": delivered, "outcome": outcome.value}


def test_approval_route_surfaces_unknown_request_reason(env, monkeypatch):
    """A duplicate (or a question id sent here) is dropped by the engine
    handle; the route reports the drop rather than a hollow `delivered`."""
    from app.chat.manager import Delivery, DeliveryOutcome

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager(Delivery(DeliveryOutcome.FAILED, "unknown_request")))

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/ques-1",
        json={"decision": "allow"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json() == {"delivered": False, "outcome": "failed", "reason": "unknown_request"}


def test_approval_route_rejects_an_unknown_decision(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    for payload in ({"decision": "maybe"}, {"decision": ""}, {}):
        r = env["client"].post(
            f"/api/v1/sessions/{session_id}/approvals/appr-1",
            json=payload,
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == 400, payload
        assert r.json()["detail"]["code"] == "invalid_decision"


def test_approval_route_never_returns_409_for_a_second_answer(env, monkeypatch):
    """No 409: the manager cannot prove a runner is still parked, so the route
    reports what it observed and answers 202 both times (spec Decision 4)."""
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)
    for _ in range(2):
        r = env["client"].post(
            f"/api/v1/sessions/{session_id}/approvals/appr-1",
            json={"decision": "allow"},
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == 202
    assert len(manager.approvals) == 2


def test_question_route_accepts_answers(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json={"answers": {"Which environment?": "staging"}},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert r.json()["delivered"] is True
    assert manager.questions == [
        (session_id, "ques-1", {"Which environment?": "staging"}, False, "owner@test.com")
    ]


def test_question_route_accepts_a_dismissal(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    manager = _AnsweringManager()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json={"dismissed": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202
    assert manager.questions == [(session_id, "ques-1", None, True, "owner@test.com")]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"answers": {"q": "a"}, "dismissed": True},
        {"dismissed": False},
    ],
)
def test_question_route_requires_exactly_one_of_answers_or_dismissed(env, monkeypatch, payload):
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json=payload,
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 400, payload
    assert r.json()["detail"]["code"] == "invalid_answer"


def test_answer_routes_are_404_for_an_unknown_session(env, monkeypatch):
    _patch_manager(monkeypatch, _AnsweringManager())
    for path, payload in (
        ("/api/v1/sessions/nope/approvals/a1", {"decision": "allow"}),
        ("/api/v1/sessions/nope/questions/q1", {"dismissed": True}),
    ):
        r = env["client"].post(path, json=payload, headers=_auth(env["owner_token"]))
        assert r.status_code == 404
        assert r.json()["detail"]["code"] == "session_not_found"


def test_answer_routes_are_404_cross_owner(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/a1",
        json={"decision": "allow"},
        headers=_auth(env["other_token"]),
    )
    assert r.status_code == 404


def test_answer_routes_are_403_when_the_chat_grant_was_revoked(env, monkeypatch):
    """`require_session_principal` re-checks the CHAT grant on every call —
    a session outlives the grant that let its owner create it. Same revoke
    mechanics as `test_post_message_revoked_chat_grant_returns_403` above."""
    from src.repositories import resource_grants_repo

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    resource_grants_repo().delete_by_resource("chat", "chat")

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/approvals/a1",
        json={"decision": "allow"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "chat_access_denied"


def test_answer_routes_audit_without_the_answer_text(env, monkeypatch):
    from src.audit_events import is_cataloged

    assert is_cataloged("agent.session.approval")
    assert is_cataloged("agent.session.question")

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, _AnsweringManager())
    env["client"].post(
        f"/api/v1/sessions/{session_id}/questions/ques-1",
        json={"answers": {"Which environment?": "staging"}},
        headers=_auth(env["owner_token"]),
    )

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="agent.session.question", limit=50)
    assert rows, "the answer route wrote no audit row"
    blob = json.dumps(rows[0], default=str)
    assert "ques-1" in blob
    assert "staging" not in blob, "the answer text must never reach the audit log"
```

Add `import json` to the test module's imports if it is not already there.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -q`
Expected: FAIL — `404` from FastAPI for both unregistered routes; `is_cataloged` returns `False`.

- [ ] **Step 3: Add the request models and routes**

In `app/api/agent_sessions.py`, after `SendSessionMessageBody`:

```python
class ApprovalDecisionBody(BaseModel):
    """`POST /api/v1/sessions/{id}/approvals/{request_id}`.

    `decision` is deliberately an unvalidated `Optional[str]` here rather
    than an enum: an unknown value and a missing one are the SAME caller
    mistake, and the route answers both with one `400 invalid_decision`
    instead of splitting them across `400` and pydantic's `422`.
    """

    decision: Optional[str] = None


class QuestionAnswerBody(BaseModel):
    """`POST /api/v1/sessions/{id}/questions/{request_id}` — exactly one of
    `answers` or `dismissed: true`; both or neither is `400 invalid_answer`.

    `answers` is not bounded here: `ChatManager._harden_question_answers`
    already coerces it to at most 8 str→str pairs (key ≤ 2000, value ≤ 4000)
    before anything reaches the sandbox's stdin, and the runner's QuestionGate
    revalidates with the same rules. Re-implementing the caps at the edge
    would be a second copy free to drift from the one that actually gates the
    write.
    """

    answers: Optional[Dict[str, Any]] = None
    dismissed: Optional[bool] = None
```

Then, after `post_session_message`:

```python
def _answer_response(result: Any) -> dict:
    """The `202` body both answer routes return.

    `delivered` is ACCEPTANCE — "the runner's stdin or the control stream took
    it" — never "the decision was applied": the manager cannot prove a runner
    is still parked on that request (spec Decision 4). `reason` appears only
    when the outcome carries one (`unknown_request`).
    """
    body = {"delivered": result.delivered, "outcome": result.outcome.value}
    if result.reason is not None:
        body["reason"] = result.reason
    return body


@router.post("/sessions/{session_id}/approvals/{request_id}", status_code=202)
async def answer_session_approval(
    session_id: str,
    request_id: str,
    body: ApprovalDecisionBody,
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> dict:
    """Answer one pending approval card raised during an interactive turn.

    `request_id` is the card's OWN opaque id (the native runner's `appr-…` or
    the engine's toolCallId), never the SSE envelope's `id:` line. Auth is the
    same `require_session_principal` every `/api/v1/sessions/{id}/*` route
    uses, and it re-checks the CHAT grant on every call. No `409`: a second
    answer for a native id is a no-op at the gate (the future is gone) and
    still reports `delivered: true`; an engine id the handle no longer holds
    reports `outcome: "failed", reason: "unknown_request"`.
    """
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})
    decision = body.decision
    if decision not in ("allow", "allow_session", "deny"):
        raise HTTPException(status_code=400, detail={"code": "invalid_decision"})
    try:
        result = await manager.deliver_approval_decision(
            session_id, request_id, decision, sender_email=principal.user["email"]
        )
    except SessionNotFound:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"}) from None
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.approval",
        resource=f"session:{session_id}",
        params={"request_id": request_id, "decision": decision, "outcome": result.outcome.value},
    )
    return _answer_response(result)


@router.post("/sessions/{session_id}/questions/{request_id}", status_code=202)
async def answer_session_question(
    session_id: str,
    request_id: str,
    body: QuestionAnswerBody,
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> dict:
    """Answer (or dismiss) one pending AskUserQuestion card.

    Answers are keyed by the QUESTION TEXT, exactly as the web composer sends
    them (`app/web/static/js/chat.js::renderQuestionRequest`), and a
    multi-select answer is the chosen labels joined with `", "`. The manager
    hardens the dict before it reaches the sandbox; anything unusable becomes
    a dismissal there rather than an error here.
    """
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})
    wants_dismiss = body.dismissed is True
    has_answers = body.answers is not None
    if wants_dismiss == has_answers:
        raise HTTPException(status_code=400, detail={"code": "invalid_answer"})
    try:
        result = await manager.deliver_question_answer(
            session_id,
            request_id,
            answers=body.answers if has_answers else None,
            dismissed=wants_dismiss,
            sender_email=principal.user["email"],
        )
    except SessionNotFound:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"}) from None
    log_safe(
        user_id=principal.user["id"],
        action="agent.session.question",
        resource=f"session:{session_id}",
        # The answer TEXT is never audited — an "Other" answer is free text the
        # user typed. `request_id` ties the row to the question if needed.
        params={"request_id": request_id, "dismissed": wants_dismiss, "outcome": result.outcome.value},
    )
    return _answer_response(result)
```

- [ ] **Step 4: Register the audit actions and postures**

In `src/audit_events.py`, append to the `agent.session.*` block (`:485`):

```python
    "agent.session.approval": AuditEvent(
        "agent.session.approval", "mutation", "An approval card on an agent-API session was answered."
    ),
    "agent.session.question": AuditEvent(
        "agent.session.question", "mutation", "A question card on an agent-API session was answered or dismissed."
    ),
```

In `src/audit_posture.py`, append to the `app.api.agent_sessions` block (`:335`):

```python
    "POST /api/v1/sessions/{session_id}/approvals/{request_id}": "agent.session.approval",
    "POST /api/v1/sessions/{session_id}/questions/{request_id}": "agent.session.question",
```

- [ ] **Step 5: Add the triple-surface exemptions and correct the artifact reason**

In `tests/test_documentation_api_triple_surface.py`, add two reason constants next to `_AGENT_ARTIFACTS_REASON`:

```python
_AGENT_APPROVAL_REASON = (
    "answering a pending approval card raised inside an agent-API session's "
    "own in-flight turn (AG-UI approvals spec, 2026-09-15). A HUMAN "
    "AUTHORIZATION channel, not a discrete query or action: the route exists "
    "only for the seconds a specific `request_id` is parked on the SSE stream "
    "a caller is already holding open, and `agnes chat` drives it from inside "
    "that same stream (REPL card prompt, `--jsonl` `approve` op) rather than "
    "as a standalone subcommand — the same shape _AGENT_SESSION_REASON "
    "already exempts for its `/messages` sibling. No MCP analogue, "
    "permanently: an agent tool call that could approve its own gated tool "
    "call is authority widening of exactly the kind _AGENT_TOKENS_REASON and "
    "_AGENT_SCOPE_REASON exempt."
)
_AGENT_QUESTION_REASON = (
    "answering a pending AskUserQuestion card on an agent-API session "
    "(AG-UI approvals spec, 2026-09-15). A CLIENT INTERACTION channel, same "
    "shape as _AGENT_APPROVAL_REASON above: valid only while a specific "
    "`request_id` is parked on an open SSE stream, driven from inside that "
    "stream by `agnes chat` (REPL card prompt, `--jsonl` `answer` op), never "
    "as a standalone subcommand. No MCP analogue: an agent answering the "
    "question it just asked a human is not an interaction, it is the absence "
    "of one."
)
```

and register them in `_EXEMPT` next to the other session rows:

```python
    "/api/v1/sessions/{session_id}/approvals/{request_id}": _AGENT_APPROVAL_REASON,
    "/api/v1/sessions/{session_id}/questions/{request_id}": _AGENT_QUESTION_REASON,
```

Then correct `_AGENT_ARTIFACTS_REASON`'s final claim — a CLI caller now exists (spec Decision 13). Replace its last sentence ("No CLI subcommand: … this route genuinely has no CLI caller.") with:

```python
    "The LIST route does have a CLI caller since the AG-UI approvals spec "
    "(2026-09-15): `agnes chat --jsonl`'s `artifacts` op GETs it after "
    "`TURN_END` so a client can discover what the turn produced. It is still "
    "not `_COHORT`-eligible — like its `/messages` sibling it is one leg of a "
    "single long-lived session flow rather than a discrete subcommand, and "
    "there is still no MCP analogue, which `_COHORT` requires as well. The "
    "DOWNLOAD route remains CLI-unreached and MCP-ineligible on its own "
    "terms: a binary byte-stream response is not a JSON-shaped tool result, "
    "mirroring the existing `/api/knowledge/artifacts/{corpus_id}/download` "
    "exemption."
```

- [ ] **Step 6: Document both routes and regenerate the snapshot**

In `docs/api-reference.md`, in the section at `:4414`, after the `POST /api/v1/sessions/{id}/messages` paragraph, add:

```markdown
The `messages` body also takes `interactive?: bool` (default `false`). With `interactive: true` this request's sink advertises that it can answer a card, so an approval or an AskUserQuestion raised mid-turn reaches the stream as an `APPROVAL_REQUEST`/`QUESTION_REQUEST` event instead of being auto-resolved as `unattended`. Attendance is re-derived from the attached sinks on every read and is never latched: if the client disconnects while a card is pending, the card resolves immediately as `unattended` (a deny) — there is no grace period, and the client should resend the prompt.

Event vocabulary on this stream:

| event | payload | terminal |
|---|---|---|
| `RUN_STARTED` | — | no |
| `TEXT_MESSAGE_CONTENT` | `delta` | no |
| `TEXT_MESSAGE_END` | `content` | no |
| `TOOL_CALL_START` | `name`, `args` | no |
| `TOOL_CALL_END` | `result` | no |
| `APPROVAL_REQUEST` | `request_id`, `tool`, `command`, `reason`, `timeout_seconds` | no |
| `APPROVAL_RESOLVED` | `request_id`, `decision` (`allow`\|`allow_session`\|`deny`\|`timeout`\|`cancelled`\|`unattended`), `reason?`, `remembered?` | no |
| `QUESTION_REQUEST` | `request_id`, `questions[]`, `timeout_seconds` | no |
| `QUESTION_RESOLVED` | `request_id`, `decision` (`answered`\|`dismissed`\|`timeout`\|`cancelled`\|`unattended`), `answers?`, `reason?` | no |
| `CONFIRMATION_REQUIRED` | `reason` (`tool_call_budget`), `budget` (int) | no — the run's own `RUN_FINISHED` follows |
| `RUN_FINISHED` | — | yes |
| `RUN_ERROR` | `message`, `code?` | yes |

`request_id` is opaque (`appr-…`/`ques-…` from the native runner, or the engine's toolCallId) — use it, never the SSE envelope's `id:` line, which is the per-session frame sequence. Every terminal event retires all outstanding cards on the client. `RUN_ERROR.code` is **informational and unstable**: it is the frame's `code` when that is a non-empty string, else its `kind`, else absent; internal categories (`idle_timeout`, `lease_lost`, `stream_overflow`, `engine_approval_failed`, …) are forwarded unmapped, clients must tolerate unknown values and must never infer execution state from one.

While the response is open the server emits an SSE comment line `: keepalive` every 15 s of silence — transport liveness only (proxies, the CLI's 320 s read timeout); it never counts as runner progress. A turn with a card pending gets its idle allowance stretched to that card's `timeout_seconds` plus a 30 s grace, never shortened below the default idle window.

`POST /api/v1/sessions/{id}/approvals/{request_id}` — `{decision: "allow"|"allow_session"|"deny"}` → `202 {delivered: bool, outcome: "accepted_local"|"published"|"no_destination"|"failed", reason?: "unknown_request"}`. `400 invalid_decision` for anything else, `404 session_not_found`, `403 chat_access_denied`. **`delivered` is acceptance, not application** — it means the decision reached the runner's stdin or the cross-gateway control stream, never that a runner was still parked on that request or acted on it. There is deliberately no `409`: a second answer for a native card is a harmless no-op at the gate and still reports `delivered: true`; a second answer for an engine card (or a question id sent to this route) is dropped and reports `failed`/`unknown_request`.

`POST /api/v1/sessions/{id}/questions/{request_id}` — body is exactly one of `{answers: {"<question text>": "<label or free text>"}}` or `{dismissed: true}`; both or neither is `400 invalid_answer`. Same `202` shape, same auth, same idempotency posture. Answers are keyed by the question text and a multi-select answer is the chosen option labels joined with `", "` — the same serialization the web composer sends. The server hardens the dict (at most 8 pairs, key ≤ 2000 chars, value ≤ 4000) before it reaches the sandbox; a payload with nothing usable left becomes a dismissal.
```

Add both paths to that section's inventory list (`:4429-4431`):

```markdown
- /api/v1/sessions/{session_id}/approvals/{request_id}
- /api/v1/sessions/{session_id}/questions/{request_id}
```

Then regenerate the OpenAPI snapshot:

```bash
make update-openapi-snapshot
```

- [ ] **Step 7: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py -q`
Expected: PASS.

- [ ] **Step 8: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add app/api/agent_sessions.py src/audit_events.py src/audit_posture.py docs/api-reference.md tests/snapshots/openapi.json tests/test_agent_sessions_api.py tests/test_documentation_api_triple_surface.py
git commit -m "feat(api): answer routes for approvals and questions on an agent session"
```

---

### Task 6: Turn-lease renewal in the SSE generator

**Files:**
- Modify: `app/api/agent_sessions.py:87-99` (constants), `:255-292` (`_event_stream`)
- Test: `tests/test_agent_sessions_api.py`

**Background — the primitive exists.** `CoordinationBackend.lease_renew(name, holder_id, *, ttl_s) -> bool`
is declared abstract in `app/coordination/base.py:98-106` and implemented by both the memory
(`app/coordination/memory.py:102`) and Redis (`app/coordination/redis_backend.py:133`) backends —
"atomically extend iff `holder_id` is still the current holder", returning `False` when it is not.
The spec's fallback ("re-acquire-if-held … the plan checks `coordination()`'s API", Decision 6) is
therefore NOT needed. Every lease call is synchronous and the Redis one does network I/O, so it runs
through `asyncio.to_thread` — the pattern `app/coordination/leases.py:182` already uses. It raises
`CoordinationUnavailable` on a transport failure, which is treated as a failed renewal.

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `_TURN_LOCK_RENEW_S = 60`; `async _renew_turn_lease(lock_key: str, lock_holder: str) -> bool`; `_event_stream` now drives a tick loop holding ONE pending `aiter.__anext__()` task across ticks.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_sessions_api.py`:

```python
def test_a_long_interactive_turn_renews_its_lease_and_still_blocks_a_competitor(env, monkeypatch):
    """The 600 s TTL is wall-clock and was never renewed, while the runner's
    idle watchdog PAUSES during a human-input gate — so an interactive turn
    can legitimately outlive it and a competing POST would be admitted onto
    the same runner (spec Decision 6)."""
    import app.api.agent_sessions as agent_sessions

    renewals: list[tuple[str, str]] = []
    real_renew = agent_sessions._renew_turn_lease

    async def _recording_renew(lock_key, lock_holder):
        renewals.append((lock_key, lock_holder))
        return await real_renew(lock_key, lock_holder)

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _recording_renew)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)  # renew on every tick
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.3)

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager(stall_after_ready=True)
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert renewals, "the turn lease was never renewed"
    assert all(k == f"agent-session-turn:{session_id}" for k, _ in renewals)
    # One holder for the whole turn — a renewal under a fresh holder id would
    # be an acquire race, not a renewal.
    assert len({h for _, h in renewals}) == 1


def test_a_lost_lease_ends_the_stream_with_lease_lost(env, monkeypatch):
    import app.api.agent_sessions as agent_sessions

    async def _always_lost(lock_key, lock_holder):
        return False

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _always_lost)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.0)
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 30.0)

    session_id = _create_session(env, monkeypatch)
    manager = FakeManager(stall_after_ready=True)
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert "event: RUN_ERROR" in r.text
    assert '"code": "lease_lost"' in r.text
    assert manager.detached == [session_id], "the sink must still be detached on the way out"


def test_a_competing_post_during_an_in_flight_turn_is_409(env, monkeypatch):
    """The lock is held for the whole streamed turn, renewed or not."""
    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, FakeManager())

    from app.coordination.factory import coordination

    lock_key = f"agent-session-turn:{session_id}"
    assert coordination().lease_acquire(lock_key, "the-in-flight-turn", ttl_s=600)
    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "turn_in_flight"
    coordination().lease_release(lock_key, "the-in-flight-turn")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -k "lease or competing" -q`
Expected: FAIL — `AttributeError: module 'app.api.agent_sessions' has no attribute '_renew_turn_lease'`.

- [ ] **Step 3: Add the constants and the renewal helper**

In `app/api/agent_sessions.py`, after `_IDLE_TIMEOUT_S` (`:99`):

```python
#: How often the in-flight turn's lease is renewed while the SSE response is
#: open. `_TURN_LOCK_TTL_S` is wall-clock and was never renewed, while the
#: runner's idle watchdog PAUSES during a human-input gate — so an interactive
#: turn can legitimately outlive the TTL and a competing POST would then be
#: admitted onto the same runner. Well under the TTL so a couple of missed
#: ticks (a slow event loop, a coordination blip) do not lose the lease
#: (spec Decision 6).
_TURN_LOCK_RENEW_S = 60

#: How often `_event_stream` wakes while waiting for a frame — the upper bound
#: on how long a renewal or an idle check can be late, and (from Task 7) the
#: cadence of the `: keepalive` comment. The wait is never longer than the
#: remaining idle allowance either, so a short `_IDLE_TIMEOUT_S` (tests) still
#: times out promptly.
_SSE_HEARTBEAT_S = 15.0


async def _renew_turn_lease(lock_key: str, lock_holder: str) -> bool:
    """Extend this turn's lease, iff we still hold it.

    `lease_renew` is declared on `CoordinationBackend` and implemented by both
    backends, so no re-acquire fallback is needed. Off the event loop
    (`asyncio.to_thread`) because the Redis backend does network I/O
    synchronously — the same treatment `app/coordination/leases.py` gives it.
    A `CoordinationUnavailable` (or anything else) counts as a failed renewal:
    a lease we cannot prove we hold is one we must stop acting on.
    """
    try:
        return await asyncio.to_thread(coordination().lease_renew, lock_key, lock_holder, ttl_s=_TURN_LOCK_TTL_S)
    except Exception:
        logger.warning("agent-session turn lease renewal failed for %s", lock_key, exc_info=True)
        return False
```

- [ ] **Step 4: Rewrite `_event_stream`'s drain loop as a tick loop**

Replace the body of `_event_stream` in `app/api/agent_sessions.py`:

```python
async def _event_stream(
    manager: Any,
    session_id: str,
    sink: StreamingSink,
    lock_key: str,
    lock_holder: str,
) -> AsyncIterator[bytes]:
    """SSE body generator: drain `sink`, mapping each frame to an AG-UI
    event, until a terminal event or an idle timeout. Always detaches the
    sink and releases the turn lock on the way out — success, error, or a
    client disconnect (Starlette cancels this generator's task when the
    connection drops, which surfaces here as `GeneratorExit`/cancellation
    at whichever `await` is in flight; the `finally` still runs).

    ONE pending `aiter.__anext__()` task is kept across ticks and awaited with
    `asyncio.wait` (which leaves an unfinished task alone) rather than
    `asyncio.wait_for` (which CANCELS it on timeout). An unshielded
    `__anext__` cancelled mid-wait closes the async generator underneath it,
    which would end the stream every time a tick fired with no frame in hand.
    """
    aiter = sink.__aiter__()
    loop = asyncio.get_running_loop()
    pending: asyncio.Task | None = None
    last_frame_at = loop.time()
    last_renew_at = loop.time()
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(aiter.__anext__())
            now = loop.time()
            wait_s = min(_SSE_HEARTBEAT_S, max(0.0, last_frame_at + _IDLE_TIMEOUT_S - now))
            done, _ = await asyncio.wait({pending}, timeout=wait_s)
            now = loop.time()
            if not done:
                if now - last_renew_at >= _TURN_LOCK_RENEW_S:
                    last_renew_at = now
                    if not await _renew_turn_lease(lock_key, lock_holder):
                        yield sse_bytes(
                            {"type": "RUN_ERROR", "message": "turn lease lost", "code": "lease_lost"},
                            None,
                        )
                        break
                if now - last_frame_at >= _IDLE_TIMEOUT_S:
                    yield sse_bytes(
                        {"type": "RUN_ERROR", "message": "stream idle timeout", "code": "idle_timeout"},
                        None,
                    )
                    break
                continue
            task, pending = pending, None
            try:
                frame = task.result()
            except StopAsyncIteration:
                break
            last_frame_at = now
            event = frame_to_agui(frame)
            if event is None:
                continue
            yield sse_bytes(event, frame.get("id"))
            if event["type"] in SSE_TERMINAL_TYPES:
                break
    finally:
        if pending is not None:
            pending.cancel()
        try:
            await manager.detach_sink(session_id, sink)
        finally:
            coordination().lease_release(lock_key, lock_holder)
```

Note: releasing a lease already lost is a no-op — `lease_release` is holder-checked — so the `lease_lost` exit path needs no special casing.

Add a paragraph to the module docstring's "Concurrency" note (`app/api/agent_sessions.py:43-47`):

```
The lease is RENEWED every `_TURN_LOCK_RENEW_S` while the response is open,
because the TTL is wall-clock and the runner's idle watchdog pauses during a
human-input gate — an interactive turn can legitimately outlive `_TURN_LOCK_
TTL_S`. A failed renewal ends the stream with `RUN_ERROR{code: "lease_lost"}`
rather than streaming on without the exclusivity the lock represents.
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py tests/test_agent_sse_contract.py -q`
Expected: PASS, including the pre-existing `test_post_message_idle_timeout_emits_run_error_and_releases_lock` (its `_IDLE_TIMEOUT_S = 0.05` monkeypatch bounds `wait_s`, so it still times out in well under a second).

- [ ] **Step 6: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/api/agent_sessions.py tests/test_agent_sessions_api.py
git commit -m "fix(api): renew the agent-session turn lease while the SSE response is open"
```

---

### Task 7: Heartbeats and the pending-card idle allowance

**Files:**
- Modify: `app/api/agent_sessions.py` — `_SSE_HEARTBEAT_S`/`_HITL_GRACE_S` constants, `_idle_allowance`, `_track_pending_request`, the tick branch of `_event_stream`
- Test: `tests/test_agent_sessions_api.py`

**Interfaces:**
- Consumes: the tick loop from Task 6 (`_SSE_HEARTBEAT_S`, `pending`, `last_frame_at`); the `APPROVAL_REQUEST`/`QUESTION_REQUEST`/`*_RESOLVED` events from Task 1.
- Produces: `_HITL_GRACE_S = 30.0` (`_SSE_HEARTBEAT_S` already exists from Task 6 — the tick IS the heartbeat cadence), `_idle_allowance(deadlines: dict[str, float], now: float) -> float`, `_track_pending_request(deadlines: dict[str, float], event: dict, now: float) -> None`, and the SSE comment line `b": keepalive\n\n"`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_sessions_api.py`:

```python
def test_the_stream_emits_keepalive_comments_while_waiting(env, monkeypatch):
    """A 320 s CLI read timeout and any proxy in between need bytes on the
    wire. A comment line is transport liveness only — it is NEVER runner
    progress, so it does not reset the idle allowance (spec Decision 7)."""
    import app.api.agent_sessions as agent_sessions

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.3)

    session_id = _create_session(env, monkeypatch)
    _patch_manager(monkeypatch, FakeManager(stall_after_ready=True))

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi"},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert r.text.count(": keepalive") >= 2
    # Heartbeats did NOT keep the stalled turn alive forever.
    assert '"code": "idle_timeout"' in r.text


def test_the_cli_sse_parser_ignores_keepalive_comments(env, monkeypatch):
    """The comment must be invisible to `cli/client.py::api_post_sse`, which
    only folds `data:` lines into a record and dispatches on the blank line."""
    import httpx

    import cli.client as client_mod

    body = b": keepalive\n\nid: s1:1\nevent: RUN_STARTED\ndata: {\"type\": \"RUN_STARTED\"}\n\n: keepalive\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(
        client_mod,
        "get_client",
        lambda timeout=30.0: httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test"),
    )
    events = list(client_mod.api_post_sse("/x", json={}, with_ids=True))
    assert events == [{"id": "s1:1", "event": {"type": "RUN_STARTED"}}]


def test_a_pending_card_stretches_the_idle_allowance(env, monkeypatch):
    """A card's own `timeout_seconds` can exceed the idle window, and a turn
    waiting on a human is not a wedged turn. The allowance becomes the LATEST
    pending deadline and is never shortened below `_IDLE_TIMEOUT_S` — two
    overlapping cards keep the later one's deadline (spec Decision 7)."""
    import app.api.agent_sessions as agent_sessions

    now = 1000.0
    deadlines: dict[str, float] = {}
    for event in (
        {"type": "APPROVAL_REQUEST", "request_id": "a1", "timeout_seconds": 120},
        {"type": "QUESTION_REQUEST", "request_id": "q1", "timeout_seconds": 600},
    ):
        agent_sessions._track_pending_request(deadlines, event, now)
    assert set(deadlines) == {"a1", "q1"}
    # 600 + 30 grace, measured from `now`.
    assert agent_sessions._idle_allowance(deadlines, now) == pytest.approx(630.0)

    # Retiring the long one falls back to the short one — still above the
    # default floor only if it exceeds it, which 150 s does not.
    agent_sessions._track_pending_request(deadlines, {"type": "QUESTION_RESOLVED", "request_id": "q1"}, now)
    assert agent_sessions._idle_allowance(deadlines, now) == agent_sessions._IDLE_TIMEOUT_S

    agent_sessions._track_pending_request(deadlines, {"type": "APPROVAL_RESOLVED", "request_id": "a1"}, now)
    assert deadlines == {}
    assert agent_sessions._idle_allowance(deadlines, now) == agent_sessions._IDLE_TIMEOUT_S


def test_the_allowance_is_never_shortened_below_the_default(env, monkeypatch):
    import app.api.agent_sessions as agent_sessions

    deadlines = {"a1": 1000.0}  # already in the past relative to `now`
    assert agent_sessions._idle_allowance(deadlines, 5000.0) == agent_sessions._IDLE_TIMEOUT_S


def test_a_card_with_no_timeout_seconds_uses_the_default_window(env, monkeypatch):
    import app.api.agent_sessions as agent_sessions

    deadlines: dict[str, float] = {}
    agent_sessions._track_pending_request(deadlines, {"type": "APPROVAL_REQUEST", "request_id": "a1"}, 0.0)
    assert deadlines["a1"] == pytest.approx(agent_sessions._IDLE_TIMEOUT_S + agent_sessions._HITL_GRACE_S)


def test_a_stalled_turn_with_a_pending_card_still_times_out_eventually(env, monkeypatch):
    """Bounded lateness, not unbounded patience: `timeout_seconds + 30`."""
    import app.api.agent_sessions as agent_sessions

    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(agent_sessions, "_HITL_GRACE_S", 0.05)

    class _CardThenSilence(FakeManager):
        async def attach(self, chat_id, sink, is_primary: bool = True) -> None:
            self.attached.append(chat_id)
            await sink.send_json({"type": "ready", "id": f"{chat_id}:1", "seq": 1})
            await sink.send_json(
                {
                    "type": "approval_request",
                    "request_id": "appr-1",
                    "tool": "Bash",
                    "command": "ls",
                    "reason": "r",
                    "timeout_seconds": 0.2,
                    "id": f"{chat_id}:2",
                    "seq": 2,
                }
            )

    session_id = _create_session(env, monkeypatch)
    manager = _CardThenSilence()
    _patch_manager(monkeypatch, manager)

    r = env["client"].post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": "hi", "interactive": True},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert "event: APPROVAL_REQUEST" in r.text
    assert '"code": "idle_timeout"' in r.text
    assert manager.detached == [session_id]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py -k "keepalive or allowance or pending_card or card_with_no" -q`
Expected: FAIL — `_SSE_HEARTBEAT_S`, `_idle_allowance` and `_track_pending_request` do not exist.

- [ ] **Step 3: Add the constants and the two pure helpers**

In `app/api/agent_sessions.py`, replace `_SSE_HEARTBEAT_S`'s Task-6 comment with the full one below (the constant itself keeps its name and value) and add `_HITL_GRACE_S`:

```python
#: How often the stream wakes while waiting for a frame, and therefore how
#: often a `: keepalive` comment goes out. Comfortably inside the CLI's 320 s
#: SSE read timeout (`cli/client.py::_SSE_READ_TIMEOUT_S`) and inside any
#: sane proxy idle timeout. A comment is TRANSPORT liveness only and never
#: counts as runner progress — it does not touch the idle allowance
#: (spec Decision 7).
_SSE_HEARTBEAT_S = 15.0

#: Slack allowed on top of a pending card's own `timeout_seconds` before the
#: stream gives up on it. The gate resolves the card at its timeout and the
#: resolution then has to travel manager -> sink -> here; 30 s covers that
#: hop without letting a runner that died mid-card hang the response
#: indefinitely. Worst case a stalled runner holding a card is detected
#: `timeout_seconds + 30` s late — bounded, and by construction.
_HITL_GRACE_S = 30.0


def _idle_allowance(deadlines: dict[str, float], now: float) -> float:
    """How long this stream may go without a frame, right now.

    `max(_IDLE_TIMEOUT_S, latest pending deadline - now)` — never SHORTER
    than the default window: a card whose deadline has already passed (its
    resolution is in flight, or was lost) must not tighten the timeout below
    what a card-free turn gets.
    """
    if not deadlines:
        return _IDLE_TIMEOUT_S
    return max(_IDLE_TIMEOUT_S, max(deadlines.values()) - now)


def _track_pending_request(deadlines: dict[str, float], event: dict, now: float) -> None:
    """Record or retire one human-input card's monotonic deadline.

    Keyed by `request_id` rather than a single "a card is open" flag, so two
    OVERLAPPING cards (an approval raised while a question is still pending)
    each keep their own deadline and retiring one does not shorten the other.
    A card with no usable `timeout_seconds` falls back to the default idle
    window rather than to no bound at all.
    """
    request_id = event.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        return
    etype = event["type"]
    if etype in ("APPROVAL_REQUEST", "QUESTION_REQUEST"):
        timeout = event.get("timeout_seconds")
        seconds = float(timeout) if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) else _IDLE_TIMEOUT_S
        deadlines[request_id] = now + seconds + _HITL_GRACE_S
    elif etype in ("APPROVAL_RESOLVED", "QUESTION_RESOLVED"):
        deadlines.pop(request_id, None)
```

- [ ] **Step 4: Wire them into `_event_stream`**

Apply three edits to the loop from Task 6:

1. Initialize the map next to `last_renew_at`: `pending_requests: dict[str, float] = {}`
2. Replace the two uses of the fixed `_IDLE_TIMEOUT_S` in the wait/idle branch with the allowance, and emit the heartbeat:

```python
            now = loop.time()
            allowance = _idle_allowance(pending_requests, now)
            wait_s = min(_SSE_HEARTBEAT_S, max(0.0, last_frame_at + allowance - now))
            done, _ = await asyncio.wait({pending}, timeout=wait_s)
            now = loop.time()
            if not done:
                if now - last_renew_at >= _TURN_LOCK_RENEW_S:
                    last_renew_at = now
                    if not await _renew_turn_lease(lock_key, lock_holder):
                        yield sse_bytes(
                            {"type": "RUN_ERROR", "message": "turn lease lost", "code": "lease_lost"},
                            None,
                        )
                        break
                if now - last_frame_at >= _idle_allowance(pending_requests, now):
                    yield sse_bytes(
                        {"type": "RUN_ERROR", "message": "stream idle timeout", "code": "idle_timeout"},
                        None,
                    )
                    break
                # Transport liveness only — `last_frame_at` is untouched.
                yield b": keepalive\n\n"
                continue
```

3. Track the card right before the event is serialized:

```python
            last_frame_at = now
            event = frame_to_agui(frame)
            if event is None:
                continue
            _track_pending_request(pending_requests, event, now)
            yield sse_bytes(event, frame.get("id"))
```

Add to the module docstring, next to the `_IDLE_TIMEOUT_S` sentence (`:39-41`):

```
While waiting the response emits a `: keepalive` SSE comment every
`_SSE_HEARTBEAT_S` — transport liveness for proxies and the CLI's 320 s read
timeout, never runner progress. A turn holding a human-input card stretches
its idle allowance to that card's own `timeout_seconds` plus `_HITL_GRACE_S`,
tracked per `request_id` so overlapping cards each keep their own deadline,
and never shortened below `_IDLE_TIMEOUT_S`.
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sessions_api.py tests/test_cli_client.py -q`
Expected: PASS.

- [ ] **Step 6: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/api/agent_sessions.py tests/test_agent_sessions_api.py
git commit -m "feat(api): SSE keepalives and a pending-card idle allowance on agent-session turns"
```

---

### Task 8: Contract goldens through the real `_event_stream`, and the end-to-end frame

**Files:**
- Modify: `tests/test_agent_sse_contract.py` (new `_drain_through_event_stream` helper + four golden turns)
- Modify: `tests/test_agent_stream_end_to_end.py:36-42` (`RUNNER_FRAMES` gains an approval round-trip)

**Why a second drain helper:** the existing `_drain_sse` deliberately MIRRORS `_event_stream`'s loop
instead of importing it, which kept the trio (sink + mapper + serializer) dependency-free — and is
exactly why a reordering inside the real generator could never fail it. The new goldens run the real
generator so the "resolution before a terminal error" ordering (spec Decision 8) is asserted against
the code that actually ships. The mirrored helper stays for the existing tests.

**Interfaces:**
- Consumes: `frame_to_agui`'s new branches (Task 1); `_event_stream`'s final shape (Tasks 6, 7).
- Produces: nothing other tasks consume.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_sse_contract.py`:

```python
# ---------------------------------------------------------------------------
# Goldens through the REAL generator
#
# `_drain_sse` above mirrors `_event_stream`'s loop rather than importing it,
# which is what keeps the sink+mapper+serializer trio testable on its own —
# and also what makes it blind to an ordering bug inside the real generator.
# The human-input goldens below therefore run the shipped `_event_stream`.
# ---------------------------------------------------------------------------


class _NoopManager:
    """The only thing `_event_stream` asks of a manager on the way out."""

    def __init__(self):
        self.detached = 0

    async def detach_sink(self, chat_id, sink) -> None:
        self.detached += 1


async def _drain_through_event_stream(chat_id: str, frames: list[dict]) -> list[bytes]:
    from app.api.agent_sessions import _event_stream
    from app.chat.streaming_sink import StreamingSink

    sink = StreamingSink(supports_approvals=True)
    for seq, frame in enumerate(frames, start=1):
        await sink.send_json(_stamp(chat_id, seq, frame))
    await sink.close()
    manager = _NoopManager()
    out: list[bytes] = []
    async for chunk in _event_stream(manager, chat_id, sink, f"agent-session-turn:{chat_id}", "holder-1"):
        out.append(chunk)
    assert manager.detached == 1, "the generator must always detach its sink"
    # Keepalive comments carry no `event:` line and are filtered by
    # `_event_types` — drop them here so the goldens read as event sequences.
    return [c for c in out if not c.startswith(b":")]


def test_golden_approval_allowed_turn():
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-appr",
            [
                {"type": "ready"},
                {
                    "type": "approval_request",
                    "request_id": "appr-1",
                    "tool": "Bash",
                    "command": "ls /work",
                    "reason": "shell command",
                    "timeout_seconds": 300,
                    "attended": True,
                },
                {"type": "approval_resolved", "request_id": "appr-1", "decision": "allow"},
                {"type": "tool_call", "tool": "Bash", "args": {"command": "ls /work"}},
                {"type": "tool_result", "result": "outputs\n"},
                {"type": "assistant_message", "content": "One directory."},
                {"type": "done"},
            ],
        )
    )
    assert _event_types(records) == [
        "RUN_STARTED",
        "APPROVAL_REQUEST",
        "APPROVAL_RESOLVED",
        "TOOL_CALL_START",
        "TOOL_CALL_END",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]
    assert _seq_ints(_ids(records)) == list(range(1, 8))
    card = json.loads(
        [ln for ln in records[1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :]
    )
    assert card == {
        "type": "APPROVAL_REQUEST",
        "request_id": "appr-1",
        "tool": "Bash",
        "command": "ls /work",
        "reason": "shell command",
        "timeout_seconds": 300,
    }
    assert "attended" not in records[1].decode()


def test_golden_question_dismissed_turn():
    questions = [
        {
            "question": "Which environment?",
            "header": "Target",
            "options": [{"label": "staging", "description": "safe"}, {"label": "prod"}],
            "multiSelect": False,
        }
    ]
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-ques",
            [
                {"type": "ready"},
                {"type": "question_request", "request_id": "ques-1", "questions": questions, "timeout_seconds": 300},
                {"type": "question_resolved", "request_id": "ques-1", "decision": "dismissed"},
                {"type": "assistant_message", "content": "No problem."},
                {"type": "done"},
            ],
        )
    )
    assert _event_types(records) == [
        "RUN_STARTED",
        "QUESTION_REQUEST",
        "QUESTION_RESOLVED",
        "TEXT_MESSAGE_END",
        "RUN_FINISHED",
    ]
    asked = json.loads(
        [ln for ln in records[1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :]
    )
    assert asked["questions"] == questions, "the question items must be forwarded verbatim"


def test_golden_confirmation_required_is_followed_by_the_runs_own_done():
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-conf",
            [
                {"type": "ready"},
                {"type": "confirmation_required", "reason": "tool_call_budget", "budget": 25},
                {"type": "done"},
            ],
        )
    )
    assert _event_types(records) == ["RUN_STARTED", "CONFIRMATION_REQUIRED", "RUN_FINISHED"]
    payload = json.loads(
        [ln for ln in records[1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :]
    )
    assert payload == {"type": "CONFIRMATION_REQUIRED", "reason": "tool_call_budget", "budget": 25}
    assert isinstance(payload["budget"], int)


def test_golden_engine_answer_failure_resolves_the_card_before_it_errors():
    """The exact ordering `app/chat/kai_engine_provider.py::_resolve_question`
    emits on its failure path. The generator stops at the first RUN_ERROR, so
    a resolution behind it would never reach a client (spec Decision 8)."""
    records = asyncio.run(
        _drain_through_event_stream(
            "sess-fail",
            [
                {"type": "ready"},
                {"type": "question_request", "request_id": "call-q", "questions": [{"question": "?"}],
                 "timeout_seconds": 300},
                {
                    "type": "question_resolved",
                    "request_id": "call-q",
                    "decision": "cancelled",
                    "reason": "the answer could not be delivered to the engine",
                },
                {"type": "error", "kind": "engine_question_failed", "message": "The answer could not be delivered."},
                {"type": "done"},  # never reaches the client: RUN_ERROR is terminal
            ],
        )
    )
    assert _event_types(records) == ["RUN_STARTED", "QUESTION_REQUEST", "QUESTION_RESOLVED", "RUN_ERROR"]
    err = json.loads(
        [ln for ln in records[-1].decode().splitlines() if ln.startswith("data: ")][0][len("data: ") :]
    )
    assert err["code"] == "engine_question_failed"
```

In `tests/test_agent_stream_end_to_end.py`, extend `RUNNER_FRAMES`:

```python
RUNNER_FRAMES = [
    {"type": "ready"},
    # An approval round-trip the way the runner's ApprovalGate emits it — the
    # request, then its resolution — so the seam is crossed by a human-input
    # card too, not only by text and tool frames.
    {
        "type": "approval_request",
        "request_id": "appr-1",
        "tool": "Bash",
        "command": "echo hi",
        "reason": "shell command",
        "timeout_seconds": 300,
    },
    {"type": "approval_resolved", "request_id": "appr-1", "decision": "allow"},
    {"type": "token", "text": "Monthly "},
    {"type": "token", "text": "Recurring "},
    {"type": "token", "text": "Revenue."},
    {"type": "assistant_message", "content": "Monthly Recurring Revenue."},
    {"type": "done"},
]
```

- [ ] **Step 2: Prove the goldens can actually fail**

These goldens lock in behavior Tasks 1/3/6/7 already built, so they pass on a
correct tree — which by itself proves nothing about the assertions. Make each
one fail once, deliberately, then undo:

```bash
# 1. Ordering: swap the two feed_frame calls back in
#    app/chat/kai_engine_provider.py::_resolve_question's except block.
.venv/bin/pytest tests/test_agent_sse_contract.py -k engine_answer_failure -q   # expect FAIL
git checkout -- app/chat/kai_engine_provider.py

# 2. Leakage: make the mapper's approval branch forward `attended`.
.venv/bin/pytest tests/test_agent_sse_contract.py -k approval_allowed -q        # expect FAIL
git checkout -- app/api/agent_sse.py
```

Expected: FAIL in both, then a clean tree again. A golden that cannot be made
to fail is not a golden.

- [ ] **Step 3: Confirm the end-to-end assertions still hold**

`tests/test_agent_stream_end_to_end.py`'s existing assertions read the printed ANSWER, not the event count, so the two extra frames must not change it: `_send_turn` renders nothing for `APPROVAL_REQUEST`/`APPROVAL_RESOLVED` until Task 10 wires the card owner, and `interactive=False` (the default) keeps it that way in these tests. If an assertion counts events, update it to the new length — never to paper over a changed answer.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_sse_contract.py tests/test_agent_stream_end_to_end.py -q`
Expected: PASS.

- [ ] **Step 5: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add tests/test_agent_sse_contract.py tests/test_agent_stream_end_to_end.py
git commit -m "test(api): golden approval, question and confirmation turns through the real event stream"
```

---

### Task 9: `agnes chat --jsonl` — `send.interactive`, `approve`, `answer`, `artifacts`

**Files:**
- Modify: `cli/commands/chat_jsonl.py:47` (`CAPABILITIES`), `:88-155` (`parse_command`), `:588-630` (`_op_send`), `:747-755` (op dispatch neighbours), `:803-855` (pool worker bodies), `:1150-1205` (`run_turn`)
- Modify: `cli/commands/chat.py:567-580` (`_iter_turn_events` gains `interactive`)
- Modify: `tests/chat_jsonl_fake_server.py` (three new routes + script keys)
- Modify: `tests/test_cli_chat_jsonl.py` (unit + subprocess tests, two new golden scenarios)
- Modify: `tests/test_cli_chat_jsonl_goldens.py` (two new fixture names)
- Create: `tests/fixtures/chat_jsonl/approval_allow.jsonl`, `tests/fixtures/chat_jsonl/question_dismissed.jsonl`
- Regenerate: all eight existing fixtures under `tests/fixtures/chat_jsonl/` (the `HELLO.capabilities` list grows)

**Interfaces:**
- Consumes: the two answer routes and the `interactive` body field (Tasks 2, 5); `GET /sessions/{id}/artifacts`'s existing `{data, has_more, next_cursor}` envelope.
- Produces:
  - `CAPABILITIES = ["send", "cancel", "upload", "history", "delete", "exit", "approve", "answer", "artifacts"]` — `PROTOCOL` stays `1`.
  - stdin `send {input, interactive?}`; `approve {request_id, decision}`; `answer {request_id, answers | dismissed}`; `artifacts {}`.
  - `OP_RESULT` for `approve`/`answer`: `{"delivered": bool, "outcome": str}`; for `artifacts`: `{"data": [...], "has_more": bool, "next_cursor": str|null}`.
  - `Coordinator.current_interactive: bool` — set by `_op_send`, read by `run_turn`. The `turn_runner` SIGNATURE is deliberately unchanged (`(coord, op_id, text)`) so the fakes every existing test injects keep working.
  - `Coordinator._submit_control_op(op_id, op, job)` — registers in `outstanding` (so `shutdown` claims it) and hands the job to the control lane.
  - `cli.commands.chat._iter_turn_events(session_id, text, *, interactive=False, with_ids=False, on_headers=None)`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_cli_chat_jsonl.py`:

```python
class TestParseHumanInputOps:
    def test_capabilities_list_the_three_new_ops(self):
        import cli.commands.chat_jsonl as j

        assert set(j.CAPABILITIES) >= {"approve", "answer", "artifacts"}
        assert j.PROTOCOL == 1, "additive ops never cut a new protocol major"

    def test_send_interactive_defaults_to_false(self):
        import cli.commands.chat_jsonl as j

        cmd = j.parse_command(b'{"op":"send","op_id":"t1","input":"hi"}', set())
        assert cmd.fields["interactive"] is False

    def test_send_interactive_must_be_a_bool(self):
        import cli.commands.chat_jsonl as j

        rej = j.parse_command(b'{"op":"send","op_id":"t1","input":"hi","interactive":"yes"}', set())
        assert rej.reason == "invalid_field"

    def test_approve_requires_a_known_decision(self):
        import cli.commands.chat_jsonl as j

        ok = j.parse_command(b'{"op":"approve","op_id":"a1","request_id":"appr-1","decision":"allow"}', set())
        assert ok.fields == {"request_id": "appr-1", "decision": "allow"}
        assert j.parse_command(b'{"op":"approve","op_id":"a2","request_id":"r","decision":"yes"}', set()).reason == (
            "invalid_field"
        )
        assert j.parse_command(b'{"op":"approve","op_id":"a3","decision":"allow"}', set()).reason == "missing_field"
        assert j.parse_command(b'{"op":"approve","op_id":"a4","request_id":"r"}', set()).reason == "missing_field"

    def test_answer_takes_exactly_one_of_answers_or_dismissed(self):
        import cli.commands.chat_jsonl as j

        ok = j.parse_command(b'{"op":"answer","op_id":"q1","request_id":"ques-1","answers":{"Q":"A"}}', set())
        assert ok.fields == {"request_id": "ques-1", "answers": {"Q": "A"}, "dismissed": False}
        drop = j.parse_command(b'{"op":"answer","op_id":"q2","request_id":"ques-1","dismissed":true}', set())
        assert drop.fields == {"request_id": "ques-1", "answers": None, "dismissed": True}
        assert j.parse_command(b'{"op":"answer","op_id":"q3","request_id":"r"}', set()).reason == "missing_field"
        both = b'{"op":"answer","op_id":"q4","request_id":"r","answers":{"Q":"A"},"dismissed":true}'
        assert j.parse_command(both, set()).reason == "invalid_field"

    def test_artifacts_takes_no_fields(self):
        import cli.commands.chat_jsonl as j

        assert j.parse_command(b'{"op":"artifacts","op_id":"f1"}', set()).fields == {}
```

And subprocess tests:

```python
class TestHumanInput:
    def test_an_interactive_send_asks_the_server_for_interactivity(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok()]
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "send", "op_id": "t1", "input": "ping", "interactive": True})
        c.read_until("TURN_END", "t1")
        body = [b for m, p, b in fake.requests if m == "POST" and p.endswith("/messages")][0]
        assert body["interactive"] is True

    def test_a_plain_send_sends_no_interactive_field(self, fake, child_factory):
        """`interactive` omitted must keep today's request byte-for-byte."""
        fake.script["turns"] = [_turn_ok()]
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "send", "op_id": "t1", "input": "ping"})
        c.read_until("TURN_END", "t1")
        body = [b for m, p, b in fake.requests if m == "POST" and p.endswith("/messages")][0]
        assert body == {"input": "ping"}

    def test_approve_posts_the_decision_and_reports_the_outcome(self, fake, child_factory):
        fake.script["turns"] = [_approval_turn()]
        fake.script["approve_body"] = {"delivered": True, "outcome": "accepted_local"}
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "send", "op_id": "t1", "input": "run it", "interactive": True})
        c.read_until("EVENT", "t1")  # RUN_STARTED
        c.read()  # APPROVAL_REQUEST
        c.send({"op": "approve", "op_id": "a1", "request_id": "appr-1", "decision": "allow"})
        recs = c.read_until("OP_RESULT", "a1")
        assert recs[-1]["result"] == {"delivered": True, "outcome": "accepted_local"}
        posted = [(path, body) for m, path, body in fake.requests if m == "POST" and "/approvals/" in path]
        assert posted == [("/api/v1/sessions/s1/approvals/appr-1", {"decision": "allow"})]
        fake.release.set()  # let the held turn finish so teardown is quiet
        c.read_until("TURN_END", "t1")

    def test_a_request_id_is_percent_encoded_into_the_path(self, fake, child_factory):
        """`request_id` is server-supplied but reaches us over the wire — it is
        never interpolated raw into a URL."""
        fake.script["turns"] = [_turn_ok()]
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "approve", "op_id": "a1", "request_id": "a/../b?x=1", "decision": "deny"})
        c.read_until("OP_RESULT", "a1")
        paths = [p for m, p, _ in fake.requests if m == "POST" and "/approvals/" in p]
        assert paths == ["/api/v1/sessions/s1/approvals/a%2F..%2Fb%3Fx%3D1"]

    def test_answer_posts_answers_and_a_dismissal(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok()]
        fake.script["answer_body"] = {"delivered": True, "outcome": "accepted_local"}
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "answer", "op_id": "q1", "request_id": "ques-1", "answers": {"Which?": "staging"}})
        c.read_until("OP_RESULT", "q1")
        c.send({"op": "answer", "op_id": "q2", "request_id": "ques-1", "dismissed": True})
        c.read_until("OP_RESULT", "q2")
        bodies = [b for m, p, b in fake.requests if m == "POST" and "/questions/" in p]
        assert bodies == [{"answers": {"Which?": "staging"}}, {"dismissed": True}]

    def test_an_http_error_on_approve_is_a_cli_error_not_an_op_result(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok()]
        fake.script["approve_status"] = 400
        fake.script["approve_body"] = {"detail": {"code": "invalid_decision"}}
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "approve", "op_id": "a1", "request_id": "appr-1", "decision": "allow"})
        rec = c.read_until("CLI_ERROR", "a1")[-1]
        assert rec["code"] == "http_error" and rec["status"] == 400

    def test_artifacts_returns_the_server_envelope_verbatim(self, fake, child_factory):
        fake.script["artifacts_body"] = {
            "data": [{"id": "ar1", "filename": "report.csv", "size_bytes": 12, "content_type": "text/csv",
                      "created_at": "2026-09-15T10:00:00+00:00"}],
            "has_more": False,
            "next_cursor": None,
        }
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "artifacts", "op_id": "f1"})
        rec = c.read_until("OP_RESULT", "f1")[-1]
        assert rec["result"] == fake.script["artifacts_body"]

    def test_both_the_op_result_and_the_resolution_event_arrive(self, fake, child_factory):
        """Order between them is NOT a contract — the `OP_RESULT` is an HTTP
        response on the control lane and the `*_RESOLVED` rides the turn's SSE
        stream, two connections with no ordering between them (documented in
        `docs/cli-chat-jsonl.md`, deliberately not asserted). What IS pinned:
        the client gets both, and reconciles them by `request_id`."""
        fake.script["turns"] = [_approval_turn(resolve=True)]
        c = child_factory("bot", "--jsonl")
        c.read(), c.read()
        c.send({"op": "send", "op_id": "t1", "input": "run it", "interactive": True})
        seen = list(c.read_until("EVENT", "t1"))  # RUN_STARTED
        seen.append(c.read())  # APPROVAL_REQUEST; the server now holds
        c.send({"op": "approve", "op_id": "a1", "request_id": "appr-1", "decision": "allow"})
        seen.extend(c.read_until("OP_RESULT", "a1"))
        fake.release.set()
        seen.extend(c.read_until("TURN_END", "t1"))

        results = [r for r in seen if r["type"] == "OP_RESULT" and r["op_id"] == "a1"]
        assert results and results[0]["result"]["delivered"] is True
        resolved = [
            r for r in seen if r["type"] == "EVENT" and r["event"]["type"] == "APPROVAL_RESOLVED"
        ]
        assert resolved and resolved[0]["event"]["request_id"] == "appr-1"
```

Add the scenario helper next to `_turn_ok`:

```python
def _approval_turn(resolve: bool = False):
    events = [
        {"id": "s1:1", "data": {"type": "RUN_STARTED"}},
        {
            "id": "s1:2",
            "data": {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "ls /work",
                "reason": "shell command",
                "timeout_seconds": 300,
            },
        },
    ]
    if resolve:
        events.append({"id": "s1:3", "data": {"type": "APPROVAL_RESOLVED", "request_id": "appr-1",
                                              "decision": "allow"}})
    events.append({"id": "s1:4", "data": {"type": "TEXT_MESSAGE_END", "content": "done"}})
    events.append({"id": "s1:5", "data": {"type": "RUN_FINISHED"}})
    turn = {"events": events}
    turn["hold_after"] = 2
    return turn


def _question_turn():
    return {
        "events": [
            {"id": "s1:1", "data": {"type": "RUN_STARTED"}},
            {
                "id": "s1:2",
                "data": {
                    "type": "QUESTION_REQUEST",
                    "request_id": "ques-1",
                    "questions": [
                        {
                            "question": "Which environment?",
                            "header": "Target",
                            "options": [{"label": "staging"}, {"label": "prod"}],
                            "multiSelect": False,
                        }
                    ],
                    "timeout_seconds": 300,
                },
            },
            {"id": "s1:3", "data": {"type": "QUESTION_RESOLVED", "request_id": "ques-1", "decision": "dismissed"}},
            {"id": "s1:4", "data": {"type": "TEXT_MESSAGE_END", "content": "ok"}},
            {"id": "s1:5", "data": {"type": "RUN_FINISHED"}},
        ],
        "hold_after": 2,
    }
```

And two golden scenarios in `TestGoldenTranscripts`:

```python
    def test_golden_approval_allow(self, fake, child_factory):
        fake.script["turns"] = [_approval_turn(resolve=True)]
        fake.script["approve_body"] = {"delivered": True, "outcome": "accepted_local"}
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "run it", "interactive": True})
        records.extend(c.read_until("EVENT", "t1"))  # RUN_STARTED
        records.append(c.read())  # APPROVAL_REQUEST; the server now holds
        c.send({"op": "approve", "op_id": "a1", "request_id": "appr-1", "decision": "allow"})
        records.extend(c.read_until("OP_RESULT", "a1"))
        fake.release.set()
        records.extend(c.read_until("TURN_END", "t1"))
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "approval_allow.jsonl")

    def test_golden_question_dismissed(self, fake, child_factory):
        fake.script["turns"] = [_question_turn()]
        fake.script["answer_body"] = {"delivered": True, "outcome": "accepted_local"}
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "deploy", "interactive": True})
        records.extend(c.read_until("EVENT", "t1"))
        records.append(c.read())  # QUESTION_REQUEST; the server now holds
        c.send({"op": "answer", "op_id": "q1", "request_id": "ques-1", "dismissed": True})
        records.extend(c.read_until("OP_RESULT", "q1"))
        fake.release.set()
        records.extend(c.read_until("TURN_END", "t1"))
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "question_dismissed.jsonl")
```

In `tests/test_cli_chat_jsonl_goldens.py`, add `"approval_allow"` and `"question_dismissed"` to the `@pytest.mark.parametrize` name list, and note in the module docstring that `approval_timeout_after_disconnect` is deliberately DOCUMENTED (spec Decision 3) rather than recorded — the outcome depends on server-side timing that no fixture can pin honestly.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_cli_chat_jsonl.py tests/test_cli_chat_jsonl_goldens.py -q`
Expected: FAIL — `unknown_op` for all three new ops; missing fixture files.

- [ ] **Step 3: Extend the fake server**

In `tests/chat_jsonl_fake_server.py`, add script defaults inside `FakeAgnes.__init__`'s `self.script` dict:

```python
            "approve_status": 202,
            "approve_body": {"delivered": True, "outcome": "accepted_local"},
            "answer_status": 202,
            "answer_body": {"delivered": True, "outcome": "accepted_local"},
            "artifacts_status": 200,
            "artifacts_body": {"data": [], "has_more": False, "next_cursor": None},
```

In `_Handler.do_GET`, add the artifacts branch BEFORE the generic `/api/v1/sessions/` prefix branch (that prefix would otherwise swallow it):

```python
        if self.path.startswith("/api/v1/sessions/") and self.path.endswith("/artifacts"):
            return self._json(s.script["artifacts_status"], s.script["artifacts_body"])
```

In `_Handler.do_POST`, add before the `/cancel` branch:

```python
        if "/approvals/" in self.path:
            return self._json(s.script["approve_status"], s.script["approve_body"])
        if "/questions/" in self.path:
            return self._json(s.script["answer_status"], s.script["answer_body"])
```

- [ ] **Step 4: Extend `parse_command` and `CAPABILITIES`**

In `cli/commands/chat_jsonl.py`:

```python
CAPABILITIES = ["send", "cancel", "upload", "history", "delete", "exit", "approve", "answer", "artifacts"]
```

In `parse_command`'s `send` branch, after the `input` validation:

```python
        interactive = obj.get("interactive", False)
        if not isinstance(interactive, bool):
            return Rejected("invalid_field", op_id, None, "interactive must be a boolean")
        fields["interactive"] = interactive
```

and add three branches after `upload`:

```python
    elif op == "approve":
        rid = obj.get("request_id")
        if rid is None:
            return Rejected("missing_field", op_id, None, "approve requires request_id")
        if not isinstance(rid, str) or not rid:
            return Rejected("invalid_field", op_id, None, "request_id must be a non-empty string")
        decision = obj.get("decision")
        if decision is None:
            return Rejected("missing_field", op_id, None, "approve requires decision")
        if decision not in ("allow", "allow_session", "deny"):
            return Rejected("invalid_field", op_id, None, "decision must be allow, allow_session or deny")
        fields.update(request_id=rid, decision=decision)
    elif op == "answer":
        rid = obj.get("request_id")
        if rid is None:
            return Rejected("missing_field", op_id, None, "answer requires request_id")
        if not isinstance(rid, str) or not rid:
            return Rejected("invalid_field", op_id, None, "request_id must be a non-empty string")
        answers = obj.get("answers")
        dismissed = obj.get("dismissed")
        if answers is None and dismissed is None:
            return Rejected("missing_field", op_id, None, "answer requires answers or dismissed")
        has_answers = isinstance(answers, dict) and bool(answers)
        wants_dismiss = dismissed is True
        # Exactly one, mirroring the route's own `400 invalid_answer`: both is
        # a contradiction, neither is an empty command.
        if has_answers == wants_dismiss:
            return Rejected("invalid_field", op_id, None, "answer takes exactly one of answers or dismissed")
        fields.update(request_id=rid, answers=answers if has_answers else None, dismissed=wants_dismiss)
    # `artifacts` takes no fields — nothing to validate past the op name.
```

- [ ] **Step 5: Add the coordinator ops**

In `cli/commands/chat_jsonl.py`, add `self.current_interactive = False` next to `self.current_op_id` in `Coordinator.__init__`, and set it in `_op_send` alongside `self.current_op_id = cmd.op_id`:

```python
            self.current_op_id = cmd.op_id
            # Read by `run_turn` off the coordinator rather than passed as a
            # fourth `turn_runner` argument: the injected fakes every existing
            # test uses take exactly `(coord, op_id, text)`, and widening that
            # signature would break them for no gain.
            self.current_interactive = cmd.fields["interactive"]
```

Add the control-lane submitter and the three op handlers after `_op_upload`:

```python
    def _submit_control_op(self, op_id: str, op: str, job: Callable[[], None]) -> None:
        """Enqueue one `approve`/`answer` job on the control lane.

        The control lane is FIFO and unbounded (unlike the pool lanes), so
        there is no `queue_full`; the `closing` guard and the `outstanding`
        claim are the same as `_submit_pool_op`'s, and for the same reason —
        `shutdown` must be able to see and terminate a job it raced.
        """
        with self.lock:
            if self.phase == "closing":
                return
            self.outstanding[op_id] = op
            runner = self.control_runner
        runner(job)

    def _op_approve(self, cmd: Command) -> None:
        op_id, rid, decision = cmd.op_id, cmd.fields["request_id"], cmd.fields["decision"]
        self._submit_control_op(
            op_id,
            "approve",
            lambda: self._run_answer(op_id, "approve", f"approvals/{quote(rid, safe='')}", {"decision": decision}),
        )

    def _op_answer(self, cmd: Command) -> None:
        op_id, rid = cmd.op_id, cmd.fields["request_id"]
        payload = {"dismissed": True} if cmd.fields["dismissed"] else {"answers": cmd.fields["answers"]}
        self._submit_control_op(
            op_id,
            "answer",
            lambda: self._run_answer(op_id, "answer", f"questions/{quote(rid, safe='')}", payload),
        )

    def _op_artifacts(self, cmd: Command) -> None:
        self._submit_pool_op(cmd.op_id, "artifacts", lambda: self._run_artifacts(cmd.op_id), self.pool_runner)

    def _run_answer(self, op_id: str, op: str, suffix: str, payload: dict) -> None:
        """Control-lane worker body for `approve`/`answer`.

        `CANCEL_DEADLINE_S`, not `HISTORY_DEADLINE_S`: like a cancel this is a
        small control POST whose whole value is being timely — a card the user
        already answered on screen must not sit for a minute waiting on a
        stalled server. `suffix` is already percent-encoded by the caller;
        `request_id` arrives over the wire and is never interpolated raw into
        a URL.
        """
        try:
            resp = api_post(f"/api/v1/sessions/{self.session_id}/{suffix}", json=payload, timeout=CANCEL_DEADLINE_S)
        except AgnesTransportError as exc:
            return self._finish_pool_op(
                op_id,
                cli_error(op_id, op, "transport_error", getattr(exc, "user_message", str(exc)),
                          reason="deadline", side_effects="possible"),
            )
        if resp.status_code != 202:
            return self._finish_pool_op(
                op_id,
                cli_error(op_id, op, "http_error", f"{op} request failed with status {resp.status_code}",
                          status=resp.status_code, body=_response_body(resp)),
            )
        body = _response_body(resp)
        if not isinstance(body, dict):
            return self._finish_pool_op(
                op_id,
                cli_error(op_id, op, "http_error", f"{op} response was not a JSON object",
                          status=resp.status_code, body=body),
            )
        self._finish_pool_op(
            op_id, op_result(op_id, op, {"delivered": bool(body.get("delivered")), "outcome": body.get("outcome")})
        )

    def _run_artifacts(self, op_id: str) -> None:
        """Pool worker body for `artifacts`: `GET /sessions/{id}/artifacts`.

        The server envelope is returned VERBATIM (`data`, `has_more`,
        `next_cursor`) — this op is a pass-through, and re-shaping it here
        would be a second projection free to drift from the route's own.
        Artifacts are harvested by a detached task after `done`, so a client
        polls this after `TURN_END` with bounded backoff (1, 2, 4, 8 s, then
        stop; manual refresh always available) — discovery is eventual by
        construction, not something the CLI can make synchronous
        (spec Decision 10).
        """
        try:
            resp = api_get(f"/api/v1/sessions/{self.session_id}/artifacts", timeout=HISTORY_DEADLINE_S)
        except AgnesTransportError as exc:
            return self._finish_pool_op(
                op_id,
                cli_error(op_id, "artifacts", "transport_error", getattr(exc, "user_message", str(exc)),
                          reason="deadline", side_effects="possible"),
            )
        if resp.status_code != 200:
            return self._finish_pool_op(
                op_id,
                cli_error(op_id, "artifacts", "http_error",
                          f"artifacts request failed with status {resp.status_code}",
                          status=resp.status_code, body=_response_body(resp)),
            )
        body = _response_body(resp)
        if not isinstance(body, dict):
            return self._finish_pool_op(
                op_id,
                cli_error(op_id, "artifacts", "http_error", "artifacts response was not a JSON object",
                          status=resp.status_code, body=body),
            )
        self._finish_pool_op(
            op_id,
            op_result(op_id, "artifacts", {
                "data": body.get("data", []),
                "has_more": bool(body.get("has_more")),
                "next_cursor": body.get("next_cursor"),
            }),
        )
```

Add `from urllib.parse import quote` to the module imports.

- [ ] **Step 6: Thread `interactive` through the turn**

In `cli/commands/chat_jsonl.py::run_turn`, change the generator construction:

```python
            gen = _iter_turn_events(
                coord.session_id,
                text,
                with_ids=True,
                interactive=coord.current_interactive,
                on_headers=lambda: coord.turn_headers(op_id),
            )
```

In `cli/commands/chat.py`, change `_iter_turn_events`:

```python
def _iter_turn_events(
    session_id: str,
    text: str,
    *,
    with_ids: bool = False,
    interactive: bool = False,
    on_headers=None,
):
    """Thin wrapper over `api_post_sse` for one turn's SSE stream.

    Exists so both renderers (the live REPL and `--jsonl` mode) import one
    name, and tests keep patching one name
    (`cli.commands.chat.api_post_sse`) — this wrapper resolves that module
    global at call time rather than binding it at import time.

    `interactive` is OMITTED from the body when false rather than sent as
    `false`: the route defaults it, and keeping the request byte-for-byte
    identical to today's is what makes "opt-in changes nothing for existing
    callers" testable rather than merely asserted.
    """
    body: dict = {"input": text}
    if interactive:
        body["interactive"] = True
    return api_post_sse(
        f"/api/v1/sessions/{session_id}/messages",
        json=body,
        with_ids=with_ids,
        on_headers=on_headers,
    )
```

- [ ] **Step 7: Regenerate every golden**

The `HELLO` record carries `capabilities`, so all eight existing fixtures are now stale.

```bash
AGNES_REGEN_GOLDENS=1 .venv/bin/pytest tests/test_cli_chat_jsonl.py -k Golden -q
git diff --stat tests/fixtures/chat_jsonl/
```

Expected: the eight existing files differ only in `HELLO.capabilities`; `approval_allow.jsonl` and `question_dismissed.jsonl` are new. **Read the diff** — any other changed line in an existing fixture is a regression, not a refresh.

- [ ] **Step 8: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_cli_chat_jsonl.py tests/test_cli_chat_jsonl_goldens.py tests/test_agent_stream_end_to_end.py -q` (unset `AGNES_REGEN_GOLDENS`)
Expected: PASS.

- [ ] **Step 9: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 10: Commit**

```bash
git add cli/commands/chat_jsonl.py cli/commands/chat.py tests/chat_jsonl_fake_server.py tests/test_cli_chat_jsonl.py tests/test_cli_chat_jsonl_goldens.py tests/fixtures/chat_jsonl/
git commit -m "feat(cli): chat --jsonl gains interactive sends, approve, answer and artifacts"
```

---

### Task 10: REPL card prompts and the single input owner

**Files:**
- Modify: `cli/commands/chat.py` — new `_LineSource` and `_CardOwner` classes near `_NextActionsStreamGate` (`:407-484`); `_send_turn` (`:583-729`); `_run_interactive` (`:795-846`)
- Test: `tests/test_cli_chat.py`

**The problem the line queue solves.** `_run_interactive`'s prompt calls `input("> ")` on the main
thread. A card's prompt must be readable WHILE `_send_turn` keeps consuming the SSE stream (Decision
12), so it runs on its own thread — and two threads calling `input()` race for the same stdin. Worse,
a card owner abandoned at its deadline (or on a resolution) is still parked inside `input()`, so the
next line the user types as a REPL command is eaten by the dead card instead. One reader thread owns
stdin for the process's whole REPL lifetime and publishes lines onto a queue; both the prompt and a
card take lines from that queue, and an abandoned owner simply stops taking.

**Interfaces:**
- Consumes: the `APPROVAL_REQUEST`/`QUESTION_REQUEST`/`*_RESOLVED` events (Task 1); the two answer routes (Task 5); `_iter_turn_events(..., interactive=...)` (Task 9).
- Produces:
  - `class _LineSource` with `read(timeout: float | None = None) -> str | None` (`None` = EOF; raises `queue.Empty` on timeout) and `close()`.
  - `class _CardOwner` with `close()`; constructed per card, one at a time.
  - `_question_answer_from_line(question: dict, line: str) -> str | None` — pure, pinned against `chat.js`.
  - `_send_turn(session_id, text, *, live_render: bool, interactive: bool = False, source: _LineSource | None = None)`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_cli_chat.py`:

```python
class TestQuestionAnswerSerialization:
    """The REPL must send exactly what the web composer sends — answers keyed
    by question text, multi-select labels joined with ", " — or a turn
    answered from the terminal and one answered in the browser feed the model
    different strings for the same choice."""

    QUESTION = {
        "question": "Which environment?",
        "header": "Target",
        "options": [{"label": "staging"}, {"label": "prod"}, {"label": "dev"}],
        "multiSelect": True,
    }

    def test_single_pick_by_number_yields_the_label(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "2") == "prod"

    def test_multi_select_joins_labels_with_comma_space(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "1,3") == "staging, dev"

    def test_single_select_keeps_only_the_first_pick(self):
        from cli.commands.chat import _question_answer_from_line

        single = {**self.QUESTION, "multiSelect": False}
        assert _question_answer_from_line(single, "1,3") == "staging"

    def test_free_text_is_used_verbatim(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "somewhere else") == "somewhere else"

    def test_an_out_of_range_number_is_free_text_not_a_silent_drop(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "9") == "9"

    def test_an_empty_line_is_no_answer(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "") is None

    def test_the_join_matches_chat_js(self):
        # Source-level pin, same spirit as the emitter/mapper drift guard:
        # the web composer's `answerOf` is the definition of this format, and
        # a change there must fail here rather than silently split the two
        # surfaces.
        import pathlib

        src = (pathlib.Path(__file__).resolve().parents[1] / "app/web/static/js/chat.js").read_text(encoding="utf-8")
        assert 'return parts.join(", ");' in src, "chat.js changed how multi-select answers are joined"
        assert 'const key = String((q && q.question) || "");' in src, "chat.js changed the answers key"


class TestLineSource:
    def test_lines_are_published_once_and_in_order(self):
        import io

        from cli.commands.chat import _LineSource

        src = _LineSource(stream=io.StringIO("one\ntwo\n"))
        assert src.read(timeout=2) == "one"
        assert src.read(timeout=2) == "two"
        assert src.read(timeout=2) is None  # EOF
        assert src.read(timeout=2) is None  # EOF is sticky

    def test_a_timed_out_reader_leaves_the_next_line_for_the_prompt(self):
        """The whole point: a card owner that gave up waiting must leave the
        user's next command queued for the prompt, not consumed. With one
        reader thread and a queue this is structural — a consumer that stops
        calling `read()` simply stops taking."""
        import io
        import queue

        from cli.commands.chat import _LineSource

        # A source nobody has typed into yet: `read` times out rather than
        # inventing a line.
        never_typed = _LineSource(stream=_BlockingStream())
        with pytest.raises(queue.Empty):
            never_typed.read(timeout=0.05)

        # And a line that WAS typed stays queued until someone takes it —
        # exactly once, by whoever is entitled to it.
        typed = _LineSource(stream=io.StringIO("for-the-prompt\n"))
        assert typed.read(timeout=2) == "for-the-prompt"


class TestApprovalCardPrompt:
    def _events(self):
        return [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "rm -rf /work/tmp",
                "reason": "destructive",
                "timeout_seconds": 5,
            },
            {"type": "APPROVAL_RESOLVED", "request_id": "appr-1", "decision": "allow"},
            {"type": "TEXT_MESSAGE_END", "content": "done"},
            {"type": "RUN_FINISHED"},
        ]

    def test_a_typed_allow_is_posted_and_the_card_closes(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted: list[tuple[str, dict]] = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        result = _send_turn(
            "s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n"))
        )
        assert result.error is None
        assert posted and posted[0][0] == "/api/v1/sessions/s1/approvals/appr-1"
        assert posted[0][1] == {"decision": "allow"}
        out = capsys.readouterr().out
        assert "Bash" in out and "rm -rf /work/tmp" in out and "[a]llow" in out

    def test_an_interactive_turn_asks_the_server_for_interactivity(self, monkeypatch):
        """Rendering a card the server was never told to raise is a REPL that
        prompts for something that can no longer arrive."""
        import cli.commands.chat as chat_mod
        from cli.commands.chat import _send_turn

        seen: list[dict] = []

        def _capture(path, json=None, **kw):
            seen.append(json)
            return iter([{"type": "RUN_FINISHED"}])

        monkeypatch.setattr(chat_mod, "api_post_sse", _capture)
        _send_turn("s1", "go", live_render=False, interactive=True)
        assert seen == [{"input": "go", "interactive": True}]

        seen.clear()
        _send_turn("s1", "go", live_render=False)
        assert seen == [{"input": "go"}], "a non-interactive turn must send the request it always sent"

    def test_non_tty_never_prompts(self, monkeypatch, capsys):
        import cli.commands.chat as chat_mod
        from cli.commands.chat import _send_turn

        posted = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append(path) or _ok202())

        _send_turn("s1", "go", live_render=True, interactive=False)
        assert posted == [], "a non-interactive turn must never answer a card"

    def test_eof_during_a_card_denies_it(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(
            chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202()
        )

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("")))
        assert posted and posted[0][1] == {"decision": "deny"}

    def test_a_resolution_closes_the_card_before_its_deadline(self, monkeypatch):
        """The card is retired by its matching *_RESOLVED — the owner must not
        keep holding the line queue after that, or it eats the next command."""
        import io
        import time

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {"type": "APPROVAL_REQUEST", "request_id": "appr-1", "tool": "Bash", "command": "x",
             "reason": "r", "timeout_seconds": 600},
            # Someone else (the web client) answered it.
            {"type": "APPROVAL_RESOLVED", "request_id": "appr-1", "decision": "allow"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        source = _LineSource(stream=io.StringIO("next command\n"))
        started = time.monotonic()
        _send_turn("s1", "go", live_render=True, interactive=True, source=source)
        assert time.monotonic() - started < 5, "the turn waited for the card's 600s deadline"
        assert source.read(timeout=2) == "next command", "the abandoned owner ate the next line"

    def test_a_terminal_event_retires_an_open_card(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {"type": "APPROVAL_REQUEST", "request_id": "appr-1", "tool": "Bash", "command": "x",
             "reason": "r", "timeout_seconds": 600},
            {"type": "RUN_ERROR", "message": "the sandbox died", "code": "engine_gone"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        source = _LineSource(stream=io.StringIO("next command\n"))
        result = _send_turn("s1", "go", live_render=True, interactive=True, source=source)
        assert result.error == "the sandbox died"
        assert source.read(timeout=2) == "next command"

    def test_ctrl_c_during_a_card_cancels_the_whole_turn(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        def _raising_stream(*_a, **_k):
            yield {"type": "RUN_STARTED"}
            yield {"type": "APPROVAL_REQUEST", "request_id": "appr-1", "tool": "Bash", "command": "x",
                   "reason": "r", "timeout_seconds": 600}
            raise KeyboardInterrupt

        cancels = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", _raising_stream)
        monkeypatch.setattr(chat_mod, "_best_effort_cancel", lambda sid: cancels.append(sid))

        source = _LineSource(stream=io.StringIO("next command\n"))
        result = _send_turn("s1", "go", live_render=True, interactive=True, source=source)
        assert result.cancelled is True
        assert cancels == ["s1"], "Ctrl-C keeps its whole-turn cancel semantics"
        assert source.read(timeout=2) == "next command"


class TestQuestionCardPrompt:
    def test_an_empty_line_dismisses_the_whole_card(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [
                    {"question": "Which environment?", "header": "Target",
                     "options": [{"label": "staging"}, {"label": "prod"}], "multiSelect": False},
                    {"question": "Notes?", "options": [], "multiSelect": False},
                ],
                "timeout_seconds": 5,
            },
            {"type": "QUESTION_RESOLVED", "request_id": "ques-1", "decision": "dismissed"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(
            chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202()
        )

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("\n")))
        assert posted == [("/api/v1/sessions/s1/questions/ques-1", {"dismissed": True})]

    def test_answers_are_keyed_by_question_text(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [
                    {"question": "Which environment?", "options": [{"label": "staging"}, {"label": "prod"}],
                     "multiSelect": False},
                    {"question": "Anything else?", "options": [], "multiSelect": False},
                ],
                "timeout_seconds": 5,
            },
            {"type": "QUESTION_RESOLVED", "request_id": "ques-1", "decision": "answered"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(
            chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202()
        )

        _send_turn(
            "s1", "go", live_render=True, interactive=True,
            source=_LineSource(stream=io.StringIO("1\nno\n")),
        )
        assert posted == [
            (
                "/api/v1/sessions/s1/questions/ques-1",
                {"answers": {"Which environment?": "staging", "Anything else?": "no"}},
            )
        ]
        out = capsys.readouterr().out
        assert "Which environment?" in out and "1) staging" in out
```

Add the shared helper near the top of the test module:

```python
def _ok202():
    import httpx

    return httpx.Response(202, json={"delivered": True, "outcome": "accepted_local"})


class _BlockingStream:
    """A stdin stand-in that never returns a line and never hits EOF — the
    "user has typed nothing yet" state. An empty `io.StringIO` cannot model
    it: it reaches EOF immediately, which is a different thing."""

    def __init__(self):
        import threading

        self._never = threading.Event()

    def readline(self) -> str:
        self._never.wait()
        return ""
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_cli_chat.py -q`
Expected: FAIL — `ImportError` for `_LineSource` / `_question_answer_from_line`, and `_send_turn` takes no `interactive`.

- [ ] **Step 3: Add `_LineSource` and the answer serializer**

In `cli/commands/chat.py`, after `_NextActionsStreamGate`:

```python
class _LineSource:
    """The ONE thread allowed to read stdin for the whole REPL.

    Two consumers want a line: the prompt loop, and a card's input owner
    running while `_send_turn` keeps draining the SSE stream. Both calling
    `input()` would race for the same descriptor, and — worse — an owner
    abandoned at its deadline or by a resolution would still be parked inside
    `input()` and would swallow the user's NEXT REPL command. One reader
    publishes lines onto a queue and whoever is currently entitled to a line
    takes it; an abandoned owner simply stops taking (spec Decision 12).

    `stream` is injectable so tests drive it without a tty.
    """

    def __init__(self, stream: Any = None) -> None:
        self._stream = stream if stream is not None else sys.stdin
        self._q: "queue.Queue[str | None]" = queue.Queue()
        self._eof = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="agnes-chat-stdin")
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                line = self._stream.readline()
            except (OSError, ValueError):
                line = ""
            if line == "":
                self._q.put(None)
                return
            self._q.put(line.rstrip("\n"))

    def read(self, timeout: float | None = None) -> str | None:
        """One line, or `None` at EOF (sticky). Raises `queue.Empty` on timeout.

        EOF is re-served rather than consumed: both the prompt and a card
        need to see it, and whichever reads second must not block forever.
        """
        if self._eof:
            return None
        item = self._q.get(timeout=timeout)
        if item is None:
            self._eof = True
        return item


def _question_answer_from_line(question: dict, line: str) -> str | None:
    """Map one typed line to the answer string the WEB card would have sent.

    Pinned to `app/web/static/js/chat.js::renderQuestionRequest`'s `answerOf`:
    the answer is the chosen option LABELS joined with `", "` (the
    AskUserQuestion "multi-select answers are comma-separated" contract), and
    free text is used verbatim. A line of comma-separated option NUMBERS is
    the terminal's stand-in for clicking those options; anything that is not
    entirely valid option numbers is treated as free text rather than
    partially matched, so a typo becomes a visible answer instead of a silent
    subset. Returns `None` for an empty line — "no answer".
    """
    options = question.get("options") if isinstance(question.get("options"), list) else []
    labels = [str(o.get("label") or "") for o in options if isinstance(o, dict) and o.get("label")]
    picks = [p.strip() for p in line.split(",") if p.strip()]
    chosen: list[str] = []
    for pick in picks:
        if pick.isdigit() and 1 <= int(pick) <= len(labels):
            chosen.append(labels[int(pick) - 1])
        else:
            chosen = []
            break
    if chosen:
        if not question.get("multiSelect"):
            chosen = chosen[:1]
        return ", ".join(chosen)
    return line or None
```

Add `queue`, `threading`, `time` and `Any` to the module's imports.

- [ ] **Step 4: Add `_CardOwner`**

```python
#: How often a card owner re-checks its stop flag while waiting for a line.
#: Short enough that a resolution retires the card promptly, long enough to
#: cost nothing.
_CARD_POLL_S = 0.1


class _CardOwner:
    """The one thread entitled to a line while a card is open.

    Owns exactly one card. Closed by `_send_turn` on the card's matching
    `*_RESOLVED` or on ANY terminal event (every terminal retires outstanding
    cards), and gives up on its own at the card's `timeout_seconds` — the
    server's gate resolves it at the same moment, so there is nothing left to
    answer. An owner that gives up takes no further line, which is what keeps
    the next REPL command out of a dead card.
    """

    def __init__(self, *, session_id: str, request_id: str, deadline_s: float, source: _LineSource, answer) -> None:
        self._session_id = session_id
        self._request_id = request_id
        self._deadline_s = deadline_s
        self._source = source
        self._answer = answer
        self.stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="agnes-chat-card")
        self._thread.start()

    def _run(self) -> None:
        deadline = time.monotonic() + self._deadline_s
        while not self.stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                line = self._source.read(timeout=min(_CARD_POLL_S, remaining))
            except queue.Empty:
                continue
            if self.stop.is_set():
                return
            try:
                if self._answer(line):
                    return
            except Exception:
                # A failed POST costs the card, never the REPL: the gate's own
                # timeout resolves it and the turn still finishes.
                return

    def close(self) -> None:
        self.stop.set()


def _post_card_answer(session_id: str, suffix: str, payload: dict) -> None:
    """POST one card answer. `request_id` reaches us over the wire, so it is
    percent-encoded into the path, never interpolated raw."""
    api_post(f"/api/v1/sessions/{session_id}/{suffix}", json=payload, timeout=_CARD_POST_TIMEOUT_S)
```

with `_CARD_POST_TIMEOUT_S = 10.0` next to the other module constants and `from urllib.parse import quote` in the imports.

- [ ] **Step 5: Render and own the cards inside `_send_turn`**

Change the signature, pass `interactive` THROUGH to the request, and add the
card branches. Without the pass-through the REPL would render cards it can
never receive: the server resolves them as `unattended` unless the request
body asked for interactivity. In `_send_turn`, change the generator
construction at the top of the loop:

```python
    gen = _iter_turn_events(session_id, text, interactive=interactive)
```

and the signature:

```python
def _send_turn(
    session_id: str,
    text: str,
    *,
    live_render: bool,
    interactive: bool = False,
    source: "_LineSource | None" = None,
) -> TurnResult:
```

Extend the docstring with:

```
    Interactive cards (`interactive=True`, which `_run_interactive` sets only
    for a real tty and never for `--once`): an `APPROVAL_REQUEST` or
    `QUESTION_REQUEST` is rendered and a `_CardOwner` thread is started to
    read the user's line — THIS loop keeps consuming the stream meanwhile, so
    the matching resolution, a later card, and a cancellation all still
    arrive. One owner at a time; it is closed on the card's own resolution and
    on any terminal event, and it gives up at the card's `timeout_seconds`.
    Ctrl-C keeps its whole-turn cancel semantics — the owner is closed in the
    `finally` along with everything else.
```

Add the local state and the two branches inside the event loop, before `elif etype == "RUN_FINISHED":`:

```python
    owner: "_CardOwner | None" = None
    owner_request_id: str | None = None
```

```python
            elif etype == "APPROVAL_REQUEST" and interactive and source is not None:
                if gate is not None:
                    gate.flush()
                if owner is not None:
                    owner.close()
                owner_request_id = event.get("request_id")
                timeout_s = event.get("timeout_seconds")
                timeout_s = float(timeout_s) if isinstance(timeout_s, (int, float)) else 300.0
                tool = event.get("tool") or "a tool"
                command = event.get("command") or ""
                sys.stdout.write(f"\n⚠ {tool} wants to run:\n")
                if command:
                    sys.stdout.write(f"  {command}\n")
                sys.stdout.write(
                    f"  [a]llow / [s]ession / [d]eny (deny in {int(timeout_s)}s) > "
                )
                sys.stdout.flush()

                def _answer_approval(line: str | None, rid=owner_request_id) -> bool:
                    decision = {
                        "a": "allow", "allow": "allow",
                        "s": "allow_session", "session": "allow_session",
                        "d": "deny", "deny": "deny",
                    }.get((line or "").strip().lower())
                    if line is None or (line or "").strip() == "":
                        # EOF or a bare Enter: the safe answer is the one that
                        # cannot run anything the user did not ask for.
                        decision = "deny"
                    if decision is None:
                        sys.stdout.write("  please type a, s or d > ")
                        sys.stdout.flush()
                        return False
                    _post_card_answer(session_id, f"approvals/{quote(rid, safe='')}", {"decision": decision})
                    return True

                owner = _CardOwner(
                    session_id=session_id,
                    request_id=owner_request_id or "",
                    deadline_s=timeout_s,
                    source=source,
                    answer=_answer_approval,
                )
            elif etype == "QUESTION_REQUEST" and interactive and source is not None:
                if gate is not None:
                    gate.flush()
                if owner is not None:
                    owner.close()
                owner_request_id = event.get("request_id")
                questions = event.get("questions") if isinstance(event.get("questions"), list) else []
                timeout_s = event.get("timeout_seconds")
                timeout_s = float(timeout_s) if isinstance(timeout_s, (int, float)) else 300.0
                sys.stdout.write("\n? Agnes needs an answer (empty line dismisses the card):\n")
                for i, q in enumerate(questions, start=1):
                    header = q.get("header")
                    sys.stdout.write(f"  {i}. {('[' + str(header) + '] ') if header else ''}{q.get('question', '')}\n")
                    for j, opt in enumerate(q.get("options") or [], start=1):
                        desc = opt.get("description")
                        sys.stdout.write(f"       {j}) {opt.get('label', '')}{(' — ' + desc) if desc else ''}\n")
                    if q.get("multiSelect"):
                        sys.stdout.write("       (several allowed, comma-separated)\n")
                sys.stdout.write("  answer 1 > ")
                sys.stdout.flush()

                collected: dict[str, str] = {}

                def _answer_question(line: str | None, rid=owner_request_id, qs=questions) -> bool:
                    if line is None or line.strip() == "":
                        # EOF or an empty line dismisses the WHOLE card — the
                        # same "Dismiss" the web card offers.
                        _post_card_answer(session_id, f"questions/{quote(rid, safe='')}", {"dismissed": True})
                        return True
                    index = len(collected)
                    question = qs[index] if index < len(qs) else {}
                    value = _question_answer_from_line(question, line.strip())
                    if value is None:
                        _post_card_answer(session_id, f"questions/{quote(rid, safe='')}", {"dismissed": True})
                        return True
                    collected[str(question.get("question", ""))] = value
                    if len(collected) < len(qs):
                        sys.stdout.write(f"  answer {len(collected) + 1} > ")
                        sys.stdout.flush()
                        return False
                    _post_card_answer(session_id, f"questions/{quote(rid, safe='')}", {"answers": collected})
                    return True

                owner = _CardOwner(
                    session_id=session_id,
                    request_id=owner_request_id or "",
                    deadline_s=timeout_s,
                    source=source,
                    answer=_answer_question,
                )
            elif etype in ("APPROVAL_RESOLVED", "QUESTION_RESOLVED"):
                if live_render:
                    decision = event.get("decision") or "resolved"
                    sys.stdout.write(f"\n{_dim(f'· card {decision}')}\n")
                    sys.stdout.flush()
                if owner is not None and event.get("request_id") == owner_request_id:
                    owner.close()
                    owner, owner_request_id = None, None
```

and in the existing `finally`, before the gate flush:

```python
        # Every terminal event — and every other exit, Ctrl-C included —
        # retires an open card: the server has stopped listening for it.
        if owner is not None:
            owner.close()
```

- [ ] **Step 6: Own the line source in `_run_interactive`**

Replace the prompt loop's `input("> ")` with a poll over the shared source, and pass `interactive`:

```python
def _run_interactive(session_id: str, label: str, *, owned: bool, history: list[dict] | None = None) -> None:
    typer.echo(f"Chatting with '{label}' — session {session_id}.")
    typer.echo("Type a message and press enter. /exit or Ctrl-D to quit; Ctrl-C cancels an in-flight turn.")
    if history:
        _print_resume_history(history)
    # Interactive cards only on a real terminal: a piped/redirected stdin has
    # nobody to answer them, and prompting would hang the turn until the
    # card's own timeout for no gain (spec Decision 12).
    interactive = sys.stdin.isatty()
    source = _LineSource()
    try:
        while True:
            sys.stdout.write("> ")
            sys.stdout.flush()
            try:
                # Polled rather than a bare blocking get: a `queue.Queue.get()`
                # with no timeout is not interruptible by SIGINT on CPython, so
                # Ctrl-C at the bare prompt would be swallowed until the next
                # line arrived.
                line = None
                while True:
                    try:
                        line = source.read(timeout=0.2)
                        break
                    except queue.Empty:
                        continue
            except KeyboardInterrupt:
                # Ctrl-C at the bare prompt (no turn in flight) — redraw
                # the prompt rather than exiting the whole REPL, matching
                # ordinary interactive-shell behavior.
                typer.echo("")
                continue
            if line is None:
                typer.echo("")
                break
            stripped = line.strip()
            if not stripped:
                continue
            if stripped in ("/exit", "/quit"):
                break
            result = _send_turn(session_id, stripped, live_render=True, interactive=interactive, source=source)
            ...
```

(leave the rest of the loop body and the `finally` block exactly as they are).

`--once` needs no change: it calls `_send_turn` without `interactive`, which defaults to `False`.

- [ ] **Step 7: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_cli_chat.py tests/test_agent_stream_end_to_end.py -q`
Expected: PASS.

- [ ] **Step 8: Run the impacted lane**

Run: `scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add cli/commands/chat.py tests/test_cli_chat.py
git commit -m "feat(cli): the chat REPL renders and answers approval and question cards"
```

---

### Task 11: Documentation and the CHANGELOG fragment

**Files:**
- Modify: `docs/cli-chat-jsonl.md` — Command surface, stdin commands, stdout records, Client obligations, Golden transcripts
- Create: `changelog.d/agui-approvals.md`

**Interfaces:**
- Consumes: everything. Nothing consumes this.

- [ ] **Step 1: Document the new ops in `docs/cli-chat-jsonl.md`**

In the **stdin commands** table (`:115`), add four rows and amend `send`:

```markdown
| `send` | `input` (non-empty str), `interactive` (bool, default `false`) | one turn: `POST /sessions/{id}/messages`, streamed |
| `approve` | `request_id` (str), `decision` (`allow`\|`allow_session`\|`deny`) | answer a pending approval card: `POST /sessions/{id}/approvals/{request_id}` |
| `answer` | `request_id` (str), exactly one of `answers` (non-empty object) or `dismissed: true` | answer or dismiss a pending question card: `POST /sessions/{id}/questions/{request_id}` |
| `artifacts` | none | `GET /sessions/{id}/artifacts` |
```

Below that table, add:

```markdown
`interactive: true` tells the server this client can answer a card. Without it
(the default) an approval or an AskUserQuestion raised mid-turn is resolved
server-side as `unattended` — a deny — exactly as today, so a client that has
not implemented cards is never parked waiting for a human that does not exist.
`HELLO.capabilities` listing `approve`/`answer`/`artifacts` says the OPS are
available in this CLI, not that the client on the other end draws cards; that
claim is `interactive` on each `send`.

`approve` and `answer` run on the control lane (FIFO, never behind an upload)
with the `CANCEL_DEADLINE_S` deadline — a card the user already answered on
screen must not sit for a minute. `artifacts` runs on the `history` pool lane
with `HISTORY_DEADLINE_S` and returns the server's envelope verbatim.

An answer's `OP_RESULT` and the matching `APPROVAL_RESOLVED`/`QUESTION_RESOLVED`
`EVENT` arrive **in either order** and a client must tolerate both: the
`OP_RESULT` is an HTTP response on the control lane, the event rides the SSE
stream of the turn, and there is no ordering between two connections. Reconcile
by `request_id`; the event is the authoritative outcome, the `OP_RESULT` only
says what the server accepted.

`result.delivered` is **acceptance, not application**: the server took the
decision onto the runner's stdin or the cross-gateway control stream. It is
never proof a runner was still parked on that request. `outcome` is one of
`accepted_local`, `published`, `no_destination`, `failed`; a `failed` may carry
`reason: "unknown_request"` (the card was already resolved, or the id belongs
to the other card kind).

Artifacts are harvested by a detached server-side task AFTER the turn's `done`,
so there is no live "artifacts updated" event. Poll `artifacts` after `TURN_END`
with bounded backoff — 1, 2, 4, 8 s, then stop — and offer a manual refresh.
Two empty polls do not prove the turn produced nothing; discovery is eventual
by design.
```

In the **Command surface** and **stdout records** sections, add the new `OP_RESULT` shapes:

```markdown
| `OP_RESULT` (`approve`/`answer`) | `result: {delivered: bool, outcome: str}` | the answer route replied |
| `OP_RESULT` (`artifacts`) | `result: {data: [...], has_more: bool, next_cursor: str\|null}` | the artifact listing replied |
```

In **Client obligations**, add:

```markdown
- Tolerate the five card events (`APPROVAL_REQUEST`, `APPROVAL_RESOLVED`,
  `QUESTION_REQUEST`, `QUESTION_RESOLVED`, `CONFIRMATION_REQUIRED`) — none is
  terminal, and `CONFIRMATION_REQUIRED` is followed by the run's own
  `RUN_FINISHED`. Retire every outstanding card on any terminal event.
- Never send `interactive: true` unless you will actually render the cards and
  answer them: a card nobody answers parks the turn until the server-side
  timeout.
- Treat `RUN_ERROR.code` as informational and unstable. Tolerate unknown
  values; never infer execution state from one.
- Expect `: keepalive` SSE comment lines on the server stream. The CLI already
  drops them; they never appear as a record.
```

In **Golden transcripts**, add the two new fixtures and the documented gap:

```markdown
- `approval_allow.jsonl` — an interactive turn, an `APPROVAL_REQUEST`, an
  `approve` op, its `OP_RESULT`, the `APPROVAL_RESOLVED` event, `TURN_END`.
- `question_dismissed.jsonl` — same shape for a `QUESTION_REQUEST` dismissed
  with `{"dismissed": true}`.

There is deliberately **no** `approval_timeout_after_disconnect` fixture. The
outcome of a client disconnecting with a card pending is server-side and
time-dependent (the sink is pruned, attendance is re-derived, and an
API-origin session denies immediately as `unattended`), so a recorded
transcript would pin a race rather than a contract. The behavior is documented
here and asserted in `tests/test_chat_manager.py` instead.
```

- [ ] **Step 2: Write the CHANGELOG fragment**

Create `changelog.d/agui-approvals.md`:

```markdown
### Added
- **A turn driven over the agent-session API can now ask a human.** Approval
  cards, AskUserQuestion cards and the tool-call-budget confirmation reach
  `POST /api/v1/sessions/{id}/messages`' SSE stream as five new AG-UI events
  (`APPROVAL_REQUEST`, `APPROVAL_RESOLVED`, `QUESTION_REQUEST`,
  `QUESTION_RESOLVED`, `CONFIRMATION_REQUIRED`) once the caller opts in with
  `"interactive": true`; without it, nothing changes. Answer them with
  `POST /api/v1/sessions/{id}/approvals/{request_id}` or
  `.../questions/{request_id}`. See `docs/api-reference.md`.
- `agnes chat <slug>` prompts for an approval or a question inline while the
  turn keeps streaming — `[a]llow / [s]ession / [d]eny`, numbered question
  options, an empty line dismisses. Only on a real terminal, never with
  `--once`.
- `agnes chat --jsonl` gains `send {"interactive": true}` plus the `approve`,
  `answer` and `artifacts` ops, and lists them in `HELLO.capabilities`. The
  protocol major stays `1`. See `docs/cli-chat-jsonl.md`.

### Fixed
- A long agent-session turn no longer loses its exclusivity: the per-session
  turn lease is renewed every 60 s while the response is open (its TTL is
  wall-clock, and the runner's idle watchdog pauses while a human decides), and
  a failed renewal ends the stream with `RUN_ERROR{code: "lease_lost"}` instead
  of letting a second turn onto the same runner.
- An agent-session stream emits a `: keepalive` comment every 15 s and stretches
  its idle window while a card is pending, so a turn waiting on a person is no
  longer cut off as a wedged turn — nor left unbounded.
- A duplicate approval decision on the embedded engine no longer terminates the
  stream: the request id is claimed once, and a second decision for it is
  dropped instead of being posted upstream a second time.
- An answer that cannot be delivered to the engine now resolves its card BEFORE
  the terminal error, so the card is retired on screen instead of sitting there
  with live buttons over a tool call that will never be answered.
- `RUN_ERROR` carries the frame's `code` (falling back to its `kind`) instead of
  dropping both. Informational and unstable — clients must tolerate unknown
  values.
```

- [ ] **Step 3: Verify the docs gates**

Run: `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_api_docs_coverage.py tests/test_web_documentation_api.py -q`
Expected: PASS.

- [ ] **Step 4: Run the sync-map verifier and the fast lane**

```bash
scripts/verify_syncmap.py
AGNES_TEST_MAX_WORKERS=10 .venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```

Expected: clean, then PASS. Fix anything your diff touched; confirm anything else with `git stash` before writing it off as pre-existing.

- [ ] **Step 5: Commit**

```bash
git add docs/cli-chat-jsonl.md changelog.d/agui-approvals.md
git commit -m "docs(cli): approvals, questions and artifacts in machine mode"
```

---

## Out of scope (from the spec, do NOT build these)

- A pending-request registry or `GET /sessions/{id}/pending`.
- A harvest-generation marker on `GET /sessions/{id}`.
- A live artifact event.
- Slack/Telegram answering wiring.
- Desktop client cards (a separate spec reserves that UI).
- An MCP tool for either answer route — self-approval via MCP is authority widening (Decision 13).
