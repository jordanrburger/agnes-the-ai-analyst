"""Arm executors -- one per workbook arm (Framework sheet, design spec Sec
14.1).

  A0  Claude, no connectors, no tools -- the frozen prompt string verbatim
      through the Anthropic Messages API. The hallucination floor.
  A4  Agnes -- run as a given persona (a bearer token per persona, read from
      an env var named in the run-config) through a PLUGGABLE surface. Two
      surfaces are named in the design: `chat` (implemented here, against
      the same one-shot request/response endpoint `agnes agent ask` uses --
      `POST /api/v1/agents/{slug}/responses`, polling `GET /api/v1/jobs/{id}`
      on a 202 -- see cli/commands/agent.py) and `slack` (the interface is
      defined below; not implemented yet -- needed later for the "Slack
      must answer identically" parity run, design spec Sec 13.2/15.5).

Every executor runs SEQUENTIALLY, one call at a time -- three runs per
prompt per arm, never deduped or cached (Framework!B30: "variance is a
result, not noise").
"""

from __future__ import annotations

import abc
import hashlib
import json
import os
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from scripts.eval.prompts import Prompt
from scripts.eval.records import RunRecord, TokenCounts, ToolCall, Turn
from scripts.eval.tool_chain import extract_tool_calls
from src.tool_call_capture import MalformedTranscript

_ANTHROPIC_TIMEOUT_S = 120.0
_MESSAGES_PAGE_SIZE = 500
_FINISHED_TOOL_STATES = ("output-available", "output-error")
_AGENT_PAT_REFUSED = "persona token cannot read tool results; use the persona user's PAT, not an agent PAT"


class ArmExecutionError(RuntimeError):
    """A run could not be completed at all (transport failure, auth
    failure, exhausted poll budget, ...). The caller records this as an
    `errors` entry on a still-written `RunRecord` rather than losing the
    attempt -- "the run is the artifact" applies to failed runs too."""


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ArmExecutor(abc.ABC):
    arm: str

    @abc.abstractmethod
    def run(
        self,
        prompt: Prompt,
        *,
        persona: str | None,
        run_index: int,
        round_id: str,
    ) -> RunRecord: ...


# ---------------------------------------------------------------------------
# A0 / A3 -- bare Anthropic API, no tools (A3 adds the context pack as system)
# ---------------------------------------------------------------------------


