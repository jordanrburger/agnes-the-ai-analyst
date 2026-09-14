# CLI chat `--jsonl` session protocol Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give `agnes chat` a long-lived machine-readable mode (`--jsonl`) plus `--session` resume and `agnes chat sessions`, so a desktop client can run a real multi-turn agent session over the CLI without parsing terminal prose.

**Architecture:** One CLI process per session. A stdin reader thread parses JSON commands; a turn worker streams one SSE turn at a time through the existing `api_post_sse`; a control worker handles cancel/delete; a 2-thread pool handles upload/history. A single `Coordinator` owns one lock that is both the state lock and the stdout lock, so every admission decision and every terminal record are one critical section. Shutdown arms a hard `os._exit` timer before touching any lock. No server change.

**Tech Stack:** Python 3.12, Typer, httpx, `threading`, pytest (`CliRunner` for unit tests, a real `ThreadingHTTPServer` for subprocess tests).

**Spec:** `docs/superpowers/specs/2026-09-14-cli-chat-jsonl-session-protocol-design.md` — the plan argues from the spec; read both. Every record shape, code vocabulary, limit and state transition below is copied from the spec; when in doubt the spec wins.

## Global Constraints

- Protocol major: `1`. `HELLO.protocol == 1`.
- Limits: `stdin_line_bytes=1048576`, `history_messages=200`, `message_content_bytes=262144`, `event_payload_bytes=4194304`, startup queue 64, pool queue 8, pool size 2, cancel deadline 10 s, delete deadline 60 s, history deadline 60 s, upload deadline 600 s, hard shutdown deadline 2.0 s.
- Closed vocabularies (copy verbatim): `CLI_ERROR.code` = `bad_request, turn_in_flight, session_uncertain, session_archived, session_deleting, stale_target, cancel_pending, upload_failed, http_error, transport_error`; `bad_request.reason` = `line_too_long, invalid_utf8, not_json_object, missing_op_id, duplicate_op_id, unknown_op, missing_field, invalid_field, startup_queue_full, queue_full, closing`; `FATAL.code` = `startup_failed, protocol_unsupported, version_floor, redirect_hard_stop, broken_pipe, internal`; `CLI_EXIT.reason` = `exit, eof, deleted, sigint, sigterm, fatal`; `TURN_END.outcome` = `finished, run_error, http_error, transport_error, truncated, cancelled_locally`; `request_state` = `admitted, rejected, unknown`; `remote_state` = `stopped, not_started, unknown`.
- Exit codes: 0 `exit`/`eof`/`deleted` (1 when DELETE not confirmed), 130 `sigint`, 143 `sigterm`, `fatal`: 1 for `startup_failed`/`broken_pipe`/`internal`, 2 for `protocol_unsupported`/`version_floor`/`redirect_hard_stop`.
- `--once --json` output is byte-for-byte unchanged. Every existing test in `tests/test_cli_chat.py`, `tests/test_cli_client_sse.py`, `tests/test_agent_stream_end_to_end.py` must pass unchanged.
- No network or file I/O under the coordinator lock. Signal handlers set a flag only.
- Repo rules: no hardcoded magic numbers outside a constants block; CHANGELOG fragment in `changelog.d/`; no AI attribution in commits; vendor-agnostic wording; `python -m cli.main` is the CLI entrypoint for tests.
- Run tests with the project venv: `.venv/bin/pytest <paths> --tb=short -q`.

## File structure

| File | Responsibility |
|---|---|
| `cli/client.py` (modify `api_post_sse`) | SSE reader gains `with_ids` (yield `{"id","event"}`) and `on_headers` callback |
| `cli/commands/chat.py` (modify) | dispatcher forwards `--session`; `_repl` grows `--session/--jsonl/--protocol`, optional slug; `_iter_turn_events` extracted from `_send_turn`; `_open_session`/`_resume_session`; `_run_interactive(owned=)`; `sessions` subcommand |
| `cli/commands/chat_jsonl.py` (new) | the protocol: constants, record builders, stdin validation, `Coordinator` state machine, threads, shutdown, `run_jsonl(...)` entry |
| `tests/test_cli_client_sse.py` (extend) | `with_ids` / `on_headers` |
| `tests/test_cli_chat.py` (extend) | dispatcher, flags, `sessions`, extraction regression |
| `tests/test_cli_chat_jsonl_unit.py` (new) | validation precedence, record shapes, `classify_turn_end`, coordinator transitions with fake workers |
| `tests/chat_jsonl_fake_server.py` (new) | scriptable local HTTP server for the seven routes with `threading.Event` barriers |
| `tests/test_cli_chat_jsonl.py` (new) | subprocess tests over pipes |
| `tests/fixtures/chat_jsonl/*.jsonl` (new) | golden transcripts |
| `changelog.d/cli-chat-jsonl.md`, `clients/macos/README.md`, `docs/cli.md` | docs |

---

### Task 1: `api_post_sse` gains `with_ids` and `on_headers`

**Files:**
- Modify: `cli/client.py:607-668` (`api_post_sse`)
- Test: `tests/test_cli_client_sse.py`

**Interfaces:**
- Produces: `api_post_sse(path: str, json: dict | None = None, *, with_ids: bool = False, on_headers: Callable[[], None] | None = None) -> Iterator[dict]`. With `with_ids=True` each yielded item is `{"id": str | None, "event": <parsed payload>}`; `id` is the record's own `id:` line or `None`. `on_headers` is called once, right after the response status was checked to be < 400, before any event is yielded.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_cli_client_sse.py`, reuse its `_install_transport` and `_sse_response` helpers)

```python
class TestWithIdsAndHeaders:
    def test_with_ids_yields_id_and_event_and_resets_per_record(self, monkeypatch):
        body = (
            b"id: sess:1\nevent: RUN_STARTED\ndata: {\"type\": \"RUN_STARTED\"}\n\n"
            b"event: RUN_ERROR\ndata: {\"type\": \"RUN_ERROR\", \"code\": \"idle_timeout\"}\n\n"
        )
        _install_transport(monkeypatch, _sse_response(body))
        items = list(client_mod.api_post_sse("/x", json={}, with_ids=True))
        assert items == [
            {"id": "sess:1", "event": {"type": "RUN_STARTED"}},
            {"id": None, "event": {"type": "RUN_ERROR", "code": "idle_timeout"}},
        ]

    def test_default_shape_is_unchanged(self, monkeypatch):
        body = b"id: sess:1\ndata: {\"type\": \"RUN_STARTED\"}\n\n"
        _install_transport(monkeypatch, _sse_response(body))
        assert list(client_mod.api_post_sse("/x", json={})) == [{"type": "RUN_STARTED"}]

    def test_on_headers_fires_once_before_first_event(self, monkeypatch):
        body = b"data: {\"type\": \"RUN_STARTED\"}\n\ndata: {\"type\": \"RUN_FINISHED\"}\n\n"
        _install_transport(monkeypatch, _sse_response(body))
        seen: list[str] = []
        gen = client_mod.api_post_sse("/x", json={}, on_headers=lambda: seen.append("headers"))
        first = next(gen)
        assert seen == ["headers"]
        assert first == {"type": "RUN_STARTED"}
        list(gen)
        assert seen == ["headers"]

    def test_on_headers_not_called_on_http_error(self, monkeypatch):
        _install_transport(monkeypatch, _sse_response(b'{"detail": "x"}', status_code=409))
        seen: list[str] = []
        with pytest.raises(client_mod.ApiSseError):
            list(client_mod.api_post_sse("/x", json={}, on_headers=lambda: seen.append("h")))
        assert seen == []
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_cli_client_sse.py::TestWithIdsAndHeaders -q`
Expected: FAIL (`TypeError: ... unexpected keyword argument 'with_ids'`).

- [ ] **Step 3: Implement** in `cli/client.py`. Change the signature and the loop; keep everything else (timeouts, malformed counting, transport translation) as is:

```python
def api_post_sse(
    path: str,
    json: dict | None = None,
    *,
    with_ids: bool = False,
    on_headers: Callable[[], None] | None = None,
) -> Iterator[dict]:
    """... (keep the existing docstring, add:)

    ``with_ids=True`` yields ``{"id": <str|None>, "event": <payload>}``
    instead of the bare payload; ``id`` is the record's own ``id:`` line and
    is reset on every record boundary (never inherited). ``on_headers`` is
    invoked once, after the status check passed and before any event is
    yielded — the earliest proof the server admitted the request.
    """
    malformed_count = 0
    try:
        with (get_client(...) as client, client.stream("POST", path, json=json) as response):
            if response.status_code >= 400:
                ...  # unchanged
                raise ApiSseError(response.status_code, body)
            if on_headers is not None:
                on_headers()
            data_lines: list[str] = []
            record_id: str | None = None
            for line in response.iter_lines():
                if line == "":
                    if data_lines:
                        payload = "\n".join(data_lines)
                        data_lines = []
                        rid, record_id = record_id, None
                        try:
                            event = _json.loads(payload)
                        except ValueError:
                            malformed_count += 1
                            continue
                        yield {"id": rid, "event": event} if with_ids else event
                    else:
                        record_id = None
                    continue
                if line.startswith("id:"):
                    record_id = line[len("id:"):].removeprefix(" ") or None
                    continue
                if not line.startswith("data:"):
                    continue
                data_lines.append(line[len("data:"):].removeprefix(" "))
    ...
```

Add `from typing import Callable` to the imports if missing.

- [ ] **Step 4: Run the whole SSE test file**

Run: `.venv/bin/pytest tests/test_cli_client_sse.py tests/test_agent_stream_end_to_end.py -q`
Expected: all PASS (existing tests prove the default shape is unchanged).

- [ ] **Step 5: Commit**

```bash
git add cli/client.py tests/test_cli_client_sse.py
git commit -m "feat(cli): api_post_sse can yield SSE ids and signal response headers"
```

---

### Task 2: Extract `_iter_turn_events`, session helpers, `owned` cleanup policy

**Files:**
- Modify: `cli/commands/chat.py:399-618` (`TurnResult`, `_send_turn`), `:620-663` (`_run_interactive`), `:706-720` (session creation in `_repl`)
- Test: `tests/test_cli_chat.py` (existing tests must pass unchanged; add two)

