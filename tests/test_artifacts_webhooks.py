"""Change webhooks — service-level (wave 2 Task 5, spec §3).

Exercises ``ArtifactsService.create_webhook``/``list_webhooks``/
``delete_webhook``/``notify_changed`` against small in-memory fakes — same
rationale as ``tests/test_artifacts_readership.py``. The repository
CONTRACT (id shape, scoping, only-the-hash storage) is
``tests/db_pg/test_artifact_webhooks_pg.py``; the SSRF guard itself is
``tests/test_webhook_delivery.py`` (V1b's agent-webhooks suite, shared code).
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from src.artifacts.errors import InvalidContent, NotFound, QuotaExceeded
from src.artifacts.service import ArtifactsService


class _FakeRepo:
    def __init__(self, artifact: dict) -> None:
        self._pub = artifact

    def get(self, artifact_id: str) -> dict | None:
        return dict(self._pub) if artifact_id == self._pub["id"] else None


class _FakeWebhooks:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self._n = 0

    def create(
        self,
        artifact_id: str,
        *,
        url: str,
        signing_key: str,
        events: list,
        created_by: str,
        cap=None,
        webhook_id=None,
        auth_header_name=None,
        auth_header_value_enc=None,
    ) -> dict | None:
        if cap is not None and len(self.list(artifact_id)) >= cap:
            return None
        self._n += 1
        row = {
            "id": webhook_id or f"awh_{self._n}",
            "auth_header_name": auth_header_name,
            "auth_header_value_enc": auth_header_value_enc,
            "artifact_id": artifact_id,
            "url": url,
            "signing_key": signing_key,
            "events": list(events),
            "active": True,
            "created_by": created_by,
            "failures": 0,
        }
        self.rows[row["id"]] = row
        return dict(row)

    def list(self, artifact_id: str) -> list[dict]:
        return [dict(r) for r in self.rows.values() if r["artifact_id"] == artifact_id]

    def delete(self, artifact_id: str, webhook_id: str) -> bool:
        row = self.rows.get(webhook_id)
        if row is None or row["artifact_id"] != artifact_id:
            return False
        del self.rows[webhook_id]
        return True


class _FakeJobs:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, dict]] = []

    def enqueue(self, kind: str, payload: dict) -> None:
        self.enqueued.append((kind, payload))


def _pub(**over: Any) -> dict:
    base = {"id": "pub_1", "share_id": "s1"}
    base.update(over)
    return base


def _service(artifact: dict, *, webhooks: _FakeWebhooks | None = None) -> ArtifactsService:
    svc = ArtifactsService(
        repo=_FakeRepo(artifact),
        comments_repo=None,
        store=None,
        limits={"max_webhooks_per_artifact": 5},
        config={"host": "hub.agnes.example.com"},
    )
    svc._webhooks = webhooks if webhooks is not None else _FakeWebhooks()
    return svc


@pytest.fixture(autouse=True)
def _stub_url_validation(monkeypatch):
    """The SSRF guard itself is somebody else's test — stub it here so this
    file stays about the service's own contract."""

    def _validate(url: str) -> str:
        if "internal" in url:
            raise ValueError("refused")
        return "203.0.113.1"

    monkeypatch.setattr(ArtifactsService, "_webhook_url_validator", staticmethod(lambda: _validate))


def test_create_webhook_returns_the_secret_once():
    svc = _service(_pub())

    row = svc.create_webhook(
        actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["version"]
    )

    assert row["secret"].startswith("whsec_")
    # The stored key never leaves the service — the one-time `secret` is the
    # only time anyone sees it.
    assert "signing_key" not in row and "secret_hash" not in row


def test_create_webhook_stores_the_secret_it_returned_as_the_signing_key():
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)

    row = svc.create_webhook(
        actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["version"]
    )

    assert webhooks.rows[row["id"]]["signing_key"] == row["secret"]


def test_create_webhook_refuses_an_unresolvable_or_ssrf_url():
    svc = _service(_pub())

    with pytest.raises(InvalidContent):
        svc.create_webhook(
            actor={"id": "u1"}, artifact_id="pub_1", url="https://internal.example/hook", events=["version"]
        )


def test_create_webhook_refuses_an_event_outside_the_vocabulary():
    svc = _service(_pub())

    with pytest.raises(InvalidContent):
        svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["bogus"])