class AnthropicArm(ArmExecutor):
    """A0 and A3: `claude-sonnet-5` (configurable) via the Anthropic Messages
    API, no tool schema, the prompt string verbatim as the sole user turn.

    A0 sends nothing but the prompt. A3 (`arm="A3"`) adds the seed/context
    pack as a `system` turn with `cache_control: ephemeral`, so runs 2..N of
    a round read the pack from the prompt cache -- those tokens land in
    `TokenCounts.cache_read_tokens` / `cache_creation_tokens`, tracked
    separately and never folded into `total`, so a cache hit cannot make A3
    look artificially cheap (README!C24). `system` (inline text) and
    `system_file` (a path, resolved against the current working directory
    and read ONCE here at construction) are mutually exclusive. When a pack
    is configured, `raw` carries its sha256 and the resolved path so every
    record is pinned to the exact pack version; with no pack the request and
    the record are byte-identical to what A0 always produced."""

    def __init__(
        self,
        *,
        arm: str = "A0",
        model: str = "claude-sonnet-5",
        api_key_env: str = "ANTHROPIC_API_KEY",
        max_tokens: int = 4096,
        system: str | None = None,
        system_file: str | None = None,
        cache_system: bool = True,
    ) -> None:
        if system is not None and system_file is not None:
            raise ValueError("`system` and `system_file` are mutually exclusive -- configure exactly one")
        self.arm = arm
        self.model = model
        self.api_key_env = api_key_env
        self.max_tokens = max_tokens
        self.cache_system = cache_system
        self.system_path: Path | None = None
        if system_file is not None:
            self.system_path = Path(system_file).resolve()
            # Decoded from the raw bytes (no newline translation) so the sha256
            # below equals `sha256sum <file>` on the operator's side.
            system = self.system_path.read_bytes().decode("utf-8")
        self.system = system
        self.system_sha256: str | None = None if system is None else hashlib.sha256(system.encode("utf-8")).hexdigest()

    def run(self, prompt: Prompt, *, persona: str | None, run_index: int, round_id: str) -> RunRecord:
        started_at = _now_iso()
        api_key = os.environ.get(self.api_key_env)
        if not api_key:
            return RunRecord(
                round=round_id,
                arm=self.arm,
                prompt_id=prompt.id,
                run_index=run_index,
                persona=persona,
                source="api",
                transcript=[],
                started_at=started_at,
                completed_at=_now_iso(),
                tokens=TokenCounts(),
                turns=0,
                errors=[f"missing env var {self.api_key_env}"],
            )
        try:
            import anthropic

            client = anthropic.Anthropic(api_key=api_key, timeout=_ANTHROPIC_TIMEOUT_S)
            request: dict[str, Any] = {
                "model": self.model,
                "max_tokens": self.max_tokens,
                "messages": [{"role": "user", "content": prompt.text}],
            }
            if self.system is not None:
                block: dict[str, Any] = {"type": "text", "text": self.system}
                if self.cache_system:
                    block["cache_control"] = {"type": "ephemeral"}
                request["system"] = [block]
            response = client.messages.create(**request)
        except Exception as exc:  # noqa: BLE001 -- any SDK/transport failure is a run failure, not a crash
            return RunRecord(
                round=round_id,
                arm=self.arm,
                prompt_id=prompt.id,
                run_index=run_index,
                persona=persona,
                source="api",
                transcript=[Turn(role="user", content=prompt.text, ts=started_at)],
                started_at=started_at,
                completed_at=_now_iso(),
                tokens=TokenCounts(),
                turns=1,
                errors=[f"{type(exc).__name__}: {exc}"],
            )
        answer = "".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        usage = response.usage
        raw: dict[str, Any] = {"model": self.model, "stop_reason": getattr(response, "stop_reason", None)}
        if self.system is not None:
            raw["system_sha256"] = self.system_sha256
            raw["system_path"] = None if self.system_path is None else str(self.system_path)
        return RunRecord(
            round=round_id,
            arm=self.arm,
            prompt_id=prompt.id,
            run_index=run_index,
            persona=persona,
            source="api",
            transcript=[
                Turn(role="user", content=prompt.text, ts=started_at),
                Turn(role="assistant", content=answer, ts=_now_iso()),
            ],
            started_at=started_at,
            completed_at=_now_iso(),
            tokens=TokenCounts(
                input_tokens=getattr(usage, "input_tokens", None),
                output_tokens=getattr(usage, "output_tokens", None),
                cache_read_tokens=getattr(usage, "cache_read_input_tokens", None),
                cache_creation_tokens=getattr(usage, "cache_creation_input_tokens", None),
            ),
            turns=1,
            answer=answer,
            raw=raw,
        )


# ---------------------------------------------------------------------------
# A4 -- Agnes, via a pluggable surface
# ---------------------------------------------------------------------------


class AgentSurface(abc.ABC):
    """The pluggable transport A4 runs over. `chat` is implemented; `slack`
    is reserved -- design spec Sec 13.2/15.5 requires the ten prompts to
    also run through Slack for the surface-parity check, but that is a
    later step (the parity check itself compares two already-recorded
    rounds, it doesn't need a new surface class until Slack driving is
    built)."""

    @abc.abstractmethod
    def ask(self, prompt_text: str, *, token: str, timeout_s: float) -> dict[str, Any]:
        """Return `{"answer": str, "raw": dict}` on success. Raise
        `ArmExecutionError` on any failure (never returns a partial/None
        answer silently)."""

    def fetch_tool_calls(self, result: dict[str, Any], *, token: str, timeout_s: float) -> list[ToolCall] | None:
        """Ordered tool calls for a completed `ask`, or `None` when this
        surface cannot observe them.

        Optional capability, not an abstract method: a surface that has no
        transcript endpoint is a legitimate surface, and forcing it to
        implement a stub would put the "unobserved" decision in the wrong
        place. `None` (not `[]`) is the answer for every un-observable case —
        see `RunRecord.tool_calls` for why that distinction is load-bearing.
        """
        return None

    def fetch_tool_results(
        self, result: dict[str, Any], *, token: str, timeout_s: float
    ) -> list[dict[str, str]] | None:
        return None

    def fetch_sources(self, result: dict[str, Any], *, token: str, timeout_s: float) -> dict[str, Any] | None:
        return None

    def session_id(self, result: dict[str, Any]) -> str | None:
        return None