**Interfaces:**
- Produces:
  - `_iter_turn_events(session_id: str, text: str, *, with_ids: bool = False, on_headers=None) -> Iterator[dict]` — thin wrapper: `return api_post_sse(f"/api/v1/sessions/{session_id}/messages", json={"input": text}, with_ids=with_ids, on_headers=on_headers)`. It exists so both renderers import one name and tests patch one name (`cli.commands.chat.api_post_sse` keeps working because the wrapper resolves the module global at call time).
  - `_open_session(slug: str) -> tuple[str, None] | tuple[None, tuple[int, Any, str]]` — returns `(session_id, None)` on 201, else `(None, (status, body, rendered_message))` where `rendered_message` already includes the 404 hint.
  - `_resume_session(session_id: str) -> tuple[dict, None] | tuple[None, tuple[int, Any, str]]` — `GET /api/v1/sessions/{id}`; on 200 returns the JSON body.
  - `_run_interactive(session_id: str, label: str, *, owned: bool) -> None` — deletes the session on exit only when `owned`.
  - `_render_session_error(status, body) -> str` — the existing `render_error` + the 404 hint, shared.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_cli_chat.py`)

```python
class TestSessionHelpers:
    def test_open_session_returns_id(self):
        with patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "s1"})):
            assert chat_mod._open_session("bot") == ("s1", None)

    def test_open_session_404_includes_agent_list_hint(self):
        with patch("cli.commands.chat.api_post", return_value=_resp(404, {"detail": {"code": "agent_not_found"}})):
            sid, err = chat_mod._open_session("bot")
        assert sid is None
        status, _body, msg = err
        assert status == 404 and "agnes agent list" in msg

    def test_resume_session_returns_body(self):
        body = {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": []}
        with patch("cli.commands.chat.api_get", return_value=_resp(200, body)) as g:
            assert chat_mod._resume_session("s1") == (body, None)
        assert g.call_args.args[0] == "/api/v1/sessions/s1"

    def test_interactive_resume_does_not_delete_on_exit(self):
        with (
            patch("cli.commands.chat.api_get", return_value=_resp(200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": []})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete") as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "--session", "s1"], input="hello\n/exit\n")
        assert result.exit_code == 0, result.output
        assert "Hello world" in result.output
        mock_delete.assert_not_called()
```

(The last test also needs Task 3's dispatcher; keep it failing until Task 3 and mark it `@pytest.mark.xfail(strict=True, reason="Task 3")` for this commit, remove the marker in Task 3.)

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cli_chat.py::TestSessionHelpers -q` — expected FAIL (`AttributeError: _open_session`).

- [ ] **Step 3: Implement** in `cli/commands/chat.py`:

```python
def _render_session_error(status: int, body: Any) -> str:
    msg = render_error(status, body)
    if status == 404:
        msg += "\n  List your agents with: agnes agent list"
    return msg


def _open_session(slug: str):
    resp = api_post(f"/api/v1/agents/{slug}/sessions", json={})
    if resp.status_code == 201:
        return resp.json()["session_id"], None
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    return None, (resp.status_code, body, _render_session_error(resp.status_code, body))


def _resume_session(session_id: str):
    resp = api_get(f"/api/v1/sessions/{session_id}")
    if resp.status_code == 200:
        return resp.json(), None
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    msg = render_error(resp.status_code, body)
    if resp.status_code == 404:
        msg += (
            "\n  Session unavailable: it does not exist, is not yours, has no agent, "
            "or its agent was deleted. See: agnes chat sessions"
        )
    return None, (resp.status_code, body, msg)


def _iter_turn_events(session_id: str, text: str, *, with_ids: bool = False, on_headers=None):
    return api_post_sse(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": text},
        with_ids=with_ids,
        on_headers=on_headers,
    )
```

In `_send_turn`, replace `gen = api_post_sse(f"/api/v1/sessions/{session_id}/messages", json={"input": text})` with `gen = _iter_turn_events(session_id, text)`. Change `_run_interactive(session_id: str, slug: str)` to `_run_interactive(session_id: str, label: str, *, owned: bool)` and guard the `finally`: `if owned: _best_effort_delete_session(session_id)`. In `_repl` replace the inline POST block with:

```python
    session_id, err = _open_session(slug)
    if err is not None:
        typer.echo(err[2], err=True)
        raise typer.Exit(1)
    if once is None:
        _run_interactive(session_id, slug, owned=True)
        return
```

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_cli_chat.py tests/test_agent_stream_end_to_end.py -q` — expected: all PASS except the one xfail.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/chat.py tests/test_cli_chat.py
git commit -m "refactor(cli): share session open/resume and turn iteration between chat renderers"
```

---

### Task 3: Dispatcher, `_repl` flags, `sessions` subcommand

**Files:**
- Modify: `cli/commands/chat.py:53-81` (`_ChatGroup.parse_args`), `:84-100` (epilog), `:666-760` (`_repl`), add `sessions` command after `chat_upload`
- Test: `tests/test_cli_chat.py`

**Interfaces:**
- Produces: `_repl(slug: Optional[str] = Argument(None), once, as_json, session: Optional[str] = Option(None, "--session"), jsonl: bool = Option(False, "--jsonl"), protocol: Optional[int] = Option(None, "--protocol"))`. When `jsonl` it calls `run_jsonl(slug=slug, session_id=session, expected_protocol=protocol)` from `cli.commands.chat_jsonl` (Task 4 creates it; until then import lazily inside the branch and let the test for `--jsonl` come in Task 4).
- Consumes: Task 2 helpers.

- [ ] **Step 1: Write the failing tests**

```python
class TestDispatchAndFlags:
    def test_leading_session_option_is_forwarded_to_repl(self):
        with (
            patch("cli.commands.chat.api_get", return_value=_resp(200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": []})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete") as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "--session=s1"], input="hi\n/exit\n")
        assert result.exit_code == 0, result.output
        mock_delete.assert_not_called()

    @pytest.mark.parametrize("argv", [
        ["chat", "bot", "--session", "s1"],
        ["chat", "--agent", "bot", "--session", "s1"],
        ["chat", "bot", "--jsonl", "--once", "x"],
        ["chat", "bot", "--jsonl", "--json"],
        ["chat", "bot", "--protocol", "1"],
        ["chat"],
    ])
    def test_invalid_flag_combinations_exit_2(self, argv):
        result = runner.invoke(app, argv)
        assert result.exit_code == 2, result.output

    def test_jsonl_with_once_message(self):
        result = runner.invoke(app, ["chat", "bot", "--jsonl", "--once", "x"])
        assert "--jsonl cannot be combined with --once or --json." in _clean(result.output)


SESSION_ROWS = [
    {"id": "s-pinned", "surface": "web", "title": "Pinned one", "started_at": "2026-09-01T10:00:00+00:00",
     "last_message_at": "2026-09-02T10:00:00+00:00", "message_count": 4, "paused": False, "agent_id": "a1",
     "pinned": True, "pinned_at": "2026-09-03T00:00:00+00:00"},
    {"id": "s-web", "surface": "web", "title": "No agent", "started_at": "2026-09-05T10:00:00+00:00",
     "last_message_at": "2026-09-05T10:05:00+00:00", "message_count": 2, "paused": False, "agent_id": None,
     "pinned": False, "pinned_at": None},
    {"id": "s-api", "surface": "api", "title": None, "started_at": "2026-09-04T10:00:00+00:00",
     "last_message_at": None, "message_count": 0, "paused": True, "agent_id": "a1",
     "pinned": False, "pinned_at": None},
]


class TestSessionsCommand:
    def test_json_prints_server_rows_verbatim(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)) as g:
            result = runner.invoke(app, ["chat", "sessions", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.output) == SESSION_ROWS
        assert g.call_args.args[0] == "/api/chat/sessions"

    def test_limit_slices_client_side_in_server_order(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)):
            result = runner.invoke(app, ["chat", "sessions", "--json", "--limit", "2"])
        assert [r["id"] for r in json.loads(result.output)] == ["s-pinned", "s-web"]

    def test_human_output_has_columns_and_source_trailer(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)):
            result = runner.invoke(app, ["chat", "sessions"])
        out = _clean(result.output)
        assert "ID" in out and "AGENT_ID" in out and "TITLE" in out and "SURFACE" in out
        assert "s-web" in out and "(none)" in out  # agent_id null rendered as (none)
        assert out.rstrip().endswith("source: server")

    def test_empty_hints_next_step(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, [])):
            result = runner.invoke(app, ["chat", "sessions"])
        assert "agnes chat <slug>" in _clean(result.output)

    def test_agent_named_sessions_is_reachable_via_agent_flag(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "s1"})) as p,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "--agent", "sessions"], input="/exit\n")
        assert result.exit_code == 0
        assert p.call_args.args[0] == "/api/v1/agents/sessions/sessions"
```

Remove the `xfail` marker from Task 2's `test_interactive_resume_does_not_delete_on_exit`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cli_chat.py -q -k "Dispatch or Sessions or resume"` — expected FAIL.

- [ ] **Step 3: Implement.** Dispatcher:

```python
    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:
        if args and (args[0] == "--agent" or args[0].startswith("--agent=")):
            ...  # unchanged
            return super().parse_args(ctx, ["_repl", slug, *rest])
        if args and (args[0] == "--session" or args[0].startswith("--session=")):
            # Same escape-hatch shape as --agent: forwarded before subcommand
            # resolution so a resume can never be shadowed by a subcommand name.
            if args[0] == "--session":
                if len(args) < 2:
                    typer.echo("Error: --session requires a session id.", err=True)
                    raise typer.Exit(2)
                sid, rest = args[1], args[2:]
            else:
                sid, rest = args[0][len("--session=") :], args[1:]
            return super().parse_args(ctx, ["_repl", "--session", sid, *rest])
        if args and args[0] not in self.commands and not args[0].startswith("-"):
            args = ["_repl", *args]
        return super().parse_args(ctx, args)
```

`_repl` signature and validation (replace the current `if as_json and once is None` block):

```python
@chat_app.command("_repl", hidden=True)
def _repl(
    slug: Optional[str] = typer.Argument(None, help="..."),
    once: Optional[str] = typer.Option(None, "--once", help="..."),
    as_json: bool = typer.Option(False, "--json", help="..."),
    session: Optional[str] = typer.Option(None, "--session", help="Resume an existing session by id (see `agnes chat sessions`)."),
    jsonl: bool = typer.Option(False, "--jsonl", help="Machine mode: JSON commands on stdin, JSON records on stdout, one per line. For clients, not people."),
    protocol: Optional[int] = typer.Option(None, "--protocol", help="With --jsonl: the protocol major the client expects; a mismatch is refused before any network call."),
) -> None:
    if (slug is None) == (session is None):
        typer.echo("Error: give exactly one of an agent slug or --session <id>.", err=True)
        raise typer.Exit(2)
    if jsonl and (once is not None or as_json):
        typer.echo("Error: --jsonl cannot be combined with --once or --json.", err=True)
        raise typer.Exit(2)
    if protocol is not None and not jsonl:
        typer.echo("Error: --protocol only applies together with --jsonl.", err=True)
        raise typer.Exit(2)
    if as_json and once is None:
        typer.echo("Error: --json only applies together with --once.", err=True)
        raise typer.Exit(2)
    if session is not None and once is not None:
        typer.echo("Error: --once cannot be combined with --session.", err=True)
        raise typer.Exit(2)

    if jsonl:
        from cli.commands.chat_jsonl import run_jsonl  # local import: the module pulls in threading machinery the REPL never needs
        raise typer.Exit(run_jsonl(slug=slug, session_id=session, expected_protocol=protocol))

    if session is not None:
        body, err = _resume_session(session)
        if err is not None:
            typer.echo(err[2], err=True)
            raise typer.Exit(1)
        _run_interactive(session, f"session {session}", owned=False)
        return

    session_id, err = _open_session(slug)
    ...  # Task 2 shape, owned=True
```

`sessions` command (place after `chat_upload`):

```python
@chat_app.command("sessions")
def chat_sessions(
    limit: Optional[int] = typer.Option(None, "--limit", min=1, help="Show at most N rows (client-side slice in server order: pinned first, then recency)."),
    as_json: bool = typer.Option(False, "--json", help="Print the server rows verbatim as a JSON array."),
) -> None:
    """List your conversations (GET /api/chat/sessions), the same rows the web history rail shows.

    Rows with agent_id null are web conversations without an agent; they
    cannot be resumed with `agnes chat --session` yet. An agent literally
    named 'sessions' is addressed with `agnes chat --agent sessions`.
    """
    resp = api_get("/api/chat/sessions")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if limit is not None:
        rows = rows[:limit]
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No conversations yet. Start one with: agnes chat <slug>")
        typer.echo("source: server")
        return
    typer.echo(f"{'ID':<36}  {'AGENT_ID':<36}  {'LAST MESSAGE':<25}  {'MSGS':>4}  {'SURFACE':<8}  TITLE")
    for r in rows:
        typer.echo(
            f"{r.get('id', ''):<36}  {(r.get('agent_id') or '(none)'):<36}  "
            f"{(r.get('last_message_at') or '-'):<25}  {r.get('message_count', 0):>4}  "
            f"{r.get('surface', ''):<8}  {r.get('title') or '(untitled)'}"
        )
    typer.echo("source: server")
```

Update the group epilog with the two new lines (`agnes chat --session <id>`, `agnes chat sessions`).

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_cli_chat.py -q` — expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/chat.py tests/test_cli_chat.py
git commit -m "feat(cli): agnes chat --session resume and agnes chat sessions listing"
```

---

### Task 4: `chat_jsonl.py` pure core: constants, records, stdin validation, turn classification

**Files:**
- Create: `cli/commands/chat_jsonl.py`
- Test: `tests/test_cli_chat_jsonl_unit.py`

**Interfaces (all in `cli/commands/chat_jsonl.py`):**
- Constants block `LIMITS = {"stdin_line_bytes": 1024 * 1024, "history_messages": 200, "message_content_bytes": 256 * 1024, "event_payload_bytes": 4 * 1024 * 1024}`, `PROTOCOL = 1`, `STARTUP_QUEUE_MAX = 64`, `POOL_QUEUE_MAX = 8`, `POOL_SIZE = 2`, `CANCEL_DEADLINE_S = 10.0`, `DELETE_DEADLINE_S = 60.0`, `HISTORY_DEADLINE_S = 60.0`, `UPLOAD_DEADLINE_S = 600.0`, `HARD_EXIT_S = 2.0`, `CAPABILITIES = ["send", "cancel", "upload", "history", "delete", "exit"]`. Deadlines are overridable via env `AGNES_CHAT_JSONL_<NAME>` (read once at import through a `_env_float(name, default)` helper) so subprocess tests can shorten them.
- `class Command(NamedTuple)`: `op: str`, `op_id: str`, `fields: dict`.
- `class Rejected(NamedTuple)`: `reason: str`, `op_id: str | None`, `rejected_op_id: str | None`, `message: str`.
- `parse_command(raw: bytes, seen_op_ids: set[str]) -> Command | Rejected` — validation precedence exactly: length → UTF-8 → JSON object → `op_id` present (non-empty str) → unique (adds to `seen_op_ids` when accepted at this stage, valid or not afterwards) → `op` known → required fields present, right type, non-empty. `send` needs `input: str`; `cancel` needs `target_op_id: str`; `upload` needs `path: str`, optional `kind` in `{data, image, document}` (default `data`), optional `as_table: str`; `history`, `delete`, `exit` need nothing. Unknown fields ignored.
- Record builders returning `dict`: `hello(cli_version)`, `session_record(session_id, agent_id, agent_slug, state, resumed, messages, history_truncated)`, `event_record(op_id, sse_id, event)`, `turn_end(op_id, outcome, request_state, remote_state, stream_complete, dropped_records, error)`, `op_result(op_id, op, result)`, `cli_error(op_id, op, code, message, **extra)`, `fatal(code, message, **extra)`, `cli_exit(reason, exit_code, session_id)`.
- `cap_messages(messages: list[dict]) -> tuple[list[dict], bool]` — keeps the last `history_messages`, cuts `content` above `message_content_bytes` (UTF-8 bytes) and sets `content_truncated: True` on that item; returns `(items, truncated_flag)`.
- `cap_event(event: dict) -> tuple[dict, bool]` — if `json.dumps(event, ensure_ascii=False)` exceeds `event_payload_bytes` returns `({"type": event.get("type"), "truncated": True, "bytes": n}, True)`.
- `classify_turn_end(*, terminal: dict | None, admitted: bool, http_error: tuple[int, Any] | None, transport_error: Exception | None, closing: bool) -> tuple[str, str, str, dict | None]` returning `(outcome, request_state, remote_state, error)` per the spec table.
- `serialize(record: dict) -> bytes` — `json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"`.

- [ ] **Step 1: Write the failing tests** (`tests/test_cli_chat_jsonl_unit.py`)

```python
from __future__ import annotations

import json

import pytest

import cli.commands.chat_jsonl as j
from cli.client import AgnesTransportError


class TestParseCommand:
    def _ok(self, line: str, seen=None):
        r = j.parse_command(line.encode(), seen if seen is not None else set())
        assert isinstance(r, j.Command), r
        return r

    def _bad(self, raw: bytes, seen=None):
        r = j.parse_command(raw, seen if seen is not None else set())
        assert isinstance(r, j.Rejected), r
        return r

    def test_send_ok(self):
        c = self._ok('{"op":"send","op_id":"a","input":"hi","extra":1}')
        assert c == j.Command("send", "a", {"input": "hi"})

    def test_upload_defaults_kind(self):
        c = self._ok('{"op":"upload","op_id":"u","path":"/tmp/x.csv"}')
        assert c.fields == {"path": "/tmp/x.csv", "kind": "data", "as_table": None}

    def test_precedence_line_too_long_before_json(self):
        raw = b"x" * (j.LIMITS["stdin_line_bytes"] + 1)
        r = self._bad(raw)
        assert (r.reason, r.op_id) == ("line_too_long", None)

    def test_invalid_utf8(self):
        assert self._bad(b'{"op":"send","op_id":"a","input":"\xff"}').reason == "invalid_utf8"

    @pytest.mark.parametrize("raw,reason", [
        (b"[1]", "not_json_object"),
        (b"not json", "not_json_object"),
        (b'{"op":"send"}', "missing_op_id"),
        (b'{"op":"send","op_id":""}', "missing_op_id"),
        (b'{"op":"send","op_id":3}', "missing_op_id"),
        (b'{"op":"nope","op_id":"a"}', "unknown_op"),
        (b'{"op":"send","op_id":"a"}', "missing_field"),
        (b'{"op":"send","op_id":"a","input":""}', "invalid_field"),
        (b'{"op":"send","op_id":"a","input":5}', "invalid_field"),
        (b'{"op":"cancel","op_id":"a"}', "missing_field"),
        (b'{"op":"upload","op_id":"a","path":"p","kind":"zip"}', "invalid_field"),
    ])
    def test_reasons(self, raw, reason):
        assert self._bad(raw).reason == reason

    def test_duplicate_op_id_is_uncorrelated_and_names_the_duplicate(self):
        seen = set()
        self._ok('{"op":"history","op_id":"h1"}', seen)
        r = self._bad(b'{"op":"history","op_id":"h1"}', seen)
        assert (r.reason, r.op_id, r.rejected_op_id) == ("duplicate_op_id", None, "h1")

    def test_invalid_command_still_consumes_its_op_id(self):
        seen = set()
        self._bad(b'{"op":"nope","op_id":"z"}', seen)
        assert self._bad(b'{"op":"history","op_id":"z"}', seen).reason == "duplicate_op_id"

    def test_unknown_op_error_is_correlated(self):
        assert self._bad(b'{"op":"nope","op_id":"z"}').op_id == "z"


class TestRecords:
    def test_hello_shape(self):
        h = j.hello("0.90.0")
        assert h["type"] == "HELLO" and h["op_id"] is None and h["protocol"] == 1
        assert h["capabilities"] == j.CAPABILITIES and h["limits"] == j.LIMITS

    def test_serialize_one_line_no_ascii_escape(self):
        b = j.serialize(j.event_record("s", None, {"type": "TEXT_MESSAGE_CONTENT", "delta": "ř\nx"}))
        assert b.endswith(b"\n") and b.count(b"\n") == 1 and "ř".encode() in b

    def test_cap_messages(self):
        big = "x" * (j.LIMITS["message_content_bytes"] + 1)
        msgs = [{"id": str(i), "role": "user", "content": "m", "tool_calls": None, "created_at": "t"} for i in range(250)]
        msgs[-1]["content"] = big
        out, truncated = j.cap_messages(msgs)
        assert truncated and len(out) == 200 and out[0]["id"] == "50"
        assert out[-1]["content_truncated"] is True and len(out[-1]["content"].encode()) <= j.LIMITS["message_content_bytes"]

    def test_cap_event(self):
        ev = {"type": "TOOL_CALL_END", "result": "y" * (j.LIMITS["event_payload_bytes"] + 10)}
        out, dropped = j.cap_event(ev)
        assert dropped and out["type"] == "TOOL_CALL_END" and out["truncated"] is True and out["bytes"] > j.LIMITS["event_payload_bytes"]


class TestClassifyTurnEnd:
    def c(self, **kw):
        base = dict(terminal=None, admitted=False, http_error=None, transport_error=None, closing=False)
        base.update(kw)
        return j.classify_turn_end(**base)

    def test_finished(self):
        assert self.c(terminal={"type": "RUN_FINISHED"}, admitted=True)[:3] == ("finished", "admitted", "stopped")

    @pytest.mark.parametrize("code", ["cancelled", "idle_timeout", None])
    def test_run_error_is_unknown(self, code):
        ev = {"type": "RUN_ERROR", "message": "m"} | ({"code": code} if code else {})
        out, rs, rem, err = self.c(terminal=ev, admitted=True)
        assert (out, rs, rem) == ("run_error", "admitted", "unknown") and err["message"] == "m"

    def test_409_rejected_not_started(self):
        out, rs, rem, err = self.c(http_error=(409, {"detail": {"code": "turn_in_flight"}}))
        assert (out, rs, rem, err["status"]) == ("http_error", "rejected", "not_started", 409)

    @pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 429])
    def test_other_4xx_rejected(self, status):
        assert self.c(http_error=(status, {}))[:3] == ("http_error", "rejected", "not_started")

    @pytest.mark.parametrize("status", [500, 502, 503, 504])
    def test_5xx_unknown(self, status):
        assert self.c(http_error=(status, "gateway"))[:3] == ("http_error", "unknown", "unknown")

    def test_non_json_body_is_wrapped_as_text(self):
        assert self.c(http_error=(502, "<html>bad</html>"))[3]["body"] == {"text": "<html>bad</html>"}

    def test_transport_before_headers(self):
        exc = AgnesTransportError("boom", user_message="boom", hint=None)
        assert self.c(transport_error=exc, admitted=False)[:3] == ("transport_error", "unknown", "unknown")

    def test_transport_after_headers(self):
        exc = AgnesTransportError("boom", user_message="boom", hint=None)
        assert self.c(transport_error=exc, admitted=True)[:3] == ("transport_error", "admitted", "unknown")

    def test_truncated(self):
        assert self.c(terminal=None, admitted=True)[:3] == ("truncated", "admitted", "unknown")

    @pytest.mark.parametrize("admitted,expected", [(True, "admitted"), (False, "unknown")])
    def test_closing(self, admitted, expected):
        assert self.c(closing=True, admitted=admitted)[:3] == ("cancelled_locally", expected, "unknown")
```

Check `AgnesTransportError`'s constructor in `cli/client.py` before writing the test (`grep -n "class AgnesTransportError" -A12 cli/client.py`) and adapt the two `exc = ...` lines to its real signature.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cli_chat_jsonl_unit.py -q` — expected FAIL (module missing).

- [ ] **Step 3: Implement** `cli/commands/chat_jsonl.py` (module docstring: what the protocol is, pointer to the spec, the "cannot prove no running execution" caveat). Core pieces:

```python
from __future__ import annotations

import json
import os
from typing import Any, NamedTuple, Optional

PROTOCOL = 1
LIMITS = {
    "stdin_line_bytes": 1024 * 1024,
    "history_messages": 200,
    "message_content_bytes": 256 * 1024,
    "event_payload_bytes": 4 * 1024 * 1024,
}
CAPABILITIES = ["send", "cancel", "upload", "history", "delete", "exit"]
STARTUP_QUEUE_MAX = 64
POOL_QUEUE_MAX = 8
POOL_SIZE = 2


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(f"AGNES_CHAT_JSONL_{name}")
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


CANCEL_DEADLINE_S = _env_float("CANCEL_DEADLINE_S", 10.0)
DELETE_DEADLINE_S = _env_float("DELETE_DEADLINE_S", 60.0)
HISTORY_DEADLINE_S = _env_float("HISTORY_DEADLINE_S", 60.0)
UPLOAD_DEADLINE_S = _env_float("UPLOAD_DEADLINE_S", 600.0)
HARD_EXIT_S = _env_float("HARD_EXIT_S", 2.0)

_KINDS = {"data", "image", "document"}


class Command(NamedTuple):
    op: str
    op_id: str
    fields: dict


class Rejected(NamedTuple):
    reason: str
    op_id: Optional[str]
    rejected_op_id: Optional[str]
    message: str


def parse_command(raw: bytes, seen_op_ids: set[str]) -> Command | Rejected:
    if len(raw) > LIMITS["stdin_line_bytes"]:
        return Rejected("line_too_long", None, None, "stdin line exceeds stdin_line_bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return Rejected("invalid_utf8", None, None, "stdin line is not valid UTF-8")
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
    if not isinstance(obj, dict):
        return Rejected("not_json_object", None, None, "stdin line is not a JSON object")
    op_id = obj.get("op_id")
    if not isinstance(op_id, str) or not op_id:
        return Rejected("missing_op_id", None, None, "op_id must be a non-empty string")
    if op_id in seen_op_ids:
        return Rejected("duplicate_op_id", None, op_id, f"op_id {op_id!r} was already used")
    seen_op_ids.add(op_id)
    op = obj.get("op")
    if op not in CAPABILITIES:
        return Rejected("unknown_op", op_id, None, f"unknown op {op!r}")
    fields: dict[str, Any] = {}
    if op == "send":
        v = obj.get("input")
        if v is None:
            return Rejected("missing_field", op_id, None, "send requires input")
        if not isinstance(v, str) or not v:
            return Rejected("invalid_field", op_id, None, "input must be a non-empty string")
        fields["input"] = v
    elif op == "cancel":
        v = obj.get("target_op_id")
        if v is None:
            return Rejected("missing_field", op_id, None, "cancel requires target_op_id")
        if not isinstance(v, str) or not v:
            return Rejected("invalid_field", op_id, None, "target_op_id must be a non-empty string")
        fields["target_op_id"] = v
    elif op == "upload":
        p = obj.get("path")
        if p is None:
            return Rejected("missing_field", op_id, None, "upload requires path")
        if not isinstance(p, str) or not p:
            return Rejected("invalid_field", op_id, None, "path must be a non-empty string")
        kind = obj.get("kind", "data")
        if kind not in _KINDS:
            return Rejected("invalid_field", op_id, None, f"kind must be one of {sorted(_KINDS)}")
        as_table = obj.get("as_table")
        if as_table is not None and (not isinstance(as_table, str) or not as_table):
            return Rejected("invalid_field", op_id, None, "as_table must be a non-empty string")
        fields.update(path=p, kind=kind, as_table=as_table)
    return Command(op, op_id, fields)
```

Record builders are plain dict literals following the spec tables (`"op_id": None` on `HELLO`, `SESSION`, `FATAL`, `CLI_EXIT`). `classify_turn_end`:

```python
def classify_turn_end(*, terminal, admitted, http_error, transport_error, closing):
    if closing:
        return "cancelled_locally", ("admitted" if admitted else "unknown"), "unknown", None
    if http_error is not None:
        status, body = http_error
        err = {"status": status, "body": body if isinstance(body, (dict, list)) else {"text": str(body)[:4096]}}
        if status == 409 or 400 <= status < 500:
            return "http_error", "rejected", "not_started", err
        return "http_error", "unknown", "unknown", err
    if transport_error is not None:
        err = {"message": getattr(transport_error, "user_message", str(transport_error)),
               "hint": getattr(transport_error, "hint", None)}
        return "transport_error", ("admitted" if admitted else "unknown"), "unknown", err
    if terminal is None:
        return "truncated", "admitted", "unknown", {"message": "the event stream ended without RUN_FINISHED or RUN_ERROR"}
    if terminal.get("type") == "RUN_FINISHED":
        return "finished", "admitted", "stopped", None
    return "run_error", "admitted", "unknown", {"message": terminal.get("message") or "run error", "code": terminal.get("code")}
```

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_cli_chat_jsonl_unit.py -q` — expected PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/chat_jsonl.py tests/test_cli_chat_jsonl_unit.py
git commit -m "feat(cli): chat --jsonl protocol core: records, stdin validation, turn classification"
```

---

### Task 5: `Coordinator` state machine, output, turn worker, cancel

**Files:**
- Modify: `cli/commands/chat_jsonl.py`
- Test: `tests/test_cli_chat_jsonl_unit.py`

**Interfaces:**
- `class Output`: `__init__(self, stream: BinaryIO)`; `write(record: dict) -> None` (serialize + write + flush; raises `BrokenPipeError` through). Injected so tests use `io.BytesIO`.
- `class Coordinator`:
  - `__init__(self, *, output: Output, session_id: str, turn_runner: Callable[["Coordinator", str, str], None], control_runner: Callable[[Callable[[], None]], None], archived: bool = False)`. `turn_runner(coord, op_id, text)` is what a `send` starts on a new daemon thread (the real one is `run_turn` below; tests pass a fake). `control_runner(fn)` executes `fn` on the control worker (tests call it inline).
  - `lock: threading.Lock` — the one state+stdout lock.
  - `phase: str` in `{"idle","turn:starting","turn:running","deleting","closing"}`; `generation: int`; `current_op_id: str | None`; `uncertain_op_id: str | None`; `pending_cancel: dict | None` with keys `op_id, target_gen, dispatched: bool, resolved: bool`; `consumed: set[str]` (op_ids whose terminal record was written).
  - `emit(record) -> None` — takes `lock`, drops the record if `phase == "closing"` and the record is an `EVENT`, otherwise writes. `emit_locked(record)` for callers already holding `lock`.
  - `handle(cmd: Command) -> None` — dispatch for `send`, `cancel`, `history`, `upload`, `delete`, `exit` (`history`/`upload`/`delete`/`exit` wired in Task 6; this task implements `send` and `cancel`, and makes the others raise `NotImplementedError` so Task 6 replaces them).
  - Callbacks used by the turn worker: `turn_headers(op_id)`, `turn_event(op_id, sse_id, event)`, `turn_done(op_id, *, terminal, http_error, transport_error, dropped_records)`; each is a no-op if `op_id` is not the current turn (late worker).
  - `resolve_cancel_locked(request_sent: bool, applied: bool | None)` and `stale_cancel_locked(op_id)` write the `OP_RESULT`/`CLI_ERROR stale_target` once.
- `run_turn(coord: Coordinator, op_id: str, text: str) -> None` — the real worker body: `for item in _iter_turn_events(coord.session_id, text, with_ids=True, on_headers=lambda: coord.turn_headers(op_id))`, cap each event, forward via `turn_event`, stop after a terminal type, call `turn_done` exactly once from a `finally` shaped block; catches `ApiSseError` → `http_error`, `AgnesTransportError` → `transport_error`, `BaseException` → `coord.fatal_from_worker(exc)` (Task 6 defines it; here it re-raises).

- [ ] **Step 1: Write the failing tests**

```python
import io
import threading


def _coord(**kw):
    out = io.BytesIO()
    calls = []
    def fake_turn(coord, op_id, text):
        calls.append(("turn", op_id, text))
    def inline_control(fn):
        fn()
    c = j.Coordinator(output=j.Output(out), session_id="s1", turn_runner=fake_turn,
                      control_runner=inline_control, **kw)
    return c, out, calls


def _records(out: io.BytesIO) -> list[dict]:
    return [json.loads(line) for line in out.getvalue().splitlines()]


class TestCoordinatorSend:
    def test_send_is_admitted_and_starts_turn(self):
        c, out, calls = _coord()
        c.handle(j.Command("send", "t1", {"input": "hi"}))
        assert calls == [("turn", "t1", "hi")]
        assert c.phase == "turn:starting" and c.current_op_id == "t1"

    def test_second_send_during_turn_is_refused_locally(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("send", "t2", {"input": "b"}))
        r = _records(out)
        assert r[-1]["type"] == "CLI_ERROR" and r[-1]["code"] == "turn_in_flight" and r[-1]["op_id"] == "t2"

    def test_full_turn_emits_events_then_turn_end_and_returns_idle(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        assert c.phase == "turn:running"
        c.turn_event("t1", "s:1", {"type": "RUN_STARTED"})
        c.turn_event("t1", None, {"type": "TEXT_MESSAGE_CONTENT", "delta": "x"})
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        r = _records(out)
        assert [x["type"] for x in r] == ["EVENT", "EVENT", "TURN_END"]
        assert r[0] == {"type": "EVENT", "op_id": "t1", "sse_id": "s:1", "event": {"type": "RUN_STARTED"}}
        assert r[-1]["outcome"] == "finished" and r[-1]["stream_complete"] is True and r[-1]["remote_state"] == "stopped"
        assert c.phase == "idle" and c.uncertain_op_id is None

    def test_dropped_records_flag_stream_incomplete(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=2)
        te = _records(out)[-1]
        assert te["stream_complete"] is False and te["dropped_records"] == 2

    def test_unknown_remote_state_marks_uncertain_and_blocks_send(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        c.turn_done("t1", terminal={"type": "RUN_ERROR", "message": "x", "code": "idle_timeout"}, http_error=None, transport_error=None, dropped_records=0)
        assert c.uncertain_op_id == "t1"
        c.handle(j.Command("send", "t2", {"input": "b"}))
        r = _records(out)[-1]
        assert r["code"] == "session_uncertain" and r["uncertain_op_id"] == "t1"

    def test_409_is_rejected_not_uncertain(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_done("t1", terminal=None, http_error=(409, {"detail": {"code": "turn_in_flight"}}), transport_error=None, dropped_records=0)
        te = _records(out)[-1]
        assert (te["outcome"], te["request_state"], te["remote_state"]) == ("http_error", "rejected", "not_started")
        assert c.uncertain_op_id is None and c.phase == "idle"

    def test_archived_session_refuses_send(self):
        c, out, calls = _coord(archived=True)
        c.handle(j.Command("send", "t1", {"input": "a"}))
        assert calls == [] and _records(out)[-1]["code"] == "session_archived"

    def test_late_worker_callbacks_are_ignored(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        n = len(_records(out))
        c.turn_event("t1", None, {"type": "RUN_STARTED"})
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        assert len(_records(out)) == n


class TestCoordinatorCancel:
    def _running(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        return c, out

    def test_cancel_running_turn_calls_server_and_acks(self, monkeypatch):
        c, out = self._running()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert posted == ["/api/v1/sessions/s1/cancel"]
        r = _records(out)[-1]
        assert r["type"] == "OP_RESULT" and r["op_id"] == "c1" and r["result"] == {"request_sent": True, "applied": None}

    def test_second_cancel_for_same_turn_is_cancel_pending(self, monkeypatch):
        c, out = self._running()
        monkeypatch.setattr(j, "api_post", lambda path, **kw: _FakeResp(202))
        # make control_runner defer so the first cancel stays pending
        deferred = []
        c.control_runner = lambda fn: deferred.append(fn)
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.handle(j.Command("cancel", "c2", {"target_op_id": "t1"}))
        assert _records(out)[-1]["code"] == "cancel_pending"
        c.turn_done("t1", terminal={"type": "RUN_ERROR", "code": "cancelled", "message": "cancelled"}, http_error=None, transport_error=None, dropped_records=0)
        c.handle(j.Command("send", "t2", {"input": "b"}))
        assert _records(out)[-1]["code"] == "cancel_pending"  # pending cancel gates admission
        deferred[0]()  # control worker runs now
        assert any(r["type"] == "OP_RESULT" and r["op_id"] == "c1" for r in _records(out))

    def test_latched_cancel_dispatches_after_headers(self, monkeypatch):
        c, out, _ = _coord()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert posted == []
        c.turn_headers("t1")
        assert posted == ["/api/v1/sessions/s1/cancel"]

    def test_latched_cancel_resolves_when_turn_fails_before_headers(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.turn_done("t1", terminal=None, http_error=(503, {}), transport_error=None, dropped_records=0)
        rs = [r for r in _records(out) if r["op_id"] == "c1"]
        assert len(rs) == 1 and rs[0]["result"] == {"request_sent": False, "applied": None}

    def test_latched_cancel_on_rejected_send_says_applied_false(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.turn_done("t1", terminal=None, http_error=(404, {}), transport_error=None, dropped_records=0)
        rs = [r for r in _records(out) if r["op_id"] == "c1"]
        assert rs[0]["result"] == {"request_sent": False, "applied": False}

    @pytest.mark.parametrize("finish", [
        dict(terminal={"type": "RUN_FINISHED"}, http_error=None),
        dict(terminal=None, http_error=(409, {})),
    ])
    def test_finished_or_rejected_turn_is_stale_target_and_no_server_call(self, monkeypatch, finish):
        c, out = self._running()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        c.turn_done("t1", transport_error=None, dropped_records=0, **finish)
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert posted == [] and _records(out)[-1]["code"] == "stale_target"

    def test_cancel_of_uncertain_turn_clears_flag(self, monkeypatch):
        c, out = self._running()
        monkeypatch.setattr(j, "api_post", lambda path, **kw: _FakeResp(202))
        c.turn_done("t1", terminal={"type": "RUN_ERROR", "message": "m"}, http_error=None, transport_error=None, dropped_records=0)
        assert c.uncertain_op_id == "t1"
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert c.uncertain_op_id is None and _records(out)[-1]["result"] == {"request_sent": True, "applied": None}

    def test_delayed_cancel_revalidates_generation_before_dispatch(self, monkeypatch):
        c, out = self._running()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        deferred = []
        c.control_runner = lambda fn: deferred.append(fn)
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        deferred[0]()
        assert posted == []
        assert [r for r in _records(out) if r["op_id"] == "c1"][0]["code"] == "stale_target"


class _FakeResp:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)
    def json(self):
        return self._body
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cli_chat_jsonl_unit.py -q -k Coordinator` — expected FAIL.

- [ ] **Step 3: Implement.** Skeleton of the coordinator (full bodies follow the tests; keep every network call outside `with self.lock`):

```python
class Output:
    def __init__(self, stream):
        self._stream = stream
    def write(self, record: dict) -> None:
        self._stream.write(serialize(record))
        self._stream.flush()


class Coordinator:
    def __init__(self, *, output, session_id, turn_runner, control_runner, archived=False):
        self.output = output
        self.session_id = session_id
        self.turn_runner = turn_runner
        self.control_runner = control_runner
        self.archived = archived
        self.lock = threading.Lock()
        self.phase = "idle"
        self.generation = 0
        self.current_op_id: str | None = None
        self.turn_admitted = False           # headers seen for the current turn
        self.uncertain_op_id: str | None = None
        self.finished_ops: dict[str, str] = {}   # op_id -> remote_state of past sends
        self.pending_cancel: dict | None = None
        self.consumed: set[str] = set()

    # ---- output -------------------------------------------------------
    def emit_locked(self, record: dict) -> None:
        if self.phase == "closing" and record["type"] == "EVENT":
            return
        self.output.write(record)

    def emit(self, record: dict) -> None:
        with self.lock:
            self.emit_locked(record)

    # ---- commands -----------------------------------------------------
    def handle(self, cmd: Command) -> None:
        getattr(self, f"_op_{cmd.op}")(cmd)

    def _op_send(self, cmd: Command) -> None:
        with self.lock:
            if self.phase in ("turn:starting", "turn:running"):
                return self.emit_locked(cli_error(cmd.op_id, "send", "turn_in_flight", "a turn is already running"))
            if self.phase == "deleting":
                return self.emit_locked(cli_error(cmd.op_id, "send", "session_deleting", "session is being deleted"))
            if self.phase == "closing":
                return self.emit_locked(cli_error(cmd.op_id, "send", "bad_request", "closing", reason="closing"))
            if self.archived:
                return self.emit_locked(cli_error(cmd.op_id, "send", "session_archived", "session is archived (read-only)"))
            if self.uncertain_op_id is not None:
                return self.emit_locked(cli_error(cmd.op_id, "send", "session_uncertain",
                    "the previous request may still be running on the server; cancel it or start a new session",
                    uncertain_op_id=self.uncertain_op_id))
            if self.pending_cancel is not None and not self.pending_cancel["resolved"]:
                return self.emit_locked(cli_error(cmd.op_id, "send", "cancel_pending", "a cancel is still being delivered"))
            self.phase = "turn:starting"
            self.generation += 1
            self.current_op_id = cmd.op_id
            self.turn_admitted = False
        threading.Thread(target=self.turn_runner, args=(self, cmd.op_id, cmd.fields["input"]), daemon=True, name="agnes-chat-turn").start()
```

`_op_cancel`: under the lock decide one of four branches (current turn → reserve `pending_cancel = {"op_id", "target_gen": self.generation, "dispatched": False, "resolved": False}` and, if `turn:running`, schedule dispatch; `turn:starting` → latched only; uncertain → schedule dispatch with `clear_uncertain=True`; else `stale_target`). Dispatch is a closure passed to `self.control_runner` that: re-takes the lock, checks `pending_cancel` is still for `target_gen` and unresolved (else writes `stale_target` and returns), releases the lock, calls `api_post(f"/api/v1/sessions/{sid}/cancel", timeout=CANCEL_DEADLINE_S)` (import `api_post` at module top from `cli.client` so tests can monkeypatch `j.api_post`), then under the lock writes `OP_RESULT{request_sent: True, applied: None}` (or `CLI_ERROR transport_error` on `AgnesTransportError`) and marks resolved. `turn_headers` sets `turn_admitted = True`, `phase = "turn:running"` and, if a latched cancel is waiting, schedules the same dispatch. `turn_done` under the lock: ignore if `op_id != current_op_id` or already consumed; compute `classify_turn_end(closing=False, admitted=self.turn_admitted, ...)`; set `uncertain_op_id = op_id` when `request_state != "rejected" and remote_state == "unknown"`; record `finished_ops[op_id] = remote_state`; resolve a latched, never-dispatched cancel with `request_sent=False, applied=(False if request_state == "rejected" else None)`; set `phase = "idle"`, `current_op_id = None`; write `TURN_END`; add to `consumed`.

`run_turn`:

```python
def run_turn(coord: Coordinator, op_id: str, text: str) -> None:
    terminal = None; http_error = None; transport_error = None; dropped = 0
    try:
        gen = _iter_turn_events(coord.session_id, text, with_ids=True, on_headers=lambda: coord.turn_headers(op_id))
        try:
            for item in gen:
                event = item["event"]
                if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                    dropped += 1
                    continue
                event, was_capped = cap_event(event)
                dropped += int(was_capped)
                coord.turn_event(op_id, item["id"], event)
                if event["type"] in ("RUN_FINISHED", "RUN_ERROR"):
                    terminal = event
                    break
        finally:
            close = getattr(gen, "close", None)
            if callable(close):
                close()
    except ApiSseError as exc:
        http_error = (exc.status_code, exc.body)
    except AgnesTransportError as exc:
        transport_error = exc
    except BaseException as exc:  # SystemExit from the version floor, RedirectHardStop, bugs
        coord.fatal_from_worker(exc)
        return
    coord.turn_done(op_id, terminal=terminal, http_error=http_error, transport_error=transport_error, dropped_records=dropped)
```

Import `_iter_turn_events` from `cli.commands.chat` inside `run_turn` (lazy, avoids a circular import at module load) and `ApiSseError`, `AgnesTransportError`, `api_post`, `api_get`, `api_delete` from `cli.client` at the top.

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_cli_chat_jsonl_unit.py -q` — expected PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/chat_jsonl.py tests/test_cli_chat_jsonl_unit.py
git commit -m "feat(cli): chat --jsonl coordinator: turn lifecycle, TURN_END barrier, targeted cancel"
```

---

### Task 6: pool (`history`, `upload`), exclusive `delete`, shutdown coordinator, `run_jsonl` entry

**Files:**
- Modify: `cli/commands/chat_jsonl.py`
- Test: `tests/test_cli_chat_jsonl_unit.py`

**Interfaces:**
- `Coordinator.__init__` gains three OPTIONAL keyword arguments (Task 5's tests construct without them): `pool_runner: Callable[[Callable[[], None]], bool] = None` (when `None`, every pool op is refused with `bad_request reason=queue_full`) (returns `False` when the queue is full; the real one is a `queue.Queue(maxsize=POOL_QUEUE_MAX)` drained by `POOL_SIZE` daemon threads, at most one upload in flight via a `threading.Semaphore(1)`), `hard_exit: Callable[[int], None] = _hard_exit` (real: arm `threading.Timer(HARD_EXIT_S, os._exit, [code])` then, after `CLI_EXIT`, `os._exit(code)`; tests inject a recorder), `cli_version: str = "unknown"`.
- `Coordinator.shutdown(reason: str, exit_code: int, *, fatal: dict | None = None) -> None` — the spec's steps 0 to 4; idempotent (second call is a no-op).
- `Coordinator.fatal_from_worker(exc: BaseException) -> None` — maps `SystemExit` with code 2 → `version_floor`, `RedirectHardStop` → `redirect_hard_stop`, `BrokenPipeError` → `broken_pipe`, anything else → `internal` (traceback to stderr), then `shutdown("fatal", code, fatal=fatal(...))`.
- `run_jsonl(*, slug: str | None, session_id: str | None, expected_protocol: int | None) -> int` — the entry called by `_repl`: writes `HELLO`, refuses on protocol mismatch, opens/resumes the session via `chat._open_session` / `chat._resume_session` + `GET /sessions/{id}` for history, writes `SESSION` or `FATAL`, installs SIGINT/SIGTERM handlers that call `coord.request_shutdown("sigint"|"sigterm")` (a flag + `threading.Event` the main loop checks; the handler itself never takes the lock), then runs the stdin loop on the main thread: `for raw in iter(sys.stdin.buffer.readline, b"")` → `parse_command` → `coord.handle` (queued in a bounded list until `SESSION` is out) → on EOF `coord.shutdown("eof", 0)`. Returns the exit code (unreachable in practice because `hard_exit` calls `os._exit`; returned for tests that inject a recorder).

- [ ] **Step 1: Write the failing tests**

```python
class _Harness:
    """Coordinator with recording fakes for pool, control, hard_exit."""
    def __init__(self, **kw):
        self.out = io.BytesIO()
        self.pool: list = []
        self.control: list = []
        self.exits: list[int] = []
        self.coord = j.Coordinator(
            output=j.Output(self.out), session_id="s1",
            turn_runner=lambda c, op_id, text: None,
            control_runner=lambda fn: self.control.append(fn),
            pool_runner=lambda fn: (self.pool.append(fn) or True) if len(self.pool) < j.POOL_QUEUE_MAX else False,
            hard_exit=lambda code: self.exits.append(code),
            cli_version="test", **kw,
        )
    def records(self):
        return _records(self.out)
    def run_pool(self):
        while self.pool:
            self.pool.pop(0)()
    def run_control(self):
        while self.control:
            self.control.pop(0)()


class TestHistoryAndUpload:
    def test_history_returns_capped_messages_and_does_not_clear_uncertain(self, monkeypatch):
        h = _Harness()
        h.coord.uncertain_op_id = "t0"
        body = {"session_id": "s1", "agent_id": "a1", "state": "active",
                "messages": [{"id": "1", "role": "user", "content": "x", "tool_calls": None, "created_at": "t"}]}
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(200, body))
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        r = h.records()[-1]
        assert r["type"] == "OP_RESULT" and r["op"] == "history"
        assert r["result"] == {"state": "active", "agent_id": "a1", "messages": body["messages"], "history_truncated": False}
        assert h.coord.uncertain_op_id == "t0"

    def test_history_http_error(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(404, {"detail": {"code": "session_not_found"}}))
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        r = h.records()[-1]
        assert r["code"] == "http_error" and r["status"] == 404

    def test_upload_missing_file_is_upload_failed_without_network(self, monkeypatch, tmp_path):
        h = _Harness()
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("no network expected"))
        h.coord.handle(j.Command("upload", "u1", {"path": str(tmp_path / "nope.csv"), "kind": "data", "as_table": None}))
        h.run_pool()
        assert h.records()[-1]["code"] == "upload_failed"

    def test_upload_posts_multipart_and_returns_body(self, monkeypatch, tmp_path):
        f = tmp_path / "d.csv"; f.write_text("a,b\n1,2\n")
        seen = {}
        def fake_post(path, **kw):
            seen.update(path=path, data=kw["data"], filename=kw["files"]["file"][0])
            return _FakeResp(200, {"ok": True, "table": "t"})
        monkeypatch.setattr(j, "api_post", fake_post)
        h = _Harness()
        h.coord.handle(j.Command("upload", "u1", {"path": str(f), "kind": "data", "as_table": "t"}))
        h.run_pool()
        assert seen == {"path": "/api/chat/uploads", "data": {"kind": "data", "register_as_table": "true", "table_name": "t"}, "filename": "d.csv"}
        assert h.records()[-1]["result"] == {"ok": True, "table": "t"}

    def test_pool_queue_full(self):
        h = _Harness()
        for i in range(j.POOL_QUEUE_MAX + 1):
            h.coord.handle(j.Command("history", f"h{i}", {}))
        assert h.records()[-1]["reason"] == "queue_full"

    def test_late_pool_result_after_shutdown_is_discarded(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(200, {"state": "active", "agent_id": "a", "messages": []}))
        h.coord.handle(j.Command("history", "h1", {}))
        h.coord.shutdown("exit", 0)
        n = len(h.records())
        h.run_pool()
        assert len(h.records()) == n
        assert [r for r in h.records() if r["op_id"] == "h1"][0] == {
            "type": "CLI_ERROR", "op_id": "h1", "op": "history", "code": "transport_error",
            "reason": "closing", "message": "shutting down", "side_effects": "possible"}


class TestDelete:
    def test_delete_is_exclusive_and_exits(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(204))
        h.coord.handle(j.Command("delete", "d1", {}))
        assert h.coord.phase == "deleting"
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))
        assert h.records()[-1]["code"] == "session_deleting"
        h.run_control()
        r = h.records()
        assert r[-2] == {"type": "OP_RESULT", "op_id": "d1", "op": "delete", "ok": True, "result": {"confirmed": True}}
        assert r[-1]["type"] == "CLI_EXIT" and r[-1]["reason"] == "deleted" and r[-1]["exit_code"] == 0
        assert h.exits == [0]

    def test_delete_failure_still_exits_with_1(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(500, {"detail": "boom"}))
        h.coord.handle(j.Command("delete", "d1", {}))
        h.run_control()
        r = h.records()
        assert r[-2]["result"]["confirmed"] is False and r[-2]["result"]["error"]["status"] == 500
        assert r[-1]["reason"] == "deleted" and r[-1]["exit_code"] == 1 and h.exits == [1]

    def test_delete_during_turn_ends_turn_cancelled_locally_first(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(204))
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))
        h.coord.turn_headers("t1")
        h.coord.handle(j.Command("delete", "d1", {}))
        te = [r for r in h.records() if r["type"] == "TURN_END"][0]
        assert te["outcome"] == "cancelled_locally" and te["request_state"] == "admitted"


class TestShutdown:
    def test_exit_writes_terminal_records_in_order_and_hard_exits(self):
        h = _Harness()
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))          # turn:starting
        h.coord.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))  # latched
        h.coord.handle(j.Command("history", "h1", {}))                    # queued
        h.coord.shutdown("exit", 0)
        types = [(r["type"], r.get("op_id")) for r in h.records()]
        assert types == [
            ("TURN_END", "t1"), ("OP_RESULT", "c1"), ("CLI_ERROR", "h1"), ("CLI_EXIT", None)]
        te = h.records()[0]
        assert te["outcome"] == "cancelled_locally" and te["request_state"] == "unknown"
        assert h.records()[1]["result"] == {"request_sent": False, "applied": None}
        assert h.records()[-1] == {"type": "CLI_EXIT", "op_id": None, "reason": "exit", "exit_code": 0, "session_id": "s1"}
        assert h.exits == [0]

    def test_shutdown_is_idempotent_and_nothing_after_cli_exit(self):
        h = _Harness()
        h.coord.shutdown("eof", 0)
        n = len(h.records())
        h.coord.shutdown("exit", 0)
        h.coord.emit(j.event_record("t9", None, {"type": "RUN_STARTED"}))
        h.coord.handle(j.Command("send", "t2", {"input": "x"}))
        assert len(h.records()) == n

    def test_fatal_precedes_completion_records(self):
        h = _Harness()
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))
        h.coord.fatal_from_worker(SystemExit(2))
        r = h.records()
        assert [x["type"] for x in r] == ["FATAL", "TURN_END", "CLI_EXIT"]
        assert r[0]["code"] == "version_floor" and r[-1]["exit_code"] == 2 and h.exits == [2]

    def test_internal_error_maps_to_internal_exit_1(self, capsys):
        h = _Harness()
        h.coord.fatal_from_worker(RuntimeError("bug"))
        assert h.records()[0]["code"] == "internal" and h.exits == [1]
        assert "RuntimeError: bug" in capsys.readouterr().err

    def test_broken_pipe_skips_cli_exit(self):
        class Boom(io.BytesIO):
            def write(self, b):
                raise BrokenPipeError()
        h = _Harness()
        h.coord.output = j.Output(Boom())
        h.coord.fatal_from_worker(BrokenPipeError())
        assert h.exits == [1]


class TestRunJsonlStartup:
    def test_protocol_mismatch_refuses_before_network(self, monkeypatch, capsys):
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("no network"))
        exits = []
        monkeypatch.setattr(j, "_hard_exit", lambda code: exits.append(code))
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"")))
        code = j.run_jsonl(slug="bot", session_id=None, expected_protocol=2)
        out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
        assert [r["type"] for r in out] == ["HELLO", "FATAL", "CLI_EXIT"]
        assert out[1]["code"] == "protocol_unsupported" and out[2]["exit_code"] == 2 and code == 2

    def test_startup_failure_after_create_reports_session_id(self, monkeypatch, capsys):
        monkeypatch.setattr("cli.commands.chat.api_post", lambda *a, **kw: _FakeResp(201, {"session_id": "s-new"}))
        monkeypatch.setattr("cli.commands.chat.api_get", lambda *a, **kw: _FakeResp(500, {"detail": "x"}))
        monkeypatch.setattr(j, "_hard_exit", lambda code: None)
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"")))
        j.run_jsonl(slug="bot", session_id=None, expected_protocol=None)
        out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
        assert out[1]["type"] == "FATAL" and out[1]["code"] == "startup_failed" and out[1]["session_id"] == "s-new"
        assert out[2]["type"] == "CLI_EXIT" and out[2]["exit_code"] == 1
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cli_chat_jsonl_unit.py -q -k "History or Upload or Delete or Shutdown or Startup"` — expected FAIL.

- [ ] **Step 3: Implement.** Key bodies:

```python
def _hard_exit(code: int) -> None:   # module-level so tests can monkeypatch it
    try:
        sys.stdout.flush(); sys.stderr.flush()
    finally:
        os._exit(code)


def _arm_hard_deadline(code: int) -> None:
    t = threading.Timer(HARD_EXIT_S, os._exit, [code]); t.daemon = True; t.start()
```

`Coordinator.shutdown(reason, exit_code, *, fatal=None)`:

```python
    def shutdown(self, reason, exit_code, *, fatal=None):
        if self.hard_exit is _hard_exit:              # real process: arm the timer BEFORE any lock
            _arm_hard_deadline(exit_code)
        with self.lock:
            if self.phase == "closing":
                return
            prior_phase, self.phase = self.phase, "closing"
            if fatal is not None:
                self.output.write(fatal)
            if self.current_op_id is not None and self.current_op_id not in self.consumed:
                outcome, rs, rem, err = classify_turn_end(terminal=None, admitted=self.turn_admitted,
                                                          http_error=None, transport_error=None, closing=True)
                self.output.write(turn_end(self.current_op_id, outcome, rs, rem, True, 0, err))
                self.consumed.add(self.current_op_id)
            if self.pending_cancel is not None and not self.pending_cancel["resolved"]:
                pc = self.pending_cancel
                self.output.write(op_result(pc["op_id"], "cancel", {"request_sent": pc["dispatched"], "applied": None}))
                pc["resolved"] = True
            for op_id, op in list(self.outstanding.items()):     # queued or running pool work, insertion order
                self.output.write(cli_error(op_id, op, "transport_error", "shutting down", reason="closing", side_effects="possible"))
                self.consumed.add(op_id)
            self.outstanding.clear()
            self.output.write(cli_exit(reason, exit_code, self.session_id))
        self.hard_exit(exit_code)
```

Writes inside `shutdown` go through a `_safe_write` that swallows `BrokenPipeError` (sets `self.pipe_broken = True`, skips the rest). `outstanding: dict[str, str]` is filled by `_op_history`/`_op_upload` before `pool_runner` and cleared by their completion under the lock (`if op_id in self.consumed: return` guards a late result). `_op_delete`: under the lock end a running turn (`cancelled_locally`, as in `shutdown` but leaving the phase), set `phase = "deleting"`, then `control_runner(do_delete)` where `do_delete` calls `api_delete(f"/api/v1/sessions/{sid}", timeout=DELETE_DEADLINE_S)` outside the lock, then under the lock writes `OP_RESULT{confirmed}` and calls `self.shutdown("deleted", 0 if confirmed else 1)` (shutdown re-takes the lock: release before calling; `shutdown` handles the "already deleting" phase by treating it like `idle`). Upload body mirrors `chat_upload` (`_guess_content_type` imported from `cli.commands.chat`); a missing/unreadable path or unknown kind → `upload_failed` with no network call; non-200 → `http_error`. `history` result = `{"state", "agent_id", "messages", "history_truncated"}` after `cap_messages`.

`run_jsonl`:

```python
def run_jsonl(*, slug, session_id, expected_protocol) -> int:
    out = Output(sys.stdout.buffer)
    out.write(hello(_cli_version()))
    if expected_protocol is not None and expected_protocol != PROTOCOL:
        out.write(fatal("protocol_unsupported", f"this CLI speaks protocol {PROTOCOL}, client expects {expected_protocol}"))
        out.write(cli_exit("fatal", 2, None)); _hard_exit(2); return 2
    from cli.commands import chat as chat_mod
    created: str | None = None
    try:
        if session_id is None:
            created, err = chat_mod._open_session(slug)
            if err is not None:
                return _startup_failed(out, err, None)
            session_id = created
        body, err = chat_mod._resume_session(session_id)
        if err is not None:
            return _startup_failed(out, err, created)
    except AgnesTransportError as exc:
        return _startup_failed(out, (0, {"text": exc.user_message}, exc.user_message), created)
    messages, truncated = cap_messages(body.get("messages", []))
    out.write(session_record(session_id, body.get("agent_id"), slug, body.get("state", "active"), created is None, messages, truncated))
    coord = Coordinator(output=out, session_id=session_id, turn_runner=run_turn, control_runner=_ControlWorker().submit,
                        pool_runner=_Pool().submit, hard_exit=_hard_exit, cli_version=_cli_version(),
                        archived=body.get("state") == "archived")
    _install_signal_handlers(coord)
    seen: set[str] = set()
    for raw in iter(sys.stdin.buffer.readline, b""):
        raw = raw.rstrip(b"\r\n")
        if not raw:
            continue
        parsed = parse_command(raw, seen)
        if isinstance(parsed, Rejected):
            coord.emit(cli_error(parsed.op_id, None, "bad_request", parsed.message, reason=parsed.reason,
                                 **({"rejected_op_id": parsed.rejected_op_id} if parsed.rejected_op_id else {})))
            continue
        if parsed.op == "exit":
            coord.shutdown("exit", 0); return 0
        coord.handle(parsed)
        if coord.signal_reason is not None:
            coord.shutdown(coord.signal_reason, 130 if coord.signal_reason == "sigint" else 143); return 0
    coord.shutdown("eof", 0)
    return 0
```

Helpers referenced above, all in `chat_jsonl.py`:

```python
def _startup_failed(out: Output, err: tuple, created: str | None) -> int:
    status, body, message = err
    out.write(fatal("startup_failed", message, status=status, body=body, session_id=created))
    out.write(cli_exit("fatal", 1, created))
    _hard_exit(1)
    return 1


class _ControlWorker:
    """One daemon thread, FIFO: cancel and delete never wait behind uploads."""
    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True, name="agnes-chat-control").start()
    def submit(self, fn):
        self._q.put(fn)
    def _run(self):
        while True:
            self._q.get()()


class _Pool:
    """POOL_SIZE daemon threads over a bounded queue; at most one upload in flight."""
    def __init__(self):
        self._q: queue.Queue = queue.Queue(maxsize=POOL_QUEUE_MAX)
        self.upload_slot = threading.Semaphore(1)
        for i in range(POOL_SIZE):
            threading.Thread(target=self._run, daemon=True, name=f"agnes-chat-pool-{i}").start()
    def submit(self, fn) -> bool:
        try:
            self._q.put_nowait(fn); return True
        except queue.Full:
            return False
    def _run(self):
        while True:
            self._q.get()()


def _install_signal_handlers(coord: Coordinator) -> None:
    def make(reason, code):
        def handler(signum, frame):
            coord.signal_reason = reason
            _arm_hard_deadline(code)
        return handler
    signal.signal(signal.SIGINT, make("sigint", 130))
    signal.signal(signal.SIGTERM, make("sigterm", 143))
```

`_cli_version` is imported from `cli.main` (`cli/main.py:74`). The upload body inside the pool acquires `pool.upload_slot` around the POST so two uploads never run concurrently; the `Coordinator` gets the semaphore through `pool_runner`'s owner (pass `_Pool()` as `pool=` and use `pool.submit` / `pool.upload_slot`; in tests `pool` is `None` and the slot is skipped).

Startup-phase queuing (spec: commands accepted after `HELLO`, before `SESSION`) is satisfied by construction here: stdin is not read until `SESSION` is written, and the OS pipe buffers the client's early lines (64 KiB+, far above 64 commands of realistic size); document that in the module docstring rather than building a second queue. Signals: `signal.signal(SIGINT, handler)` / `SIGTERM`; the handler sets `coord.signal_reason` and, if the main thread is blocked in `readline`, the `EINTR`-restarted read returns on the next line; to guarantee prompt exit, the handler also calls `_arm_hard_deadline(code)` (allowed: no lock, no write) — the spec's "signal handlers set a flag only" is honored in spirit since arming a timer takes no lock. Wrap the whole `run_jsonl` body in `try/except BaseException as exc: coord.fatal_from_worker(exc)` once `coord` exists.

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_cli_chat_jsonl_unit.py tests/test_cli_chat.py -q` — expected PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/chat_jsonl.py tests/test_cli_chat_jsonl_unit.py
git commit -m "feat(cli): chat --jsonl pool ops, exclusive delete, shutdown coordinator, entrypoint"
```

---

### Task 7: scriptable fake server and subprocess tests

**Files:**
- Create: `tests/chat_jsonl_fake_server.py`, `tests/test_cli_chat_jsonl.py`

**Interfaces:**
- `class FakeAgnes` (context manager): starts a `http.server.ThreadingHTTPServer` on `127.0.0.1:0` in a daemon thread; `.url`; `.requests: list[tuple[str, str, dict]]` (method, path, parsed JSON body or `{}`); `.script: dict` the test mutates before each turn:
  - `session_id = "s1"`, `agent_id = "a1"`, `create_status = 201`, `get_status = 200`, `state = "active"`, `messages = []`
  - `turns: list[dict]` consumed FIFO by `POST /api/v1/sessions/{id}/messages`; each `{"status": 200, "events": [ {"id": "s1:1", "data": {...}}, ... ], "hold_after": int | None, "close_without_terminal": bool, "headers": {...}}` — the server writes events up to index `hold_after` then blocks on `self.release: threading.Event` (cleared per turn) before continuing; `close_without_terminal` closes the socket after the listed events.
  - `cancel_status = 202`, `cancel_hold: threading.Event | None` (server blocks `/cancel` until set), `delete_status = 204`, `delete_hold`, `upload_status = 200`, `upload_body = {"ok": True}`, `sessions_rows = []`.
  - `chunk_bytes` for the 8 MiB streaming test: when `turns[i]["big"] = N`, the server streams `N` bytes of `TEXT_MESSAGE_CONTENT` deltas of 64 KiB each before the terminal.
- `spawn(fake: FakeAgnes, *argv, env_extra: dict | None = None) -> Child` — `subprocess.Popen([sys.executable, "-m", "cli.main", "chat", *argv], stdin=PIPE, stdout=PIPE, stderr=PIPE, env={**os.environ, "AGNES_SERVER": fake.url, "AGNES_TOKEN": "test", "AGNES_CONFIG_DIR": tmp, "AGNES_NO_UPDATE_CHECK": "1", "PYTHONUNBUFFERED": "1", "AGNES_CHAT_JSONL_HARD_EXIT_S": "2", **env_extra})`.
- `class Child`: `proc: subprocess.Popen`; `send(obj: dict)` (writes one line + flush), `read(timeout=10) -> dict` (one record; raises `AssertionError("child produced no record within timeout")`, never hangs: a reader thread pushes lines into a `queue.Queue`), `read_until(type_: str, op_id=None, timeout=10) -> list[dict]` (returns every record up to and including the match), `exit_code(timeout=5) -> int`, `close_stdin()`, `kill()`, `stop_reading()` (stops the reader thread so the OS pipe fills), `remaining_output() -> bytes` (bytes read after the last returned record; `b""` when nothing followed `CLI_EXIT`). The `Child` fixture kills the process on teardown.

- [ ] **Step 1: Write the fake server** (`tests/chat_jsonl_fake_server.py`; docstring: why a real server, not `MockTransport`: the CLI runs in a subprocess). Handler sketch:

```python
class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def _json(self, status, body):
        raw = json.dumps(body).encode(); self.send_response(status)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)
    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try: return json.loads(raw) if raw else {}
        except ValueError: return {"_raw": raw.decode(errors="replace")}
    def do_POST(self):
        s = self.server.fake; body = self._body(); s.requests.append(("POST", self.path, body))
        if self.path.startswith("/api/v1/agents/") and self.path.endswith("/sessions"):
            return self._json(s.script["create_status"], {"session_id": s.script["session_id"]} if s.script["create_status"] == 201 else {"detail": {"code": "agent_not_found"}})
        if self.path.endswith("/messages"):
            return self._stream_turn(s)
        if self.path.endswith("/cancel"):
            if s.script.get("cancel_hold") is not None: s.script["cancel_hold"].wait(30)
            return self._json(s.script["cancel_status"], {})
        if self.path == "/api/chat/uploads":
            return self._json(s.script["upload_status"], s.script["upload_body"])
        self._json(404, {"detail": "no route"})
    def _stream_turn(self, s):
        turn = s.script["turns"].pop(0)
        if turn.get("status", 200) != 200:
            return self._json(turn["status"], turn.get("body", {"detail": {"code": "turn_in_flight"}}))
        self.send_response(200); self.send_header("Content-Type", "text/event-stream")
        for k, v in turn.get("headers", {}).items(): self.send_header(k, v)
        self.send_header("Connection", "close"); self.end_headers()
        events = list(turn.get("events", []))
        if turn.get("big"):
            n = turn["big"]; chunk = "x" * (64 * 1024)
            events = [{"data": {"type": "RUN_STARTED"}}] + [{"data": {"type": "TEXT_MESSAGE_CONTENT", "delta": chunk}}] * (n // len(chunk)) + [{"data": {"type": "RUN_FINISHED"}}]
        for i, ev in enumerate(events):
            if turn.get("hold_after") is not None and i == turn["hold_after"]:
                s.release.wait(60)
            rec = (f"id: {ev['id']}\n" if ev.get("id") else "") + f"event: {ev['data'].get('type')}\ndata: {json.dumps(ev['data'])}\n\n"
            try: self.wfile.write(rec.encode()); self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError): return
        if turn.get("close_without_terminal"):
            self.connection.close()
```

`do_GET` serves `/api/v1/sessions/{id}` (`get_status`, `{"session_id", "agent_id", "state", "messages"}`) and `/api/chat/sessions` (`sessions_rows`); `do_DELETE` waits on `delete_hold` then answers `delete_status` with an empty body (send `Content-Length: 0`). The server sets `daemon_threads = True`.

- [ ] **Step 2: Write the subprocess tests** (`tests/test_cli_chat_jsonl.py`; module docstring explains the harness and that every read has a deadline). Fixtures: `fake` (yields a started `FakeAgnes`), `child_factory(fake)`. Tests, each a few lines using the helpers:

```python
def _turn_ok(*extra_ids):
    return {"events": [
        {"id": "s1:1", "data": {"type": "RUN_STARTED"}},
        {"id": "s1:2", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "po"}},
        {"id": "s1:3", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "ng"}},
        {"id": "s1:4", "data": {"type": "TEXT_MESSAGE_END", "content": "pong"}},
        {"id": "s1:5", "data": {"type": "RUN_FINISHED"}},
    ]}


class TestStartup:
    def test_hello_before_any_request_then_session(self, fake, child_factory):
        c = child_factory("bot", "--jsonl")
        hello = c.read()
        assert hello["type"] == "HELLO" and hello["protocol"] == 1 and hello["op_id"] is None
        sess = c.read()
        assert sess["type"] == "SESSION" and sess["resumed"] is False and sess["agent_slug"] == "bot" and sess["messages"] == []
        assert [r[1] for r in fake.requests] == ["/api/v1/agents/bot/sessions", "/api/v1/sessions/s1"]
        c.close_stdin()
        assert c.read()["reason"] == "eof" and c.exit_code() == 0
        assert not any(m == "DELETE" for m, _, _ in fake.requests)

    def test_protocol_mismatch_makes_no_request(self, fake, child_factory):
        c = child_factory("bot", "--jsonl", "--protocol", "2")
        recs = c.read_until("CLI_EXIT")
        assert [r["type"] for r in recs] == ["HELLO", "FATAL", "CLI_EXIT"] and recs[1]["code"] == "protocol_unsupported"
        assert c.exit_code() == 2 and fake.requests == []

    def test_resume_carries_history_and_caps(self, fake, child_factory):
        fake.script["messages"] = [{"id": str(i), "role": "user", "content": "m", "tool_calls": None, "created_at": "t"} for i in range(230)]
        c = child_factory("--session", "s1", "--jsonl")
        c.read(); sess = c.read()
        assert sess["resumed"] is True and sess["agent_slug"] is None and len(sess["messages"]) == 200 and sess["history_truncated"] is True

    def test_startup_failure_after_create_reports_session_id(self, fake, child_factory):
        fake.script["get_status"] = 500
        c = child_factory("bot", "--jsonl")
        recs = c.read_until("CLI_EXIT")
        assert recs[1]["type"] == "FATAL" and recs[1]["session_id"] == "s1" and c.exit_code() == 1

    def test_exit_during_slow_create_aborts(self, fake, child_factory):
        fake.script["create_hold"] = threading.Event()      # server blocks POST /sessions until set
        c = child_factory("bot", "--jsonl")
        c.read()
        c.send({"op": "exit", "op_id": "e"})
        # the CLI has not read stdin yet (SESSION not out); SIGTERM is the client's way to abort a slow startup
        c.proc.send_signal(signal.SIGTERM)
        assert c.exit_code(timeout=5) == 143
        fake.script["create_hold"].set()


class TestTurns:
    def _open(self, fake, child_factory):
        c = child_factory("bot", "--jsonl"); c.read(); c.read(); return c

    def test_full_turn_then_immediate_second_send_is_admitted(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok(), _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "ping"})
        recs = c.read_until("TURN_END", "t1")
        assert [r["type"] for r in recs] == ["EVENT"] * 5 + ["TURN_END"] and recs[0]["sse_id"] == "s1:1"
        assert recs[-1]["outcome"] == "finished" and recs[-1]["remote_state"] == "stopped"
        c.send({"op": "send", "op_id": "t2", "input": "ping"})
        recs2 = c.read_until("TURN_END", "t2")
        assert all(r["op_id"] == "t2" for r in recs2) and recs2[-1]["outcome"] == "finished"

    def test_8mib_of_deltas_are_read_completely(self, fake, child_factory):
        fake.script["turns"] = [{"big": 8 * 1024 * 1024}]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "big"})
        recs = c.read_until("TURN_END", "t1", timeout=60)
        total = sum(len(r["event"].get("delta", "")) for r in recs if r["type"] == "EVENT")
        assert total >= 8 * 1024 * 1024 and recs[-1]["outcome"] == "finished"

    def test_409_is_rejected_not_uncertain_and_not_cancellable(self, fake, child_factory):
        fake.script["turns"] = [{"status": 409}, _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        te = c.read_until("TURN_END", "t1")[-1]
        assert (te["request_state"], te["remote_state"], te["error"]["status"]) == ("rejected", "not_started", 409)
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        assert c.read()["code"] == "stale_target"
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        assert c.read_until("TURN_END", "t2")[-1]["outcome"] == "finished"
        assert not any(p.endswith("/cancel") for _, p, _ in fake.requests)

    def test_5xx_is_unknown_and_marks_uncertain(self, fake, child_factory):
        fake.script["turns"] = [{"status": 504, "body": "gateway timeout"}]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        te = c.read_until("TURN_END", "t1")[-1]
        assert (te["request_state"], te["remote_state"]) == ("unknown", "unknown") and te["error"]["body"] == {"text": "gateway timeout"}
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        assert c.read()["code"] == "session_uncertain"

    def test_truncated_stream(self, fake, child_factory):
        fake.script["turns"] = [{"events": _turn_ok()["events"][:2], "close_without_terminal": True}]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        assert c.read_until("TURN_END", "t1")[-1]["outcome"] == "truncated"

    def test_malformed_and_oversized_payloads_flag_stream_incomplete(self, fake, child_factory):
        fake.script["turns"] = [{"raw_records": [
            "data: [1,2]\n\n", "data: null\n\n", "data: {broken\n\n",
            "data: " + json.dumps({"type": "TOOL_CALL_END", "result": "y" * (4 * 1024 * 1024 + 1)}) + "\n\n",
            "data: {\"type\": \"RUN_FINISHED\"}\n\n"]}]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        recs = c.read_until("TURN_END", "t1", timeout=30)
        assert recs[-1]["stream_complete"] is False and recs[-1]["dropped_records"] == 4
        assert any(r["type"] == "EVENT" and r["event"].get("truncated") for r in recs)
```

(`raw_records` is a fake-server escape hatch: the handler writes those strings verbatim after the headers.)

```python
class TestCancel:
    def _open(self, fake, child_factory):
        c = child_factory("bot", "--jsonl"); c.read(); c.read(); return c

    def test_cancel_during_stream(self, fake, child_factory):
        turn = _turn_ok(); turn["hold_after"] = 2
        turn["events"] = turn["events"][:2] + [{"id": "s1:9", "data": {"type": "RUN_ERROR", "message": "cancelled", "code": "cancelled"}}]
        fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1"); c.read()          # two events out, server now holds
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        ack = c.read_until("OP_RESULT", "c1")[-1]
        assert ack["result"] == {"request_sent": True, "applied": None}
        fake.release.set()
        te = c.read_until("TURN_END", "t1")[-1]
        assert te["outcome"] == "run_error" and te["remote_state"] == "unknown" and te["error"]["code"] == "cancelled"
        assert any(p.endswith("/cancel") for _, p, _ in fake.requests)

    def test_cancel_latched_before_headers_is_dispatched_after_headers(self, fake, child_factory):
        fake.script["messages_hold"] = threading.Event()   # server delays the 200 headers
        turn = _turn_ok(); fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        time.sleep(0.2)   # the ONLY sleep in the file: proves nothing arrived yet at the server for /cancel
        assert not any(p.endswith("/cancel") for _, p, _ in fake.requests)
        fake.script["messages_hold"].set()
        c.read_until("OP_RESULT", "c1")
        paths = [p for _, p, _ in fake.requests]
        assert paths.index("/api/v1/sessions/s1/messages") < paths.index("/api/v1/sessions/s1/cancel")

    def test_delayed_cancel_gates_next_send_and_lands_before_next_messages(self, fake, child_factory):
        fake.script["cancel_hold"] = threading.Event()
        fake.script["turns"] = [_turn_ok(), _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1")
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        c.read_until("TURN_END", "t1")                      # turn finishes naturally while /cancel is held
        c.send({"op": "send", "op_id": "t2", "input": "y"})
        assert c.read()["code"] == "cancel_pending"
        fake.script["cancel_hold"].set()
        c.read_until("OP_RESULT", "c1")
        c.send({"op": "send", "op_id": "t3", "input": "y"})
        c.read_until("TURN_END", "t3")
        paths = [p for _, p, _ in fake.requests]
        assert paths.index("/api/v1/sessions/s1/cancel") < len(paths) - 1 and paths[-1].endswith("/messages")

    def test_cancel_clears_uncertain_but_reports_applied_null(self, fake, child_factory):
        fake.script["turns"] = [{"events": _turn_ok()["events"][:2], "close_without_terminal": True}, _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        assert c.read_until("TURN_END", "t1")[-1]["outcome"] == "truncated"
        c.send({"op": "history", "op_id": "h1"})
        c.read_until("OP_RESULT", "h1")
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        assert c.read()["code"] == "session_uncertain"       # history did NOT clear it
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        assert c.read_until("OP_RESULT", "c1")[-1]["result"] == {"request_sent": True, "applied": None}
        c.send({"op": "send", "op_id": "t3", "input": "x"})
        assert c.read_until("TURN_END", "t3")[-1]["outcome"] == "finished"


class TestNonTurnAndShutdown:
    def _open(self, fake, child_factory, **env):
        c = child_factory("bot", "--jsonl", env_extra=env); c.read(); c.read(); return c

    def test_upload_and_history(self, fake, child_factory, tmp_path):
        f = tmp_path / "d.csv"; f.write_text("a\n1\n")
        c = self._open(fake, child_factory)
        c.send({"op": "upload", "op_id": "u1", "path": str(f), "as_table": "t"})
        assert c.read_until("OP_RESULT", "u1")[-1]["result"] == {"ok": True}
        c.send({"op": "upload", "op_id": "u2", "path": str(tmp_path / "missing")})
        assert c.read_until("CLI_ERROR", "u2")[-1]["code"] == "upload_failed"
        c.send({"op": "history", "op_id": "h1"})
        assert c.read_until("OP_RESULT", "h1")[-1]["result"]["state"] == "active"

    def test_cancel_is_answered_while_upload_is_held(self, fake, child_factory, tmp_path):
        f = tmp_path / "d.csv"; f.write_text("a\n"); fake.script["upload_hold"] = threading.Event()
        fake.script["turns"] = [_turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "upload", "op_id": "u1", "path": str(f)})
        c.send({"op": "send", "op_id": "t1", "input": "x"}); c.read_until("EVENT", "t1")
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        assert c.read_until("OP_RESULT", "c1")[-1]["op"] == "cancel"      # arrives before the upload completes
        fake.script["upload_hold"].set(); c.read_until("OP_RESULT", "u1")

    def test_delete_confirmed_and_failed(self, fake, child_factory):
        c = self._open(fake, child_factory)
        c.send({"op": "delete", "op_id": "d1"})
        recs = c.read_until("CLI_EXIT")
        assert recs[-2]["result"] == {"confirmed": True} and recs[-1]["reason"] == "deleted" and c.exit_code() == 0
        fake.script["delete_status"] = 500
        c2 = self._open(fake, child_factory)
        c2.send({"op": "delete", "op_id": "d1"})
        recs = c2.read_until("CLI_EXIT")
        assert recs[-2]["result"]["confirmed"] is False and c2.exit_code() == 1

    def test_exit_mid_turn_within_deadline_and_nothing_after(self, fake, child_factory):
        turn = _turn_ok(); turn["hold_after"] = 2; fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"}); c.read_until("EVENT", "t1")
        t0 = time.monotonic(); c.send({"op": "exit", "op_id": "e"})
        recs = c.read_until("CLI_EXIT", timeout=5)
        assert time.monotonic() - t0 < 2.5
        te = [r for r in recs if r["type"] == "TURN_END"][0]
        assert te["outcome"] == "cancelled_locally" and te["request_state"] == "admitted"
        assert c.exit_code() == 0 and c.remaining_output() == b""
        assert not any(m == "DELETE" for m, _, _ in fake.requests)

    @pytest.mark.parametrize("sig,code,reason", [(signal.SIGINT, 130, "sigint"), (signal.SIGTERM, 143, "sigterm")])
    def test_signals(self, fake, child_factory, sig, code, reason):
        c = self._open(fake, child_factory)
        c.proc.send_signal(sig)
        assert c.read_until("CLI_EXIT")[-1]["reason"] == reason and c.exit_code() == code

    def test_epipe_exits_without_hang(self, fake, child_factory):
        turn = _turn_ok(); turn["hold_after"] = 2; fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"}); c.read_until("EVENT", "t1")
        c.proc.stdout.close(); fake.release.set()
        assert c.exit_code(timeout=10) == 1

    def test_undrained_stdout_still_exits_on_sigterm(self, fake, child_factory):
        fake.script["turns"] = [{"big": 8 * 1024 * 1024}]
        c = self._open(fake, child_factory)
        c.stop_reading()                                   # reader thread stops draining; pipe fills
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        time.sleep(0.5)                                    # allowed: lets the pipe fill (second and last sleep)
        c.proc.send_signal(signal.SIGTERM)
        assert c.exit_code(timeout=5) == 143

    def test_version_floor_on_second_send_is_fatal_exit_2(self, fake, child_factory):
        t2 = _turn_ok(); t2["headers"] = {"X-Agnes-Min-Version": "999.0.0"}
        fake.script["turns"] = [_turn_ok(), t2]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"}); c.read_until("TURN_END", "t1")
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        recs = c.read_until("CLI_EXIT")
        assert any(r["type"] == "FATAL" and r["code"] == "version_floor" for r in recs) and c.exit_code() == 2

    def test_validation_errors_keep_loop_alive(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok()]
        c = self._open(fake, child_factory)
        c.proc.stdin.write(b"not json\n"); c.proc.stdin.write(b'{"op":"send"}\n'); c.proc.stdin.flush()
        assert c.read()["reason"] == "not_json_object" and c.read()["reason"] == "missing_op_id"
        c.send({"op": "history", "op_id": "dup"}); c.read_until("OP_RESULT", "dup")
        c.send({"op": "history", "op_id": "dup"})
        r = c.read(); assert r["reason"] == "duplicate_op_id" and r["op_id"] is None and r["rejected_op_id"] == "dup"
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        assert c.read_until("TURN_END", "t1")[-1]["outcome"] == "finished"
```

Check the exact version-floor header name in `cli/client.py::_check_version_headers` before writing `t2["headers"]`. Add `fake.script` keys `create_hold`, `messages_hold`, `upload_hold`, `raw_records` to the server as described.

- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_cli_chat_jsonl.py -q -x` — expected: all PASS. Any FAIL is a real defect in Tasks 4 to 6; fix there, never by loosening the test. Then run the impacted lane: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`.

- [ ] **Step 4: Commit**

```bash
git add tests/chat_jsonl_fake_server.py tests/test_cli_chat_jsonl.py
git commit -m "test(cli): subprocess tests for agnes chat --jsonl against a scriptable local server"
```

---

### Task 8: golden transcripts, changelog, docs

**Files:**
- Create: `tests/fixtures/chat_jsonl/{success,cancel_ack_first,cancel_turn_end_first,transport_uncertain,rejected_409,fatal_version_floor,death_without_exit}.jsonl`, `tests/test_cli_chat_jsonl_goldens.py`, `changelog.d/cli-chat-jsonl.md`
- Modify: `clients/macos/README.md` (the "Current CLI gaps" section and the "CLI contract" block), `docs/cli.md` (or the file that documents `agnes chat`: find it with `grep -rln "agnes chat" docs/*.md`)

- [ ] **Step 1: Generate the goldens from the subprocess harness, not by hand.** Add to `tests/test_cli_chat_jsonl.py` a helper `_record_transcript(child, path)` used by one test per golden that runs the scenario (same scripts as Task 7) and, when the env var `AGNES_REGEN_GOLDENS=1` is set, writes the raw stdout bytes to the fixture; otherwise asserts the produced records equal the fixture's records **modulo** the documented free fields (`sse_id` values, `cli_version`, timestamps inside `messages`). `death_without_exit.jsonl` is a transcript that ends after an `EVENT` with no `CLI_EXIT` (produced by `kill -9` on the child). Golden test:

```python
FREE_FIELDS = {"cli_version"}

def _normalize(rec):
    rec = dict(rec)
    for k in FREE_FIELDS: rec.pop(k, None)
    if rec.get("type") == "EVENT" and rec.get("sse_id"): rec["sse_id"] = "<id>"
    return rec

@pytest.mark.parametrize("name", ["success", "cancel_ack_first", "cancel_turn_end_first", "transport_uncertain", "rejected_409", "fatal_version_floor", "death_without_exit"])
def test_golden_parses_and_matches_vocabularies(name):
    lines = (FIXTURES / f"{name}.jsonl").read_bytes().split(b"\n")
    recs = [json.loads(l) for l in lines if l]
    assert recs[0]["type"] == "HELLO"
    for r in recs:
        assert r["type"] in {"HELLO", "SESSION", "EVENT", "TURN_END", "OP_RESULT", "CLI_ERROR", "FATAL", "CLI_EXIT"}
        assert "op_id" in r
    if name != "death_without_exit":
        assert recs[-1]["type"] == "CLI_EXIT"
```

The two cancel goldens are recorded with `cancel_hold` released before vs after the terminal event so both legal orderings exist as files for the Swift parser.

- [ ] **Step 2: Changelog fragment** `changelog.d/cli-chat-jsonl.md`:

```markdown
### Added
- `agnes chat <slug> --jsonl`: a machine-readable, long-lived session mode for desktop and editor clients — JSON commands on stdin (`send`, `cancel`, `upload`, `history`, `delete`, `exit`), AG-UI events and `TURN_END` completion records on stdout, one per line. Fails closed (`session_uncertain`) when the server cannot confirm a run stopped. Closes #1345.
- `agnes chat --session <id>`: resume an existing agent session (REPL or `--jsonl`); a resumed session is never deleted on exit.
- `agnes chat sessions [--limit N] [--json]`: list your conversations, the same rows as the web history rail.
```

- [ ] **Step 3: Docs.** In the CLI doc page add a "Machine mode (`--jsonl`)" section: the command table, the stdin op table, the stdout record table, the `TURN_END` classification table, the "cannot prove no running execution" caveat and the client obligations (stream-parse, no lifetime cap, discard an unterminated last line, `cancel` then `exit` on close, fresh session on `uncertain`). In `clients/macos/README.md` replace the #1345 paragraph under "Current CLI gaps" with a pointer to that section and the desktop obligations; update the "CLI contract" code block with the three new invocations.

- [ ] **Step 4: Run the fast lane** `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q` — expected: green (note pre-existing unrelated failures per the repo rule, confirm them on a clean stash).

- [ ] **Step 5: Commit**

```bash
git add tests/fixtures/chat_jsonl tests/test_cli_chat_jsonl_goldens.py tests/test_cli_chat_jsonl.py changelog.d/cli-chat-jsonl.md clients/macos/README.md docs/
git commit -m "docs(cli): chat --jsonl protocol reference, golden transcripts, changelog"
```