def test_create_webhook_accepts_the_expiry_event():
    """Expiry reminders (spec 2026-09-26 §1) reach URL webhooks subscribed
    to ``expiry``."""
    svc = _service(_pub())

    row = svc.create_webhook(
        actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["expiry", "version"]
    )

    assert row["events"] == ["expiry", "version"]


def test_create_webhook_without_events_never_subscribes_to_expiry():
    """Expiry reminders are opt-in: omitting ``events`` subscribes to every
    kind except ``expiry``."""
    from src.artifacts.service import DEFAULT_WEBHOOK_EVENTS

    svc = _service(_pub())

    row = svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=None)

    assert row["events"] == ["read", "version", "comment"]
    assert "expiry" not in DEFAULT_WEBHOOK_EVENTS


def test_create_webhook_requires_at_least_one_event():
    svc = _service(_pub())

    with pytest.raises(InvalidContent):
        svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=[])


def test_create_webhook_caps_at_five_per_artifact():
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    for _ in range(5):
        svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["read"])

    with pytest.raises(QuotaExceeded):
        svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["read"])


def test_list_webhooks_never_exposes_a_secret():
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["read"])

    listed = svc.list_webhooks("pub_1")

    assert listed and all("secret" not in row for row in listed)
    # ``signing_key`` is the HMAC key: returning it would let any manager
    # forge deliveries after the one-time secret is gone.
    assert all("signing_key" not in row for row in listed)


def test_public_webhook_strips_the_signing_key():
    from src.artifacts.service import public_webhook

    row = {"id": "awh_1", "url": "https://example.com/hook", "signing_key": "k", "secret_hash": "h", "events": ["read"]}

    assert public_webhook(row) == {
        "id": "awh_1",
        "url": "https://example.com/hook",
        "events": ["read"],
        "auth_header_name": None,
        "auth_header_set": False,
    }
    assert row["signing_key"] == "k"  # the caller's dict is not mutated


def test_delete_webhook_scoped_to_its_artifact():
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    row = svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["read"])

    with pytest.raises(NotFound):
        svc.delete_webhook(artifact_id="other", webhook_id=row["id"])

    svc.delete_webhook(artifact_id="pub_1", webhook_id=row["id"])
    assert svc.list_webhooks("pub_1") == []


def test_notify_changed_enqueues_one_delivery_per_matching_active_webhook(monkeypatch):
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["version"])
    svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook2", events=["comment"])
    jobs = _FakeJobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: jobs)

    svc.notify_changed("pub_1", "version")

    assert len(jobs.enqueued) == 1
    kind, payload = jobs.enqueued[0]
    assert kind == "artifact-webhook-deliver"
    body = payload["body"]
    assert body["event"] == "artifact.changed"
    assert body["artifact_id"] == "pub_1"
    assert body["kinds"] == ["version"]
    assert body["url"] == "https://hub.agnes.example.com/p/s1"
    assert "event_id" in body and "ts" in body
    # The documented contract (docs/artifacts.md -> Webhooks), exactly: delivery
    # metadata only, never content or reader identity.
    assert set(body) == {"event", "artifact_id", "url", "kinds", "ts", "event_id"}


def test_notify_changed_never_sends_the_expiry_kind(monkeypatch):
    """``expiry`` is sent by the reminder job only, never as a change."""
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["expiry"])
    jobs = _FakeJobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: jobs)
    monkeypatch.setattr(ArtifactsService, "_fan_out_watches", lambda *_a, **_kw: None)

    svc.notify_changed("pub_1", "expiry")

    assert jobs.enqueued == []


def test_notify_changed_skips_inactive_webhooks(monkeypatch):
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    row = svc.create_webhook(
        actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["version"]
    )
    webhooks.rows[row["id"]]["active"] = False
    jobs = _FakeJobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: jobs)

    svc.notify_changed("pub_1", "version")

    assert jobs.enqueued == []


def test_notify_changed_is_a_noop_outside_the_event_vocabulary(monkeypatch):
    svc = _service(_pub())
    jobs = _FakeJobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: jobs)

    svc.notify_changed("pub_1", "not-a-real-kind")

    assert jobs.enqueued == []