def finished_tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            raise MalformedTranscript(f"transcript row is {type(message).__name__}, not an object")
        parts = message.get("parts")
        if parts is not None and not isinstance(parts, list):
            raise MalformedTranscript(f"`parts` is {type(parts).__name__}, not a list")
        for part in parts or []:
            if not isinstance(part, dict) or part.get("type") != "tool":
                continue
            if part.get("state") not in _FINISHED_TOOL_STATES:
                continue
            name = part.get("tool") or part.get("name")
            if not name:
                continue
            result = part.get("result")
            content = result if isinstance(result, str) else json.dumps(result, sort_keys=True, default=str)
            failed = part.get("state") == "output-error" or bool(part.get("is_error"))
            out.append({"tool": str(name), "content": content, "is_error": failed})
    return out


class JobFailed(ArmExecutionError):
    def __init__(self, message: str, code: str | None, session_id: str | None) -> None:
        super().__init__(message)
        self.code = code
        self.session_id = session_id


def _response_failure(resp: httpx.Response) -> ArmExecutionError:
    message = f"POST /responses -> {resp.status_code}: {resp.text[:500]}"
    try:
        body = resp.json()
    except ValueError:
        return ArmExecutionError(message)
    details = body.get("detail") if isinstance(body, dict) and isinstance(body.get("detail"), dict) else body
    if not isinstance(details, dict) or not details.get("code"):
        return ArmExecutionError(message)
    session_id = details.get("session_id")
    return JobFailed(message, str(details["code"]), str(session_id) if session_id else None)


