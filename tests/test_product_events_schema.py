from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import pytest

from app.auth.session_principal import PRINCIPAL_TYPES, MonitoringPrincipal
from src.product_events import emit, sink
from src.product_events.emit import event_id_for, person_id_for, record, resolve_actor
from src.product_events.schema import normalise_client, normalise_client_version

ANA = {"id": "u-123", "email": "ana@example.com", "kind": "human", "active": True}


class _FakeRepo:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def append(self, row, *, conn=None, upsert=False):
        self.rows.append(row)
        return row["event_id"]


@pytest.fixture
def fake_repo(monkeypatch):
    repo = _FakeRepo()
    monkeypatch.setattr(emit, "_repo", lambda: repo)
    monkeypatch.setattr(emit, "enabled", lambda: True)
    monkeypatch.setattr(emit, "_user_by_email", lambda email: None)
    monkeypatch.setattr(emit, "_user_by_id", lambda user_id: ANA)
    monkeypatch.setattr(emit, "_agent_slug", lambda agent_id: "helper" if agent_id else None)
    return repo


def test_record_drops_unknown_attr_keys_and_email_values(fake_repo):
    record(
        "chat.answer_ended",
        actor="ana@example.com",
        object_id="c1",
        source_ref=("chat_turn", "t1"),
        attrs={"outcome": "completed", "evil": "x", "model": "a@b.com", "tokens_in": 5, "chars": "x" * 121},
    )
    (row,) = fake_repo.rows
    assert row["attrs"] == {"outcome": "completed", "tokens_in": 5}
    assert row["person_id"] == hashlib.sha256(b"ana@example.com").hexdigest()[:16]
    assert row["email_domain"] == "example.com" and row["actor_kind"] == "person"
    assert "ana" not in json.dumps(row, default=str)


def test_record_is_noop_without_postgres(fake_repo, monkeypatch):
    monkeypatch.setattr(emit, "enabled", lambda: False)
    assert record("product.test", source_ref=("product_test", "x")) is None
    assert fake_repo.rows == []


def test_wire_rows_without_person(fake_repo):
    record("chat.answer_ended", actor="ana@example.com", source_ref=("chat_turn", "t1"), attrs={"outcome": "completed"})
    record("user.created", actor=ANA, object_id="u-123", source_ref=("user", "u-123"), attrs={"source": "admin"})
    record("tool.called", actor="ana@example.com", source_ref=("tool_call", "c1"), attrs={"driven_by": "agent"})
    rows = [
        {**row, "recorded_at": datetime(2026, 10, 18, tzinfo=UTC), "sent_at": None, "attempts": 0}
        for row in fake_repo.rows
    ]
    chat, user, driven = rows
    assert user["object_id"] == person_id_for("ana@example.com")
    assert driven["attrs"] == {"driven_by": "agent"}

    wire = sink.wire_row(chat, include_person=False)
    assert wire["person_id"] is None and wire["email_domain"] is None
    assert "sent_at" not in wire and wire["schema_version"] == 1
    assert sink.wire_row(chat, include_person=True)["person_id"] == person_id_for("ana@example.com")

    assert sink.wire_row(user, include_person=False)["object_id"] is None
    assert sink.wire_row(user, include_person=True)["object_id"] == person_id_for("ana@example.com")

    stripped = sink.wire_row(driven, include_person=False)
    assert stripped["attrs"] == {"driven_by": None}
    assert driven["attrs"] == {"driven_by": "agent"}
    assert sink.wire_row(driven, include_person=True)["attrs"] == {"driven_by": "agent"}


def test_event_id_is_deterministic():
    a = event_id_for("inst", ("chat_turn", "t1"), "chat.answer_ended")
    assert a == event_id_for("inst", ("chat_turn", "t1"), "chat.answer_ended") and len(a) == 32
    assert a != event_id_for("inst", ("chat_turn", "t1"), "chat.message_sent")


def test_system_accounts_never_act_and_user_events_carry_no_raw_user_id(fake_repo, monkeypatch):
    monkeypatch.setattr(emit, "_user_by_email", lambda email: {"id": "sys", "email": email, "kind": "system"})
    record("chat.answer_ended", actor="drafter@system.local", source_ref=("chat_turn", "t1"))
    monkeypatch.setattr(
        emit,
        "_user_by_email",
        lambda email: {"id": "imported-ab12", "email": email, "kind": "human", "active": False},
    )
    record("chat.answer_ended", actor="gone@example.com", source_ref=("chat_turn", "t2"))
    for row in fake_repo.rows:
        assert (row["actor_kind"], row["person_id"], row["email_domain"]) == ("system", None, None)

    fake_repo.rows.clear()
    record("user.created", actor=ANA, object_id="u-123", source_ref=("user", "u-123"), attrs={"source": "admin"})
    (row,) = fake_repo.rows
    assert row["object_id"] == person_id_for("ana@example.com")
    assert "u-123" not in json.dumps(row, default=str)


def _placeholder(field: dataclasses.Field) -> Any:
    kind = str(field.type)
    wants_email = "email" in field.name
    if kind.startswith("list"):
        return ["ana@example.com" if wants_email else "u-123"]
    if kind.startswith("tuple"):
        return ("u-123",)
    if kind.startswith("dict"):
        return {}
    if kind in ("int", "bool"):
        return 1 if kind == "int" else False
    return "ana@example.com" if wants_email else "u-123"


def test_every_principal_type_resolves_to_an_agent_without_raising(fake_repo):
    for principal_type in PRINCIPAL_TYPES:
        required = {
            f.name: _placeholder(f)
            for f in dataclasses.fields(principal_type)
            if (f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING)
            or f.name in ("personal_user_id", "personal_email")
        }
        principal = principal_type(**required)
        resolved = resolve_actor(principal)
        assert resolved.actor_kind == "agent", principal_type.__name__
        assert resolved.person_id == person_id_for("ana@example.com"), principal_type.__name__
        if isinstance(principal, MonitoringPrincipal):
            shared = resolve_actor(dataclasses.replace(principal, personal_user_id=None, personal_email=None))
            assert shared.actor_kind == "agent" and shared.agent_slug == "helper"
            assert shared.person_id is None and shared.email_domain is None


def test_client_names_never_carry_an_email_and_versions_are_closed():
    assert normalise_client("ana@example.com") is None
    assert normalise_client("other:ana@example.com") is None
    assert normalise_client("x" * 200) == "other:" + "x" * 60
    assert normalise_client("Claude Code") == "claude_code"
    assert normalise_client(None, "claude-code/2.1.0 (cli)") == "claude_code"
    assert normalise_client(None, "python-httpx/0.27") is None
    assert normalise_client_version("2.1.0") == "2.1.0"
    assert normalise_client_version("2.1 (rc)") is None and normalise_client_version("1" * 33) is None