def test_a_receiver_verifies_with_the_plain_recipe_and_the_secret_it_was_shown():
    """The standard recipe — HMAC-SHA256 of the raw body keyed with the secret
    shown once — reproduces exactly the header a delivery carries. (Signing
    with sha256(secret) used to make this recipe fail for every receiver.)"""
    import hashlib as _hashlib
    import hmac

    from app.chat.webhook_delivery import sign

    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    row = svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=["read"])
    body = b'{"event":"artifact.changed","kinds":["version"]}'

    # What the worker puts in `x-agnes-signature` (it signs with the stored key).
    header = sign(webhooks.rows[row["id"]]["signing_key"], body)
    # What a receiver computes from nothing but the secret it was shown.
    expected = "sha256=" + hmac.new(row["secret"].encode(), body, _hashlib.sha256).hexdigest()

    assert hmac.compare_digest(header, expected)


# ---------------------------------------------------------------------------
# "Send test" — one synchronous delivery (detail-page redesign)
# ---------------------------------------------------------------------------
class _RecordingSender:
    def __init__(self, *, status: int = 204, raises: Exception | None = None) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.headers: list[dict | None] = []
        self._status = status
        self._raises = raises

    def __call__(self, url: str, secret: str, payload: dict, extra_headers: dict | None = None) -> int:
        self.calls.append((url, secret, payload))
        self.headers.append(extra_headers)
        if self._raises is not None:
            raise self._raises
        return self._status


def _with_sender(monkeypatch, sender: _RecordingSender) -> None:
    monkeypatch.setattr(ArtifactsService, "_webhook_sender", staticmethod(lambda: sender))


def _one_webhook(events: list[str] | None = None) -> tuple[ArtifactsService, _FakeWebhooks, dict]:
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    row = svc.create_webhook(
        actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/hook", events=events or ["version"]
    )
    return svc, webhooks, row


def test_send_test_webhook_delivers_once_with_the_test_kind(monkeypatch):
    svc, _webhooks, row = _one_webhook()
    sender = _RecordingSender(status=204)
    _with_sender(monkeypatch, sender)

    result = svc.send_test_webhook(artifact_id="pub_1", webhook_id=row["id"])

    assert result["ok"] is True and result["status_code"] == 204 and result["error"] is None
    assert isinstance(result["duration_ms"], int) and result["duration_ms"] >= 0
    assert len(sender.calls) == 1
    url, secret, body = sender.calls[0]
    assert url == "https://example.com/hook"
    # Signed exactly like a real delivery: with the stored signing key.
    assert secret == _webhooks.rows[row["id"]]["signing_key"]
    assert body["event"] == "artifact.changed" and body["kinds"] == ["test"]
    assert body["artifact_id"] == "pub_1" and "event_id" in body


def test_send_test_webhook_reports_a_non_2xx_answer(monkeypatch):
    svc, _webhooks, row = _one_webhook()
    _with_sender(monkeypatch, _RecordingSender(status=500))

    result = svc.send_test_webhook(artifact_id="pub_1", webhook_id=row["id"])

    assert result["ok"] is False and result["status_code"] == 500
    assert "500" in result["error"]


def test_send_test_webhook_reports_a_refused_or_failed_send(monkeypatch):
    svc, _webhooks, row = _one_webhook()

    _with_sender(monkeypatch, _RecordingSender(raises=ValueError("resolves to a private address")))
    refused = svc.send_test_webhook(artifact_id="pub_1", webhook_id=row["id"])
    assert refused["ok"] is False and refused["status_code"] is None
    assert "refused" in refused["error"]

    _with_sender(monkeypatch, _RecordingSender(raises=TimeoutError("timed out")))
    failed = svc.send_test_webhook(artifact_id="pub_1", webhook_id=row["id"])
    assert failed["ok"] is False and failed["status_code"] is None and "timed out" in failed["error"]


def test_send_test_webhook_never_moves_the_failure_counter(monkeypatch):
    """A test ping is the owner checking a receiver — it must not count
    toward the auto-disable threshold real deliveries use."""
    svc, webhooks, row = _one_webhook()
    _with_sender(monkeypatch, _RecordingSender(status=500))

    svc.send_test_webhook(artifact_id="pub_1", webhook_id=row["id"])

    assert webhooks.rows[row["id"]]["failures"] == 0
    assert webhooks.rows[row["id"]]["active"] is True


