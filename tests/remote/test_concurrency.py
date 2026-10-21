from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import pytest

from tests.remote._client import RemoteClient, brief, error_code, json_or_none

pytestmark = pytest.mark.remote

SHORT_PROMPT = "Reply with exactly the word PONG and nothing else."
TERMINAL_EVENTS = ("RUN_FINISHED", "RUN_ERROR")
RATE_LIMIT_MARKER = "429"
PROBE_JOB_KIND = "webhook-deliver"
SEMANTIC_APPLIES = 6
SEMANTIC_DOCUMENT = """version: "0.2.0.dev0"
semantic_model:
  - name: {name}
    description: RC regression concurrency probe model, safe to delete
    datasets:
      - name: {name}_ds
        source: rcqa.concurrency.nothing
        primary_key: [id]
        description: probe dataset
        fields:
          - name: id
            expression:
              dialects:
                - dialect: ANSI_SQL
                  expression: id
"""


@dataclass
class TurnResult:
    status: int
    code: str | None = None
    event_types: list[str] = field(default_factory=list)
    terminal: dict = field(default_factory=dict)


def _post_turn(base_url: str, token: str, timeout_s: float, session_id: str, barrier: threading.Barrier) -> TurnResult:
    with RemoteClient(base_url, token, timeout_s, label="analyst_a:pat") as client:
        barrier.wait()
        with client.stream("POST", f"/api/v1/sessions/{session_id}/messages", json={"input": SHORT_PROMPT}) as response:
            if response.status_code != 200:
                response.read()
                return TurnResult(status=response.status_code, code=error_code(response))
            result = TurnResult(status=200)
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[len("data:") :].strip())
                except json.JSONDecodeError:
                    continue
                result.event_types.append(str(event.get("type")))
                if event.get("type") in TERMINAL_EVENTS:
                    result.terminal = {k: event.get(k) for k in ("type", "code", "message") if k in event}
                    break
            return result


def test_concurrent_posts_admit_exactly_one_turn(analyst_a, analyst_agent, personas, remote_config):
    created = analyst_a.post(f"/api/v1/agents/{analyst_agent.slug}/sessions", json={})
    if created.status_code == 503 and error_code(created) == "chat_disabled":
        pytest.skip(f"F1b needs chat enabled on the instance; {brief(created)}")
    assert created.status_code == 201, f"F1b setup: agent session create must be 201; {brief(created)}"
    session_id = created.json()["session_id"]
    posts = remote_config.concurrent_posts
    barrier = threading.Barrier(posts, timeout=remote_config.http_timeout_s)
    try:
        with ThreadPoolExecutor(max_workers=posts) as pool:
            futures = [
                pool.submit(
                    _post_turn,
                    remote_config.base_url,
                    personas["analyst_a"].pat,
                    remote_config.stream_timeout_s,
                    session_id,
                    barrier,
                )
                for _ in range(posts)
            ]
            results = [f.result() for f in futures]
        transcript = analyst_a.get(f"/api/chat/sessions/{session_id}/messages")
    finally:
        analyst_a.delete(f"/api/v1/sessions/{session_id}")
    admitted = [r for r in results if r.status == 200]
    if any(RATE_LIMIT_MARKER in str(r.terminal.get("message", "")) for r in admitted):
        pytest.skip("F1b: the admitted turn was rate limited upstream (429); run is not valid evidence")
    statuses = sorted(r.status for r in results)
    refused_codes = sorted({str(r.code) for r in results if r.status != 200})
    assert len(admitted) == 1, (
        f"F1b/#2948: {posts} concurrent POSTs on one agent session must admit exactly one turn; statuses={statuses}"
    )
    assert all(r.status == 409 and r.code == "turn_in_flight" for r in results if r.status != 200), (
        f"F1b/#2948: every other POST must be 409 turn_in_flight; statuses={statuses} codes={refused_codes}"
    )
    assert transcript.status_code == 200, f"F1b: transcript read must be 200; {brief(transcript)}"
    body = json_or_none(transcript)
    rows = body.get("messages", []) if isinstance(body, dict) else body or []
    user_rows = [row for row in rows if isinstance(row, dict) and row.get("role") == "user"]
    assert len(user_rows) == 1, f"F1b/#2948: exactly one user row may reach the transcript, got {len(user_rows)}"


