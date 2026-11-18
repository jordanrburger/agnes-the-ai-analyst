from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.pg


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_client(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    return build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)


def _seed(prompt_version=None, thread_id="c1", subject="definition of bench"):
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    memory_signals_repo().replace_for_conversation(
        source="chat",
        thread_id=thread_id,
        conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
        prompt_version=SIGNALS_PROMPT_VERSION if prompt_version is None else prompt_version,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": "u1",
                "signal_kind": "user_taught",
                "subject": subject,
                "statement": "Bench means the is_bench flag.",
                "evidence_quote": "bench is the is_bench flag",
                "evidence_turn_ids": [2],
                "audience_hint": "org-wide",
                "entities": ["is_bench"],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )


def test_an_admin_lists_signals_with_counts(tmp_path, monkeypatch, pg_engine):
    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    _seed()
    resp = client.get("/api/memory/signals", headers=_auth(token))
    assert resp.status_code == 200
    body = resp.json()
    assert body["counts"] == {"user_taught": 1}
    assert body["signals"][0]["subject"] == "definition of bench"
    assert body["signals"][0]["evidence_turn_ids"] == [2]


def test_a_capture_made_in_chat_is_listed_with_its_origin(tmp_path, monkeypatch, pg_engine):
    from src.repositories import memory_signals_repo

    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    _seed()
    memory_signals_repo().record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id="c2",
        user_id="u2",
        subject="fiscal year",
        statement="Our fiscal year starts in July.",
        pii_findings=[],
        confirmed_by_user=True,
        capture_id="cap-1",
    )
    body = client.get("/api/memory/signals", headers=_auth(token)).json()
    by_subject = {s["subject"]: s for s in body["signals"]}
    assert set(by_subject) == {"definition of bench", "fiscal year"}
    capture = by_subject["fiscal year"]
    assert capture["origin"] == "explicit_capture"
    assert capture["confirmed_by_user"] is True
    assert capture["consumed_by_proposal_id"] is None
    assert by_subject["definition of bench"]["origin"] == "session_analysis"
    assert body["counts"] == {"user_taught": 2}


def test_signals_from_an_older_prompt_version_are_not_listed(tmp_path, monkeypatch, pg_engine):
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    _seed(prompt_version=SIGNALS_PROMPT_VERSION - 1, thread_id="old", subject="from the old prompt")
    _seed()
    body = client.get("/api/memory/signals", headers=_auth(token)).json()
    assert [s["subject"] for s in body["signals"]] == ["definition of bench"]
    assert body["counts"] == {"user_taught": 1}


def test_an_empty_store_lists_nothing(tmp_path, monkeypatch, pg_engine):
    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    resp = client.get("/api/memory/signals", headers=_auth(token))
    assert resp.status_code == 200
    assert resp.json() == {"signals": [], "counts": {}}


def test_an_unknown_kind_is_rejected(tmp_path, monkeypatch, pg_engine):
    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    resp = client.get("/api/memory/signals", params={"kind": "gossip"}, headers=_auth(token))
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "unknown_signal_kind"


def test_a_non_admin_is_refused(tmp_path, monkeypatch, pg_engine):
    from app.auth.jwt import create_access_token

    client, _admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    analyst_token = create_access_token("analyst1", "analyst@test.com")
    assert client.get("/api/memory/signals", headers=_auth(analyst_token)).status_code == 403


def test_signals_of_an_unscored_or_restricted_analyst_session_are_not_listed_while_scoring_is_on(
    tmp_path, monkeypatch, pg_engine
):
    from datetime import UTC, datetime

    from src.repositories import memory_signals_repo, session_classification_repo, session_taxonomy_pg
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    for thread in ("clean", "secret", "unscored"):
        memory_signals_repo().replace_for_conversation(
            source="analyst",
            thread_id=thread,
            conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
            prompt_version=SIGNALS_PROMPT_VERSION,
            rows=[
                {
                    "signal_ordinal": 0,
                    "user_id": "u1",
                    "signal_kind": "user_taught",
                    "subject": thread,
                    "statement": "A fact.",
                    "evidence_quote": "a fact",
                    "evidence_turn_ids": [1],
                    "audience_hint": "org-wide",
                    "entities": [],
                    "pii_findings": [],
                    "model": "m",
                }
            ],
        )
    for thread, decision in (("clean", "normal"), ("secret", "restrict")):
        session_classification_repo().save_rating(
            "analyst",
            thread,
            user_id="u1",
            provider="p",
            status="ok",
            error=None,
            categories={},
            extras={},
            versions={},
            checked=[],
            checked_chars=0,
            decision=decision,
            last_event_at=None,
            chunks=[],
            content_seen_at=datetime(2026, 10, 1, tzinfo=UTC),
        )
    monkeypatch.setattr(session_taxonomy_pg, "_sensitivity_gate_active", lambda: True)
    body = client.get("/api/memory/signals", headers=_auth(token)).json()
    assert [s["subject"] for s in body["signals"]] == ["clean"]
    assert body["counts"] == {"user_taught": 1}