def test_send_test_webhook_is_scoped_to_its_artifact(monkeypatch):
    svc, _webhooks, row = _one_webhook()
    sender = _RecordingSender()
    _with_sender(monkeypatch, sender)

    with pytest.raises(NotFound):
        svc.send_test_webhook(artifact_id="pub_1", webhook_id="awh_missing")
    with pytest.raises(NotFound):
        svc.send_test_webhook(artifact_id="other", webhook_id=row["id"])
    assert sender.calls == []


def test_post_signed_once_is_the_hardened_transport(monkeypatch):
    """The sender the service uses validates + pins the address and posts
    through the same transport as every real delivery."""
    from app.chat import webhook_delivery

    seen: dict = {}

    def _validate(url: str) -> str:
        seen["validated"] = url
        return "203.0.113.7"

    def _post(url: str, secret: str, pinned_ip: str, payload: dict, extra_headers=None) -> int:
        seen["post"] = (url, secret, pinned_ip, payload)
        return 202

    monkeypatch.setattr(webhook_delivery, "validate_and_resolve", _validate)
    monkeypatch.setattr(webhook_delivery, "_post_status_to_pinned_ip", _post)

    status = webhook_delivery.post_signed_once("https://example.com/hook", "k", {"a": 1})

    assert status == 202
    assert seen["validated"] == "https://example.com/hook"
    assert seen["post"] == ("https://example.com/hook", "k", "203.0.113.7", {"a": 1})


_SYNTHETIC = "Bearer synthetic-test-credential-4722"


@pytest.mark.parametrize(
    "name",
    ["Authorization", "authorization", "AUTHORIZATION", "X-Api-Key", "x-custom-1"],
)
def test_auth_header_accepts_authorization_and_x_names(name):
    from src.artifacts.auth_header import check_header

    assert check_header(name, _SYNTHETIC) == (name, _SYNTHETIC)


@pytest.mark.parametrize(
    "name",
    [
        "X-Agnes-Signature",
        "x-AGNES-anything",
        "X-Forwarded-For",
        "x-real-ip",
        "X-Original-URL",
        "x-rewrite-url",
        "Proxy-Authorization",
        "Host",
        "Content-Length",
        "Content-Type",
        "Cookie",
        "Transfer-Encoding",
        "Connection",
        "Accept",
        "X-Bad Name",
        "X-Bad\r\nInjected",
        "X-",
        "x-" + "a" * 70,
        "Authorizationé",
        "",
    ],
)
def test_auth_header_refuses_reserved_and_malformed_names(name):
    from src.artifacts.auth_header import InvalidAuthHeader, check_header

    with pytest.raises(InvalidAuthHeader) as exc:
        check_header(name, _SYNTHETIC)
    assert exc.value.status == 422 and exc.value.code == "invalid_auth_header"
    assert _SYNTHETIC not in str(exc.value.as_dict()) and (not name or name not in exc.value.as_dict()["message"])


@pytest.mark.parametrize(
    "value",
    ["", " ", "  lead", "trail  ", "a\r\nb", "a\nb", "a\x00b", "café", "x" * 4097, "\tx"],
)
def test_auth_header_refuses_malformed_values_without_echoing_them(value):
    from src.artifacts.auth_header import InvalidAuthHeader, check_header

    with pytest.raises(InvalidAuthHeader) as exc:
        check_header("Authorization", value)
    body = str(exc.value.as_dict())
    assert value.strip() == "" or value not in body


def test_auth_header_value_may_carry_interior_spaces_up_to_the_bound():
    from src.artifacts.auth_header import check_header

    assert check_header("X-Token", "a b  c")[1] == "a b  c"
    assert len(check_header("X-Token", "x" * 4096)[1]) == 4096