class AskTimeLimit(ArmExecutionError):
    def __init__(self, message: str, result: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.result = result


class ChatSurface(AgentSurface):
    """One-shot request/response over `POST /api/v1/agents/{slug}/
    responses`, polling `GET /api/v1/jobs/{id}` on a `202` -- the same two
    endpoints `agnes agent ask` uses (cli/commands/agent.py). Implemented
    directly against `httpx` rather than importing the `cli` package: this
    harness has no other dependency on the CLI's Typer app, config
    resolution, or credential store (a persona's token comes from an env
    var named in the run-config, not `agnes login`)."""

    _POLL_INTERVAL_S = 2.0
    _TERMINAL_STATUSES = ("completed", "failed")

    def __init__(self, base_url: str, agent_slug: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.agent_slug = agent_slug
        #: Test-only hook -- `httpx.MockTransport` lets tests exercise the
        #: 200/202-poll logic without a live server. `None` (default) uses
        #: httpx's normal network transport.
        self._transport = transport

    def ask(self, prompt_text: str, *, token: str, timeout_s: float) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}"}
        deadline = time.monotonic() + timeout_s
        with httpx.Client(
            base_url=self.base_url, headers=headers, timeout=timeout_s + 10.0, transport=self._transport
        ) as client:
            resp = client.post(
                f"/api/v1/agents/{self.agent_slug}/responses",
                json={"input": prompt_text, "timeout_s": timeout_s},
            )
            if resp.status_code == 200:
                body = resp.json()
                result = {"answer": body.get("answer"), "raw": body}
                if time.monotonic() >= deadline:
                    raise AskTimeLimit(f"the answer took longer than {timeout_s:.0f}s", result)
                return result
            if resp.status_code == 202:
                job_id = resp.json()["job_id"]
                return self._poll_job(client, job_id, deadline, timeout_s)
            raise _response_failure(resp)

    @staticmethod
    def _session_id(result: dict[str, Any]) -> str | None:
        """`session_id` out of either response shape.

        The 200 path returns the answer body directly; the 202 path returns
        the JOB envelope, where the same field sits one level down under
        `result`. A reader that only checked the top level captured nothing on
        every async run — which is most of them, since a real agent turn
        rarely finishes inside the sync window.
        """
        raw = result.get("raw") or {}
        if not isinstance(raw, dict):
            return None
        sid = raw.get("session_id")
        if sid:
            return str(sid)
        inner = raw.get("result")
        if isinstance(inner, dict) and inner.get("session_id"):
            return str(inner["session_id"])
        return None

    def fetch_tool_calls(self, result: dict[str, Any], *, token: str, timeout_s: float) -> list[ToolCall] | None:
        """Read the run's transcript and return its ordered tool calls.

        Best-effort by construction: this runs AFTER the answer is already in
        hand, so any failure here must cost the observation and never the run.
        Every failure path returns `None` — the honest "unobserved" — rather
        than `[]`, which would report that the agent called nothing and show
        up as a chain regression that never happened.
        """
        session_id = self._session_id(result)
        if not session_id:
            return None
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {token}"},
                timeout=timeout_s,
                transport=self._transport,
            ) as client:
                messages = self._fetch_messages(client, session_id)
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(messages, list):
            return None
        try:
            return extract_tool_calls(messages)
        except Exception:  # noqa: BLE001 - see the docstring: never cost the run
            # `extract_tool_calls` type-checks every container it walks, so
            # this should be unreachable. It is here because the cost of being
            # wrong is asymmetric: an unforeseen payload shape must lose the
            # OBSERVATION, never the answer that has already been paid for and
            # cannot be re-run for free.
            return None

    def session_id(self, result: dict[str, Any]) -> str | None:
        return self._session_id(result)

    def fetch_sources(self, result: dict[str, Any], *, token: str, timeout_s: float) -> dict[str, Any] | None:
        session_id = self._session_id(result)
        if not session_id:
            return None
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {token}"},
                timeout=timeout_s,
                transport=self._transport,
            ) as client:
                messages = self._messages(client, session_id)
        except (ArmExecutionError, ValueError):
            return None
        answers = [m for m in messages if isinstance(m, dict) and m.get("role") == "assistant"]
        sources = answers[-1].get("sources") if answers else None
        return sources if isinstance(sources, dict) else None

    def fetch_tool_results(
        self, result: dict[str, Any], *, token: str, timeout_s: float
    ) -> list[dict[str, Any]] | None:
        session_id = self._session_id(result)
        if not session_id:
            return None
        with httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout_s,
            transport=self._transport,
        ) as client:
            messages = self._messages(client, session_id)
        try:
            return finished_tool_results(messages)
        except MalformedTranscript as exc:
            raise ArmExecutionError(f"session {session_id} transcript is malformed: {exc}") from exc

    def _messages(self, client: httpx.Client, session_id: str) -> list[dict[str, Any]]:
        path = f"/api/chat/sessions/{session_id}/messages"
        params: dict[str, Any] = {"limit": _MESSAGES_PAGE_SIZE}
        out: list[dict[str, Any]] = []
        while True:
            try:
                resp = client.get(path, params=params)
            except httpx.HTTPError as exc:
                raise ArmExecutionError(f"GET {path} failed: {exc}") from exc
            if resp.status_code in (401, 403):
                raise ArmExecutionError(f"GET {path} -> {resp.status_code}: {_AGENT_PAT_REFUSED}")
            if resp.status_code != 200:
                raise ArmExecutionError(f"GET {path} -> {resp.status_code}: {resp.text[:500]}")
            body = resp.json()
            page = body.get("messages") if isinstance(body, dict) else None
            if not isinstance(page, list):
                raise ArmExecutionError(f"GET {path} returned no paged `messages` list")
            out += page
            cursor = body.get("next_cursor")
            if not cursor:
                return out
            params = {"limit": _MESSAGES_PAGE_SIZE, "cursor": cursor}

    def _fetch_messages(self, client: httpx.Client, session_id: str) -> Any:
        """The run's messages, from whichever transcript endpoint the token can read.

        The legacy chat endpoint is tried FIRST because it alone returns
        `parts` — the ordered array this module grades. `/api/v1/sessions/{id}`
        returns only the positionless `tool_calls` projection, which
        `extract_tool_calls` records in list order: less faithful, and the
        module already treats that as the honest second-best for a row with no
        `parts`.

        The fallback exists because an AGENT PAT cannot reach the chat
        endpoint at all: `app/auth/pat_resolver.py` allows an agent PAT only
        under `/api/v1/agents/`, `/api/v1/sessions/` and `/api/v1/jobs/`, so
        the very credential the A4 arm is meant to run on got a 401 here and
        recorded every completed run as unobserved (#2531 review).
        """
        try:
            return self._messages(client, session_id)
        except ArmExecutionError:
            pass
        resp = client.get(f"/api/v1/sessions/{session_id}")
        if resp.status_code != 200:
            return None
        body = resp.json()
        return body.get("messages") if isinstance(body, dict) else None

    def _poll_job(self, client: httpx.Client, job_id: str, deadline: float, timeout_s: float) -> dict[str, Any]:
        while True:
            resp = client.get(f"/api/v1/jobs/{job_id}")
            if resp.status_code != 200:
                raise ArmExecutionError(f"GET /jobs/{job_id} -> {resp.status_code}: {resp.text[:500]}")
            job = resp.json()
            if job.get("status") in self._TERMINAL_STATUSES:
                break
            if time.monotonic() >= deadline:
                raise AskTimeLimit(f"job {job_id} did not complete in {timeout_s:.0f}s (status={job.get('status')})")
            time.sleep(self._POLL_INTERVAL_S)
        if job.get("status") != "completed":
            error = job.get("error")
            details = error if isinstance(error, dict) else {}
            raise JobFailed(
                f"job {job_id} did not complete (status={job.get('status')}, error={str(error or '')[:500]})",
                str(details["code"]) if details.get("code") else None,
                str(details["session_id"]) if details.get("session_id") else None,
            )
        result = job.get("result") or {}
        answer = {"answer": result.get("answer"), "raw": job}
        if time.monotonic() >= deadline:
            raise AskTimeLimit(f"job {job_id} finished after {timeout_s:.0f}s", answer)
        return answer