def _enqueue(
    base_url: str, token: str, timeout_s: float, key: str, barrier: threading.Barrier
) -> tuple[int, str | None]:
    with RemoteClient(base_url, token, timeout_s, label="admin") as client:
        barrier.wait()
        response = client.post("/api/jobs", json={"kind": PROBE_JOB_KIND, "payload": {}, "idempotency_key": key})
        job = (json_or_none(response) or {}).get("job") or {}
        return response.status_code, job.get("id")


def test_job_enqueue_dedups_on_idempotency_key(admin, remote_config):
    key = f"{remote_config.prefix}dedup-{uuid.uuid4().hex[:12]}"
    probe = remote_config.job_enqueues
    barrier = threading.Barrier(probe, timeout=remote_config.http_timeout_s)
    with ThreadPoolExecutor(max_workers=probe) as pool:
        futures = [
            pool.submit(
                _enqueue, remote_config.base_url, remote_config.admin_token, remote_config.http_timeout_s, key, barrier
            )
            for _ in range(probe)
        ]
        results = [f.result() for f in futures]
    statuses = sorted({status for status, _ in results})
    if statuses == [400]:
        pytest.skip(f"job kind {PROBE_JOB_KIND!r} is not registered on this instance")
    ids = {job_id for _, job_id in results}
    assert statuses == [202], f"JobQueue: every enqueue must be accepted (202); statuses={statuses}"
    assert len(ids) == 1 and None not in ids, (
        f"JobQueue idempotency: {probe} concurrent enqueues with one key must yield ONE live job, got {len(ids)} ids"
    )
    again = admin.post("/api/jobs", json={"kind": PROBE_JOB_KIND, "payload": {}, "idempotency_key": key})
    again_id = ((json_or_none(again) or {}).get("job") or {}).get("id")
    assert again.status_code == 202 and again_id in ids, (
        f"JobQueue idempotency: a repeat enqueue while the job is live must return the same job; {brief(again)}"
    )


def _burst(base_url: str, token: str, timeout_s: float, count: int, method: str, path: str, body: dict | None):
    barrier = threading.Barrier(count, timeout=timeout_s)

    def send() -> tuple[int, dict]:
        with RemoteClient(base_url, token, timeout_s) as client:
            barrier.wait()
            response = client.request(method, path, json=body)
            parsed = json_or_none(response)
            return response.status_code, parsed if isinstance(parsed, dict) else {"code": error_code(response)}

    with ThreadPoolExecutor(max_workers=count) as pool:
        return [f.result() for f in [pool.submit(send) for _ in range(count)]]


def test_concurrent_identical_semantic_apply_never_500s(admin, remote_config):
    name = f"{remote_config.slug_prefix.replace('-', '_')}concurrent_model"
    document = SEMANTIC_DOCUMENT.format(name=name)
    try:
        results = _burst(
            remote_config.base_url,
            remote_config.admin_token,
            remote_config.http_timeout_s,
            SEMANTIC_APPLIES,
            "POST",
            "/api/semantic-models/apply",
            {"document": document},
        )
    finally:
        cleanup = admin.delete(f"/api/admin/semantic-models/{name}")
    statuses = sorted(status for status, _ in results)
    assert all(status == 200 for status in statuses), (
        f"C5-005: {SEMANTIC_APPLIES} concurrent applies of one document must each create-or-replace (200), "
        f"never 500; statuses={statuses}"
    )
    assert {b.get("outcome") for _, b in results} == {"applied"}, f"C5-005: every apply must be applied; {results}"
    assert cleanup.status_code in (200, 204), f"C5-005 cleanup: deleting the probe model failed; {brief(cleanup)}"