def test_auth_header_envelope_binds_the_row_and_the_destination(monkeypatch):
    from cryptography.fernet import Fernet

    from src.artifacts import auth_header

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    sealed = auth_header.seal(
        "artifact_webhook",
        row_id="awh_1",
        owner_id="art_1",
        url="https://example.com/h",
        name="Authorization",
        value=_SYNTHETIC,
    )
    row = {
        "id": "awh_1",
        "artifact_id": "art_1",
        "url": "https://example.com/h",
        "auth_header_name": "authorization",
        "auth_header_value_enc": sealed,
    }
    assert auth_header.headers_for_send("artifact_webhook", row) == {"authorization": _SYNTHETIC}
    for change in (
        {"id": "awh_2"},
        {"artifact_id": "art_2"},
        {"url": "https://example.com/other"},
        {"auth_header_name": "x-other"},
    ):
        with pytest.raises(auth_header.AuthHeaderUnreadable):
            auth_header.headers_for_send("artifact_webhook", {**row, **change})
    with pytest.raises(auth_header.AuthHeaderUnreadable):
        auth_header.headers_for_send("artifact_watch_channel", {**row, "user_id": "art_1"})
    assert (
        auth_header.headers_for_send("artifact_webhook", {"auth_header_name": None, "auth_header_value_enc": None})
        is None
    )


def test_auth_header_seal_needs_a_configured_vault_key(monkeypatch):
    from src.artifacts import auth_header
    from src.artifacts.errors import ArtifactError

    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    with pytest.raises(ArtifactError) as exc:
        auth_header.seal(
            "artifact_webhook",
            row_id="awh_1",
            owner_id="a",
            url="https://e.com",
            name="Authorization",
            value=_SYNTHETIC,
        )
    assert (exc.value.status, exc.value.code) == (409, "vault_key_not_configured")
    monkeypatch.setenv("AGNES_VAULT_KEY", "not-a-fernet-key")
    with pytest.raises(ArtifactError) as exc:
        auth_header.seal(
            "artifact_webhook",
            row_id="awh_1",
            owner_id="a",
            url="https://e.com",
            name="Authorization",
            value=_SYNTHETIC,
        )
    assert (exc.value.status, exc.value.code) == (409, "vault_key_invalid")


@pytest.fixture
def vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


def _webhook_with_header(vault_key):
    webhooks = _FakeWebhooks()
    svc = _service(_pub(), webhooks=webhooks)
    created = svc.create_webhook(
        actor={"id": "u1"},
        artifact_id="pub_1",
        url="https://example.com/hook",
        events=["version"],
        auth_header={"name": "Authorization", "value": _SYNTHETIC},
    )
    return svc, webhooks, created


def test_a_webhook_with_an_auth_header_reports_the_name_and_never_the_value(vault_key):
    svc, webhooks, created = _webhook_with_header(vault_key)

    assert created["auth_header_name"] == "Authorization" and created["auth_header_set"] is True
    shown = [created, *svc.list_webhooks("pub_1")]
    for row in shown:
        assert "auth_header_value_enc" not in row and _SYNTHETIC not in str(row)
    stored = webhooks.rows[created["id"]]["auth_header_value_enc"]
    assert isinstance(stored, bytes) and _SYNTHETIC.encode() not in stored
    from src.artifacts.service import public_webhook

    assert public_webhook(public_webhook(webhooks.rows[created["id"]]))["auth_header_set"] is True
    plain = svc.create_webhook(actor={"id": "u1"}, artifact_id="pub_1", url="https://example.com/other")
    assert plain["auth_header_name"] is None and plain["auth_header_set"] is False


def test_a_webhook_auth_header_needs_the_vault_key_and_a_valid_header(monkeypatch):
    from src.artifacts.errors import ArtifactError

    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    svc = _service(_pub())
    with pytest.raises(ArtifactError) as exc:
        svc.create_webhook(
            actor={"id": "u1"},
            artifact_id="pub_1",
            url="https://example.com/hook",
            auth_header={"name": "Authorization", "value": _SYNTHETIC},
        )
    assert (exc.value.status, exc.value.code) == (409, "vault_key_not_configured")
    with pytest.raises(ArtifactError) as exc:
        svc.create_webhook(
            actor={"id": "u1"},
            artifact_id="pub_1",
            url="https://example.com/hook",
            auth_header={"name": "X-Agnes-Signature", "value": _SYNTHETIC},
        )
    assert (exc.value.status, exc.value.code) == (422, "invalid_auth_header")
    assert svc.list_webhooks("pub_1") == []