Responder = Callable[[list[dict[str, Any]]], dict[str, str] | None]


def sse_events(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    data: list[str] = []
    for line in lines:
        if line.startswith("data:"):
            data.append(line[5:].strip())
        elif not line.strip() and data:
            yield json.loads("\n".join(data))
            data = []
    if data:
        yield json.loads("\n".join(data))


class InteractiveChatSurface(ChatSurface):
    def __init__(
        self,
        base_url: str,
        agent_slug: str,
        *,
        responder: Responder,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(base_url, agent_slug, transport=transport)
        self.responder = responder

    def ask(self, prompt_text: str, *, token: str, timeout_s: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        with httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout_s + 10.0,
            transport=self._transport,
        ) as client:
            created = client.post(f"/api/v1/agents/{self.agent_slug}/sessions", json={})
            if created.status_code != 201:
                raise ArmExecutionError(f"POST /sessions -> {created.status_code}: {created.text[:500]}")
            session_id = str(created.json()["session_id"])
            raw: dict[str, Any] = {"session_id": session_id, "questions": [], "replies": []}
            answer = ""
            path = f"/api/v1/sessions/{session_id}/messages"
            with client.stream("POST", path, json={"input": prompt_text, "interactive": True}) as resp:
                if resp.status_code != 200:
                    raise ArmExecutionError(f"POST {path} -> {resp.status_code}: {resp.read()[:500]!r}")
                finished = False
                for event in sse_events(resp.iter_lines()):
                    kind = event.get("type")
                    if kind == "TEXT_MESSAGE_END":
                        answer = str(event.get("content") or answer)
                    if time.monotonic() >= deadline:
                        raise AskTimeLimit(
                            f"session {session_id} did not finish in {timeout_s:.0f}s",
                            {"answer": answer, "raw": raw},
                        )
                    if kind == "QUESTION_REQUEST":
                        raw["questions"].append(event)
                        raw["replies"].append(self._reply(client, session_id, event))
                    elif kind == "RUN_ERROR":
                        raise ArmExecutionError(f"session {session_id} run failed: {event.get('message')}")
                    elif kind == "RUN_FINISHED":
                        finished = True
                        break
                if not finished:
                    raise ArmExecutionError(f"session {session_id} stream ended before RUN_FINISHED")
        return {"answer": answer, "raw": raw}

    def _reply(self, client: httpx.Client, session_id: str, event: dict[str, Any]) -> dict[str, Any]:
        questions = [q for q in event.get("questions") or [] if isinstance(q, dict)]
        answers = self.responder(questions)
        body: dict[str, Any] = {"answers": answers} if answers else {"dismissed": True}
        path = f"/api/v1/sessions/{session_id}/questions/{event.get('request_id')}"
        resp = client.post(path, json=body)
        if resp.status_code != 202:
            raise ArmExecutionError(f"POST {path} -> {resp.status_code}: {resp.text[:500]}")
        return {"request_id": event.get("request_id"), **body, "outcome": resp.json().get("outcome")}


class SlackSurface(AgentSurface):
    """Reserved -- driving A4 through Slack instead of chat is needed for
    the surface-parity run (design spec Sec 13.2: "Slack must answer
    identically") but is not implemented in this build-order step."""

    def ask(self, prompt_text: str, *, token: str, timeout_s: float) -> dict[str, Any]:
        raise NotImplementedError("SlackSurface is not implemented yet -- use ChatSurface")


class AgnesArm(ArmExecutor):
    """A4: Agnes + seed pack + knowledge graph, run as a persona via a
    pluggable `AgentSurface`. `persona_tokens` maps a persona name (e.g.
    "principal", "associate") to the env var holding that persona's bearer
    token -- never the token value itself, so a run-config committed by
    accident carries no secret."""

    arm = "A4"

    def __init__(
        self,
        surface: AgentSurface,
        *,
        persona_tokens: dict[str, str],
        timeout_s: float = 120.0,
        arm: str = "A4",
    ) -> None:
        self.arm = arm
        self.surface = surface
        self.persona_tokens = persona_tokens
        self.timeout_s = timeout_s

    def run(self, prompt: Prompt, *, persona: str | None, run_index: int, round_id: str) -> RunRecord:
        started_at = _now_iso()
        if persona is None:
            errors = ["A4 requires a persona (principal/associate) -- see run-config `personas`"]
            token_env = None
        else:
            token_env = self.persona_tokens.get(persona)
            errors = [f"no persona_tokens entry for persona {persona!r}"] if token_env is None else []
        token = os.environ.get(token_env, "") if token_env else ""
        if not errors and not token:
            errors = [f"missing env var {token_env} for persona {persona!r}"]
        if errors:
            return RunRecord(
                round=round_id,
                arm=self.arm,
                prompt_id=prompt.id,
                run_index=run_index,
                persona=persona,
                source="api",
                transcript=[],
                started_at=started_at,
                completed_at=_now_iso(),
                tokens=TokenCounts(),
                turns=0,
                errors=errors,
            )
        try:
            result = self.surface.ask(prompt.text, token=token, timeout_s=self.timeout_s)
        except ArmExecutionError as exc:
            return RunRecord(
                round=round_id,
                arm=self.arm,
                prompt_id=prompt.id,
                run_index=run_index,
                persona=persona,
                source="api",
                transcript=[Turn(role="user", content=prompt.text, ts=started_at)],
                started_at=started_at,
                completed_at=_now_iso(),
                tokens=TokenCounts(),
                turns=1,
                errors=[str(exc)],
            )
        answer = result.get("answer")
        # After the answer, never instead of it: a transcript read that fails
        # costs the observation (`None`), not the run.
        tool_calls = self.surface.fetch_tool_calls(result, token=token, timeout_s=self.timeout_s)
        raw = dict(result.get("raw") or {})
        raw["session_id"] = self.surface.session_id(result)
        capture_errors: list[str] = []
        try:
            tool_results = self.surface.fetch_tool_results(result, token=token, timeout_s=self.timeout_s)
        except ArmExecutionError as exc:
            tool_results = None
            capture_errors.append(str(exc))
        if tool_results is None and not capture_errors:
            capture_errors.append("tool results unobservable: the response carried no session_id")
        raw["tool_results"] = tool_results
        return RunRecord(
            round=round_id,
            arm=self.arm,
            prompt_id=prompt.id,
            run_index=run_index,
            persona=persona,
            source="api",
            transcript=[
                Turn(role="user", content=prompt.text, ts=started_at),
                Turn(role="assistant", content=answer or "", ts=_now_iso()),
            ],
            started_at=started_at,
            completed_at=_now_iso(),
            tokens=TokenCounts(),  # Agnes token visibility per README!C24 -- filled by the caller/OTel export, not this HTTP client
            turns=1,
            answer=answer,
            raw=raw,
            tool_calls=tool_calls,
            errors=capture_errors,
        )
