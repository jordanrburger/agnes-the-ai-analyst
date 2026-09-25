"""Session search over the analysis pipeline's own text — stage 3 of #2649.

`task_label` and `task_summary` are the facet extractor's PII-free one-line
description of a conversation. They are already stored, so matching them
costs no file IO — and they answer the common case ("the session about the
revenue reconciliation") even for transcripts the scan's read budget never
reached. `session_facets` is Postgres-only under the A3 ratchet, which is
why this lives here; the rest of the search works on either backend.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_session(session_file: str, session_id: str, *, username: str = "alice@example.com") -> None:
    from src.repositories import usage_repo

    now = datetime.now(UTC)
    usage_repo().upsert_summary(
        {
            "session_file": session_file,
            "session_id": session_id,
            "username": username,
            "started_at": now - timedelta(minutes=5),
            "ended_at": now,
            "uploaded_at": now,
            "primary_model": "claude-sonnet-4-6",
            "input_tokens": 10,
        },
        processor_version=2,
    )


def _seed_facet(thread_id: str, *, label: str, summary: str) -> None:
    from src.repositories import session_facets_repo

    now = datetime.now(UTC)
    session_facets_repo().upsert(
        {
            "source": "analyst",
            "thread_id": thread_id,
            "conversation_start": now - timedelta(minutes=10),
            "conversation_end": now,
            "extracted_at": now,
            "model": "claude-haiku-4-5",
            "prompt_version": 1,
            "task_succeeded": True,
            "task_category": "analysis",
            "task_label": label,
            "task_summary": summary,
        }
    )


def _search(client, token, q: str, **params) -> dict:
    resp = client.get(
        "/api/admin/sessions/search",
        headers=_h(token),
        params={"q": q, "since_minutes": 1440, **params},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestTheAnalysisSummaryIsSearchable:
    def test_a_word_from_the_stored_summary_finds_the_session(self, seeded_app_both, tmp_path, monkeypatch):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "sessions"))
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d/s1.jsonl", "s1")
        _seed_facet("s1", label="Warehouse reconciliation", summary="Compared ledger totals to the warehouse")

        d = _search(c, token, "ledger")
        assert [r["session_file"] for r in d["rows"]] == ["d/s1.jsonl"]
        row = d["rows"][0]
        assert row["match"] == "summary"
        assert "ledger" in row["snippet"]

    def test_the_label_matches_too(self, seeded_app_both, tmp_path, monkeypatch):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "sessions"))
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d/s2.jsonl", "s2")
        _seed_facet("s2", label="Warehouse reconciliation", summary="Nothing relevant here")

        assert _search(c, token, "reconciliation")["rows"][0]["match"] == "summary"

    def test_a_summary_match_needs_no_transcript_on_disk(self, seeded_app_both, tmp_path, monkeypatch):
        """This is the point of matching the stored text: it answers for
        sessions whose files the read budget would never have reached."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "nothing-here"))
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d/s3.jsonl", "s3")
        _seed_facet("s3", label="x", summary="Traced a duplicate invoice")

        d = _search(c, token, "invoice")
        assert [r["session_file"] for r in d["rows"]] == ["d/s3.jsonl"]
        assert d["search"]["scanned"] == 0
        assert d["search"]["unreadable"] == 0

    def test_the_transcript_still_wins_when_the_summary_is_silent(self, seeded_app_both, tmp_path, monkeypatch):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        root = tmp_path / "sessions"
        monkeypatch.setenv("SESSION_DATA_DIR", str(root))
        (root / "d").mkdir(parents=True)
        (root / "d" / "s4.jsonl").write_text(
            json.dumps({"type": "user", "message": {"role": "user", "content": "the pipeline stalled overnight"}}) + "\n"
        )
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d/s4.jsonl", "s4")
        _seed_facet("s4", label="x", summary="unrelated")

        row = _search(c, token, "stalled")["rows"][0]
        assert row["match"] == "transcript"
        assert "stalled" in row["snippet"]


class TestTheVerdictFilterStillGatesTheSearch:
    def test_an_outcome_filter_refuses_cleanly_without_postgres(self, seeded_app_both):
        """Same typed refusal as the listing: a filter the backend cannot
        serve is a 501, never an unfiltered answer dressed as a filtered one."""
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("the refusal only exists on the frozen DuckDB backend")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = c.get(
            "/api/admin/sessions/search",
            headers=_h(token),
            params={"q": "anything", "since_minutes": 1440, "outcome": "failed"},
        )
        assert resp.status_code == 501
        assert resp.json()["error"] == "requires_postgres_backend"