def test_send_test_webhook_carries_the_header_and_never_leaks_it(monkeypatch, vault_key):
    svc, _webhooks, created = _webhook_with_header(vault_key)
    sender = _RecordingSender(raises=RuntimeError(f"upstream said {_SYNTHETIC}"))
    _with_sender(monkeypatch, sender)

    result = svc.send_test_webhook(artifact_id="pub_1", webhook_id=created["id"])

    assert sender.headers == [{"Authorization": _SYNTHETIC}]
    assert result["ok"] is False and _SYNTHETIC not in str(result)

    ok_sender = _RecordingSender()
    _with_sender(monkeypatch, ok_sender)
    assert svc.send_test_webhook(artifact_id="pub_1", webhook_id=created["id"])["ok"] is True
    assert ok_sender.headers == [{"Authorization": _SYNTHETIC}]


def test_send_test_webhook_does_not_send_when_the_header_cannot_be_opened(monkeypatch, vault_key):
    svc, webhooks, created = _webhook_with_header(vault_key)
    webhooks.rows[created["id"]]["url"] = "https://example.com/moved"
    sender = _RecordingSender()
    _with_sender(monkeypatch, sender)

    result = svc.send_test_webhook(artifact_id="pub_1", webhook_id=created["id"])

    assert sender.calls == [] and result["ok"] is False and "decrypted" in result["error"]


def test_send_test_url_sends_the_header_without_storing_anything(monkeypatch):
    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    svc = _service(_pub())
    sender = _RecordingSender()
    _with_sender(monkeypatch, sender)
    svc.repo.engine = _FakeEngine()
    svc.repo.bump_counter = lambda conn, *args: 1

    result = svc.send_test_url(
        actor={"id": "u1"},
        artifact_id="pub_1",
        url="https://example.com/hook",
        auth_header={"name": "X-Api-Key", "value": _SYNTHETIC},
    )

    assert result["ok"] is True and sender.headers == [{"X-Api-Key": _SYNTHETIC}]


class _FakeEngine:
    def begin(self):
        import contextlib

        return contextlib.nullcontext(object())


class _WorkerRepo:
    def __init__(self, row: dict) -> None:
        self.row = row
        self.failures = 0
        self.successes = 0

    def get(self, webhook_id: str) -> dict | None:
        return dict(self.row)

    def record_success(self, webhook_id: str) -> None:
        self.successes += 1

    def record_failure(self, webhook_id: str) -> int:
        self.failures += 1
        return self.failures

    def disable(self, webhook_id: str) -> None:
        pass


def _worker(monkeypatch, row: dict):
    posts: list[tuple] = []
    repo = _WorkerRepo(row)
    monkeypatch.setattr("src.repositories.artifact_webhooks_repo", lambda: repo)
    monkeypatch.setattr("app.chat.webhook_delivery.validate_and_resolve", lambda url: "203.0.113.7")
    monkeypatch.setattr(
        "app.chat.webhook_delivery._post_to_pinned_ip",
        lambda url, key, ip, body, extra_headers=None: posts.append((body, extra_headers)) or True,
    )
    return repo, posts


def test_the_delivery_worker_sends_the_header_and_refuses_to_send_without_it(monkeypatch, vault_key, caplog):
    from app.worker.kinds import _run_artifact_webhook_deliver

    _svc, webhooks, created = _webhook_with_header(vault_key)
    row = {**webhooks.rows[created["id"]], "active": True}
    repo, posts = _worker(monkeypatch, row)

    _run_artifact_webhook_deliver({"webhook_id": created["id"], "body": {"kinds": ["version"]}})
    assert posts == [({"kinds": ["version"]}, {"Authorization": _SYNTHETIC})] and repo.successes == 1

    posts.clear()
    repo.row["auth_header_name"] = "x-other"
    with pytest.raises(RuntimeError) as exc:
        _run_artifact_webhook_deliver({"webhook_id": created["id"], "body": {"kinds": ["version"]}})
    assert posts == [] and repo.failures == 1
    assert _SYNTHETIC not in str(exc.value) and _SYNTHETIC not in caplog.text


def test_a_url_refusal_carries_no_detail_when_an_auth_header_is_set():
    from src.artifacts.auth_header import describe_send_error

    exc = ValueError("webhook host 'synthetic-test-credential-4722.example' resolves to a forbidden address")

    assert describe_send_error(exc, refused="webhook url refused", secrets=("Bearer synthetic-test-credential-4722",)) == (
        "webhook url refused"
    )
    assert describe_send_error(exc, refused="webhook url refused").startswith("webhook url refused: webhook host")
