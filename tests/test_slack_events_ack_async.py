"""Phase 0 — HTTP events endpoint must ack before the slow dispatch runs.

Regression for the latent duplicate-session bug: the old code did
`await dispatch_event(...)` before returning 200, so a >3s _handle_dm
(sandbox spawn) blew Slack's 3s budget and triggered retries. We assert the
handler returns near-instantly and dispatches exactly once.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.slack import router as slack_router
from tests._slack_vault import slack_vault_fixture  # noqa: F401
from tests._wait import wait_until

_SECRET = "ack-async-secret"


def _signed_post(client, payload: dict):
    body = json.dumps(payload).encode()
    ts = str(int(time.time()))
    base = f"v0:{ts}:".encode() + body
    sig = "v0=" + hmac.new(_SECRET.encode(), base, hashlib.sha256).hexdigest()
    return client.post(
        "/api/slack/events",
        content=body,
        headers={
            "X-Slack-Request-Timestamp": ts,
            "X-Slack-Signature": sig,
            "Content-Type": "application/json",
        },
    )


def test_events_endpoint_acks_before_slow_dispatch(monkeypatch, slack_vault):
    slack_vault(SLACK_SIGNING_SECRET=_SECRET)

    dispatched: list[dict] = []
    release = threading.Event()

    async def slow_dispatch(app, event):
        await asyncio.to_thread(release.wait, 5)
        dispatched.append(event)

    import app.api.slack as slack_api
    monkeypatch.setattr(slack_api, "dispatch_event", slow_dispatch)

    app = FastAPI()
    app.include_router(slack_router)

    event = {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1", "ts": "1.1", "text": "hi"}
    with TestClient(app) as client:
        try:
            resp = _signed_post(client, {"type": "event_callback", "event": event})
            acked_before_dispatch_finished = dispatched == []
        finally:
            release.set()
        wait_until(lambda: dispatched)

    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert acked_before_dispatch_finished
    assert dispatched == [event]


def test_url_verification_still_returns_challenge(monkeypatch, slack_vault):
    slack_vault(SLACK_SIGNING_SECRET=_SECRET)
    app = FastAPI()
    app.include_router(slack_router)
    with TestClient(app) as client:
        resp = _signed_post(client, {"type": "url_verification", "challenge": "xyz"})
    assert resp.status_code == 200
    assert resp.json() == {"challenge": "xyz"}


def test_bad_signature_rejected(monkeypatch, slack_vault):
    slack_vault(SLACK_SIGNING_SECRET=_SECRET)
    app = FastAPI()
    app.include_router(slack_router)
    with TestClient(app) as client:
        body = json.dumps({"type": "event_callback", "event": {}}).encode()
        resp = client.post(
            "/api/slack/events",
            content=body,
            headers={
                "X-Slack-Request-Timestamp": str(int(time.time())),
                "X-Slack-Signature": "v0=deadbeef",
                "Content-Type": "application/json",
            },
        )
    assert resp.status_code == 401
