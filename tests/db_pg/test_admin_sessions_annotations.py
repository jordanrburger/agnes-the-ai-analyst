"""Human annotations on a session — stage 4 of #2649.

Everything else the sessions browser shows was measured or inferred:
counters from the transcript, a verdict from the facet pipeline. This is the
only surface carrying a PERSON's reading of a session, and the properties
worth pinning are about honesty rather than storage:

- **A partial write is partial.** Rating a session must not silently drop
  the tags somebody else put there, and `null` (clear it) must not mean the
  same thing as absent (leave it alone).
- **Unreviewed is its own state.** "Nobody has looked" is neither reviewed
  nor needing review, and it is never folded into either.
- **The queue is fed by the extraction, not only by buttons.** A flagged
  conversation is waiting for a human whether or not anyone pressed
  anything; a human saying "reviewed" is what takes it out.
- **Fail clean, never 500.** `session_annotations` is Postgres-only (A3);
  the browser is not a PG-only feature, so on DuckDB the listing still
  answers 200 with the column declared unavailable, and only an explicit
  annotation filter or a write refuses — typed `501`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.models.session_annotations import MAX_TAG_LENGTH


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
            "started_at": now,
            "ended_at": now,
            "uploaded_at": now,
            "primary_model": "claude-sonnet-4-6",
            "input_tokens": 10,
        },
        processor_version=2,
    )


def _put(client, token, session_dir: str, name: str, **body):
    return client.put(
        f"/api/admin/sessions/{session_dir}/{name}/annotation",
        headers=_h(token),
        json=body,
    )


def _rows(client, token, **params) -> list[dict]:
    resp = client.get(
        "/api/admin/sessions/list", headers=_h(token), params={"since_minutes": 1440, **params}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["rows"]


class TestWritingAnAnnotation:
    def test_a_tag_and_a_note_ride_the_listing_row(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d1/s.jsonl", "s1")

        r = _put(c, token, "d1", "s.jsonl", tags=["Billing", "billing ", "escalation"], note="ask Dana")
        assert r.status_code == 200, r.text
        # Normalized on the way in: one `billing`, lowercased and trimmed.
        assert r.json()["tags"] == ["billing", "escalation"]

        row = next(x for x in _rows(c, token) if x["session_file"] == "d1/s.jsonl")
        assert row["annotation"]["tags"] == ["billing", "escalation"]
        assert row["annotation"]["note"] == "ask Dana"
        # The signature travels with it — an annotation nobody owns is a rumour.
        assert row["annotation"]["updated_by_email"]
        assert row["annotation"]["updated_at"]

    def test_a_later_write_leaves_untouched_fields_alone(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d2/s.jsonl", "s2")
        _put(c, token, "d2", "s.jsonl", tags=["billing"], note="keep me")

        body = _put(c, token, "d2", "s.jsonl", rating="bad").json()
        assert body["rating"] == "bad"
        assert body["tags"] == ["billing"], "rating a session must not drop somebody else's tags"
        assert body["note"] == "keep me"

    def test_null_clears_where_absent_leaves_alone(self, seeded_app_both):
        """Two different intentions that a single "empty" would conflate."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d3/s.jsonl", "s3")
        _put(c, token, "d3", "s.jsonl", note="temporary", rating="good")

        body = _put(c, token, "d3", "s.jsonl", note=None).json()
        assert body["note"] is None
        assert body["rating"] == "good"

    def test_an_empty_body_is_refused_rather_than_stamped(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d4/s.jsonl", "s4")
        assert _put(c, token, "d4", "s.jsonl").status_code == 422

    def test_the_vocabularies_are_closed(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d5/s.jsonl", "s5")
        assert _put(c, token, "d5", "s.jsonl", rating="excellent").status_code == 422
        assert _put(c, token, "d5", "s.jsonl", review_state="maybe").status_code == 422

    def test_a_path_segment_cannot_become_a_path(self, seeded_app_both):
        """The key is built from URL segments, so it is validated, not
        trusted — and nothing that fails the check reaches storage."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        from fastapi import HTTPException

        import app.api.admin_sessions as mod
        from src.repositories import session_annotations_repo

        for bad_dir, bad_file in (("..", "s.jsonl"), ("d", "../escape.jsonl"), ("d", "notes.txt")):
            with pytest.raises(HTTPException) as caught:
                mod._annotation_key(bad_dir, bad_file)
            assert caught.value.status_code == 400

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        r = c.put(
            "/api/admin/sessions/d6/..%2Fescape.jsonl/annotation",
            headers=_h(token),
            json={"rating": "good"},
        )
        assert r.status_code >= 400, r.text
        assert session_annotations_repo().get("d6/../escape.jsonl") is None

    def test_deleting_is_not_the_same_as_clearing(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("d7/s.jsonl", "s7")
        _put(c, token, "d7", "s.jsonl", review_state="reviewed")

        # 204, no body — the repo's DELETE rule (tests/test_api_design_rules.py).
        r = c.delete("/api/admin/sessions/d7/s.jsonl/annotation", headers=_h(token))
        assert r.status_code == 204 and not r.content
        row = next(x for x in _rows(c, token) if x["session_file"] == "d7/s.jsonl")
        assert row["annotation"] is None


class TestTheFiltersAndTheQueue:
    def test_the_tag_filter_matches_whole_tags(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("f1/a.jsonl", "f1a")
        _seed_session("f1/b.jsonl", "f1b")
        _put(c, token, "f1", "a.jsonl", tags=["billing"])
        _put(c, token, "f1", "b.jsonl", tags=["billing-escalation"])

        assert [r["session_file"] for r in _rows(c, token, tag="billing")] == ["f1/a.jsonl"]

    def test_unreviewed_is_its_own_state(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("f2/untouched.jsonl", "f2a")
        _seed_session("f2/tagged.jsonl", "f2b")
        _seed_session("f2/done.jsonl", "f2c")
        _put(c, token, "f2", "tagged.jsonl", tags=["noise"])
        _put(c, token, "f2", "done.jsonl", review_state="reviewed")

        unreviewed = {r["session_file"] for r in _rows(c, token, review="unreviewed")}
        assert unreviewed == {"f2/untouched.jsonl", "f2/tagged.jsonl"}
        assert {r["session_file"] for r in _rows(c, token, review="reviewed")} == {"f2/done.jsonl"}

    def test_the_queue_is_fed_by_the_extractions_own_flags(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        from src.repositories import session_facets_repo

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        now = datetime.now(UTC)
        _seed_session("f3/flagged.jsonl", "f3-flagged")
        _seed_session("f3/clean.jsonl", "f3-clean")
        for thread, confidence in (("f3-flagged", 0.2), ("f3-clean", 0.98)):
            session_facets_repo().upsert(
                {
                    "source": "analyst",
                    "thread_id": thread,
                    "conversation_start": now - timedelta(minutes=5),
                    "conversation_end": now,
                    "extracted_at": now,
                    "model": "claude-haiku-4-5",
                    "prompt_version": 1,
                    "task_succeeded": True,
                    "task_category": "analysis",
                    "task_label": "Something",
                    "task_summary": "Something happened",
                    "task_success_confidence": confidence,
                    "success_signal_source": "llm_verdict",
                }
            )

        queued = {r["session_file"] for r in _rows(c, token, review="needs_review")}
        assert queued == {"f3/flagged.jsonl"}, "a low-confidence verdict is waiting for a human"

        _put(c, token, "f3", "flagged.jsonl", review_state="reviewed")
        assert {r["session_file"] for r in _rows(c, token, review="needs_review")} == set()

    def test_the_kpis_honour_the_same_filter(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("f4/a.jsonl", "f4a")
        _seed_session("f4/b.jsonl", "f4b")
        _put(c, token, "f4", "a.jsonl", tags=["billing"])

        body = c.get(
            "/api/admin/sessions/kpis", headers=_h(token), params={"since_minutes": 1440, "tag": "billing"}
        ).json()
        assert body["sessions_total"] == 1

    def test_the_search_carries_the_annotation_too(self, seeded_app_both, tmp_path, monkeypatch):
        """A searched row renders with the same code as a listed one."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "sessions"))
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("f5/needle.jsonl", "f5-needle")
        _put(c, token, "f5", "needle.jsonl", tags=["billing"])

        body = c.get(
            "/api/admin/sessions/search", headers=_h(token), params={"q": "needle", "since_minutes": 1440}
        ).json()
        assert body["rows"][0]["annotation"]["tags"] == ["billing"]
        assert body["annotations"]["available"] is True


class TestItFailsCleanWithoutPostgres:
    def test_the_listing_still_answers_on_duckdb(self, seeded_app_both):
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("this is the DuckDB half of the contract")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        body = c.get(
            "/api/admin/sessions/list", headers=_h(token), params={"since_minutes": 1440}
        ).json()
        assert body["annotations"] == {"available": False, "reason": "requires_postgres"}

    def test_a_filter_refuses_with_the_typed_501(self, seeded_app_both):
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("this is the DuckDB half of the contract")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        r = c.get(
            "/api/admin/sessions/list", headers=_h(token), params={"since_minutes": 1440, "tag": "billing"}
        )
        assert r.status_code == 501
        assert r.json()["error"] == "requires_postgres_backend"

    def test_a_write_refuses_with_the_typed_501(self, seeded_app_both):
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("this is the DuckDB half of the contract")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        r = c.put("/api/admin/sessions/d/s.jsonl/annotation", headers=_h(token), json={"rating": "good"})
        assert r.status_code == 501
        assert r.json()["error"] == "requires_postgres_backend"


class TestAnEmailReachesTheSameSessionAsItsDirectory:
    """Review of #2688. The `{username}` segment is whatever the caller had
    — the page sends the on-disk directory, an operator copying out of
    `agnes admin sessions list` sends the display e-mail — but the listing
    is keyed on the directory. Concatenating the segment verbatim filed an
    e-mail-keyed annotation that could never join to a row: stored,
    acknowledged, and invisible forever."""

    def test_annotating_by_email_lands_on_the_listing_row(self, seeded_app_both, tmp_path, monkeypatch):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        root = tmp_path / "sessions"
        (root / "alice").mkdir(parents=True)
        (root / "alice" / "s.jsonl").write_text("{}\n")
        monkeypatch.setenv("SESSION_DATA_DIR", str(root))

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("alice/s.jsonl", "email-one", username="alice@example.com")

        r = _put(c, token, "alice@example.com", "s.jsonl", tags=["billing"])
        assert r.status_code == 200, r.text
        assert r.json()["session_file"] == "alice/s.jsonl"

        row = next(x for x in _rows(c, token) if x["session_file"] == "alice/s.jsonl")
        assert row["annotation"]["tags"] == ["billing"]

    def test_the_second_spelling_updates_the_first_row(self, seeded_app_both, tmp_path, monkeypatch):
        """Otherwise one session collects two annotations and the page shows
        whichever the join happens to find."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        root = tmp_path / "sessions"
        (root / "bob").mkdir(parents=True)
        (root / "bob" / "t.jsonl").write_text("{}\n")
        monkeypatch.setenv("SESSION_DATA_DIR", str(root))

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("bob/t.jsonl", "email-two", username="bob@example.com")

        _put(c, token, "bob", "t.jsonl", tags=["first"])
        second = _put(c, token, "bob@example.com", "t.jsonl", rating="bad").json()
        assert second["session_file"] == "bob/t.jsonl"
        assert second["tags"] == ["first"], "the e-mail spelling must find the row the directory made"

    def test_a_session_whose_file_is_gone_can_still_be_annotated(self, seeded_app_both, tmp_path, monkeypatch):
        """The fallback is the segment as typed: losing a reviewer's note to
        a retention prune would be worse than an orphan."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "empty"))
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        r = _put(c, token, "vanished", "gone.jsonl", note="kept anyway")
        assert r.status_code == 200
        assert r.json()["session_file"] == "vanished/gone.jsonl"


class TestTagInputIsEitherHonouredOrRefused:
    """Review of #2688. Trimming, lowercasing and de-duplicating are
    lossless — the caller meant the same tag either way. Dropping a
    non-string, truncating an over-long tag or discarding the thirteenth is
    not, and a 200 carrying a tag set nobody asked for is how a client ends
    up believing in a tag that was never stored."""

    def test_an_over_long_tag_is_refused_not_truncated(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("t1/s.jsonl", "t1")
        assert _put(c, token, "t1", "s.jsonl", tags=["x" * 100]).status_code == 422

    def test_too_many_tags_are_refused_not_dropped(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("t2/s.jsonl", "t2")
        assert _put(c, token, "t2", "s.jsonl", tags=[f"t{i}" for i in range(20)]).status_code == 422

    def test_a_non_string_tag_is_refused_not_skipped(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("t3/s.jsonl", "t3")
        assert _put(c, token, "t3", "s.jsonl", tags=["ok", 7]).status_code == 422

    def test_lossless_normalization_still_happens_quietly(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("t4/s.jsonl", "t4")
        body = _put(c, token, "t4", "s.jsonl", tags=["  Billing ", "BILLING", "escalation"]).json()
        assert body["tags"] == ["billing", "escalation"]


class TestTheTagFilterFindsWhatTheWriteStored:
    def test_a_mixed_case_filter_matches_the_normalized_tag(self, seeded_app_both):
        """`--tag Billing` matched nothing: tags are stored lowercased and
        the filter is exact."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("t5/s.jsonl", "t5")
        _put(c, token, "t5", "s.jsonl", tags=["billing"])

        assert [r["session_file"] for r in _rows(c, token, tag="Billing")] == ["t5/s.jsonl"]
        assert [r["session_file"] for r in _rows(c, token, tag=" billing ")] == ["t5/s.jsonl"]


class TestTwoReviewersEditingAtOnce:
    """Review of #2688. Partial writes keep two reviewers editing DIFFERENT
    fields out of each other's way; the same field twice is what needs an
    answer, because "your note is gone, check the audit log" is a poor one
    for the single surface on this page whose content IS somebody's
    considered opinion.

    Opt-in: a caller that read the row first may say which version it
    edited. One that did not — a one-shot `agnes admin sessions annotate` —
    sends nothing and keeps last-write-wins, deliberately."""

    def test_a_write_onto_a_newer_version_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("cc/one.jsonl", "cc-one")

        opened = _put(c, token, "cc", "one.jsonl", note="first reviewer").json()
        _put(c, token, "cc", "one.jsonl", note="second reviewer")  # somebody else, meanwhile

        late = c.put(
            "/api/admin/sessions/cc/one.jsonl/annotation",
            headers=_h(token),
            json={"note": "stale edit", "expected_updated_at": opened["updated_at"]},
        )
        assert late.status_code == 409, late.text
        detail = late.json()["detail"]
        assert detail["error"] == "annotation_changed"
        # The conflict carries what IS stored, so the editor can show it.
        assert detail["current"]["note"] == "second reviewer"

        # And nothing was written.
        row = next(x for x in _rows(c, token) if x["session_file"] == "cc/one.jsonl")
        assert row["annotation"]["note"] == "second reviewer"

    def test_the_matching_version_goes_through(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("cc/two.jsonl", "cc-two")
        first = _put(c, token, "cc", "two.jsonl", note="mine").json()

        second = c.put(
            "/api/admin/sessions/cc/two.jsonl/annotation",
            headers=_h(token),
            json={"rating": "good", "expected_updated_at": first["updated_at"]},
        )
        assert second.status_code == 200, second.text
        assert second.json()["note"] == "mine"

    def test_expecting_a_row_that_was_deleted_is_also_a_conflict(self, seeded_app_both):
        """Deleted while the dialog was open is as much a surprise as
        changed, and answering 200 would resurrect a row somebody removed
        on purpose."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("cc/three.jsonl", "cc-three")
        opened = _put(c, token, "cc", "three.jsonl", note="doomed").json()
        c.delete("/api/admin/sessions/cc/three.jsonl/annotation", headers=_h(token))

        late = c.put(
            "/api/admin/sessions/cc/three.jsonl/annotation",
            headers=_h(token),
            json={"note": "after the delete", "expected_updated_at": opened["updated_at"]},
        )
        assert late.status_code == 409
        assert late.json()["detail"]["current"] is None

    def test_a_caller_that_asserts_nothing_still_writes(self, seeded_app_both):
        """The CLI's one-shot write is a deliberate act, not a stale form."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("cc/four.jsonl", "cc-four")
        _put(c, token, "cc", "four.jsonl", note="whatever was there")
        assert _put(c, token, "cc", "four.jsonl", note="overwritten on purpose").status_code == 200

    def test_the_first_write_races_too(self, seeded_app_both):
        """Most sessions have NO annotation, so two reviewers opening one
        both have no version to assert — without a way to say "expect
        nothing", the commonest case is the one that races unchecked."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("cc/five.jsonl", "cc-five")

        # Two reviewers open it while it is empty; one of them saves first.
        _put(c, token, "cc", "five.jsonl", note="got here first")

        late = c.put(
            "/api/admin/sessions/cc/five.jsonl/annotation",
            headers=_h(token),
            json={"note": "opened when it was empty", "expect_absent": True},
        )
        assert late.status_code == 409, late.text
        assert late.json()["detail"]["current"]["note"] == "got here first"

    def test_expecting_nothing_on_an_empty_session_writes(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("cc/six.jsonl", "cc-six")
        r = c.put(
            "/api/admin/sessions/cc/six.jsonl/annotation",
            headers=_h(token),
            json={"note": "nobody was here", "expect_absent": True},
        )
        assert r.status_code == 200, r.text


class TestRemovingAnAnnotationTakesTheSameContract:
    """Review of #2688: the save asserted its version, the delete did not,
    so a stale dialog could still remove somebody else's newer work."""

    def test_deleting_a_version_that_moved_on_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("dd/one.jsonl", "dd-one")
        opened = _put(c, token, "dd", "one.jsonl", note="mine").json()
        _put(c, token, "dd", "one.jsonl", note="theirs, written after")

        late = c.delete(
            "/api/admin/sessions/dd/one.jsonl/annotation",
            headers=_h(token),
            params={"expected_updated_at": opened["updated_at"]},
        )
        assert late.status_code == 409, late.text
        assert late.json()["detail"]["current"]["note"] == "theirs, written after"
        # Still there.
        row = next(x for x in _rows(c, token) if x["session_file"] == "dd/one.jsonl")
        assert row["annotation"]["note"] == "theirs, written after"

    def test_deleting_the_version_in_hand_goes_through(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("dd/two.jsonl", "dd-two")
        saved = _put(c, token, "dd", "two.jsonl", note="mine").json()
        r = c.delete(
            "/api/admin/sessions/dd/two.jsonl/annotation",
            headers=_h(token),
            params={"expected_updated_at": saved["updated_at"]},
        )
        assert r.status_code == 204, r.text

    def test_asserting_nothing_still_deletes(self, seeded_app_both):
        """`agnes admin sessions annotate --remove` is a deliberate act."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("dd/three.jsonl", "dd-three")
        _put(c, token, "dd", "three.jsonl", note="whatever")
        assert c.delete("/api/admin/sessions/dd/three.jsonl/annotation", headers=_h(token)).status_code == 204


class TestAnUnreadableTagVocabularyIsDeclared:
    """Review of #2688: a failed `known_tags` read served `tags: []`, which
    reads as "nobody has tagged anything" — an invitation to tag something,
    where the truth is that the filter beside it cannot be trusted."""

    def test_a_healthy_read_says_so(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        body = c.get("/api/admin/sessions/facets", headers=_h(token), params={"since_minutes": 1440}).json()
        assert body["tags_read_failed"] is False

    def test_a_failed_read_is_flagged_not_served_as_empty(self, seeded_app_both, monkeypatch):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        import app.api.admin_sessions as mod

        real = mod.session_annotations_repo

        class Broken:
            def __getattr__(self, name):
                return getattr(real(), name)

            def known_tags(self, *a, **k):
                raise RuntimeError("vocabulary read is down")

        monkeypatch.setattr(mod, "session_annotations_repo", lambda: Broken())
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        body = c.get("/api/admin/sessions/facets", headers=_h(token), params={"since_minutes": 1440}).json()
        assert body["tags_read_failed"] is True
        assert body["tags"] == []


class TestTheVersionCheckIsTheWriteNotAReadBeforeIt:
    """Review of #2688 (🔴). Checking the version with `store.get` and then
    writing left a window in which two saves both read the same version,
    both decided they were safe, and the second silently overwrote the
    first — the exact loss the assertion exists to prevent. The conditions
    now ride inside the statement, so the database decides."""

    def test_the_repository_refuses_a_stale_version_itself(self, seeded_app_both):
        """Tested at the repo, because that is where the race lived: the
        API's check could pass for both callers."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        from src.repositories import session_annotations_repo
        from src.repositories.session_annotations_pg import AnnotationVersionMismatch

        store = session_annotations_repo()
        first = store.upsert("race/one.jsonl", note="first", actor_id="u1")
        store.upsert("race/one.jsonl", note="second", actor_id="u2")

        # A writer still holding the FIRST version is refused by the UPDATE.
        with pytest.raises(AnnotationVersionMismatch):
            store.upsert("race/one.jsonl", note="stale", actor_id="u3",
                         expected_updated_at=first["updated_at"])
        assert store.get("race/one.jsonl")["note"] == "second"

    def test_expect_absent_is_decided_by_the_unique_index(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        from src.repositories import session_annotations_repo
        from src.repositories.session_annotations_pg import AnnotationVersionMismatch

        store = session_annotations_repo()
        store.upsert("race/two.jsonl", note="got here first", actor_id="u1")
        with pytest.raises(AnnotationVersionMismatch):
            store.upsert("race/two.jsonl", note="thought it was empty", actor_id="u2", expect_absent=True)
        assert store.get("race/two.jsonl")["note"] == "got here first"

    def test_the_matching_version_writes(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        from src.repositories import session_annotations_repo

        store = session_annotations_repo()
        saved = store.upsert("race/three.jsonl", note="mine", actor_id="u1")
        again = store.upsert("race/three.jsonl", rating="good", actor_id="u1",
                             expected_updated_at=saved["updated_at"])
        assert again["rating"] == "good" and again["note"] == "mine"

    def test_delete_carries_the_predicate_into_the_statement(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        from src.repositories import session_annotations_repo
        from src.repositories.session_annotations_pg import AnnotationVersionMismatch

        store = session_annotations_repo()
        first = store.upsert("race/four.jsonl", note="first", actor_id="u1")
        store.upsert("race/four.jsonl", note="second", actor_id="u2")

        with pytest.raises(AnnotationVersionMismatch):
            store.delete("race/four.jsonl", expected_updated_at=first["updated_at"])
        assert store.get("race/four.jsonl") is not None

    def test_an_unconditional_write_still_overwrites(self, seeded_app_both):
        """The one-shot CLI path is a deliberate act, not a stale form."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        from src.repositories import session_annotations_repo

        store = session_annotations_repo()
        store.upsert("race/five.jsonl", note="whatever", actor_id="u1")
        assert store.upsert("race/five.jsonl", note="on purpose", actor_id="u2")["note"] == "on purpose"


class TestTagLengthIsJudgedOnWhatGetsStored:
    """Review of #2688: `str.lower()` is not length-preserving in Unicode.
    The endpoint measured the raw string while the repository lowercased
    and then truncated, so a 40-character tag of `İ` passed the check and
    was stored at half its length — a 200 carrying a different tag, which
    is the contract the reject-or-honor rule exists to keep."""

    def test_a_tag_that_expands_when_lowercased_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("uni/one.jsonl", "uni-one")
        # 40 raw characters, 80 once lowercased.
        r = _put(c, token, "uni", "one.jsonl", tags=["İ" * 40])
        assert r.status_code == 422, r.text
        assert "normalized" in r.json()["detail"]

    def test_a_tag_that_fits_after_lowercasing_is_stored_whole(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("uni/two.jsonl", "uni-two")
        tag = "İ" * 15  # 30 code points lowercased — inside the limit
        body = _put(c, token, "uni", "two.jsonl", tags=[tag]).json()
        assert body["tags"] == [tag.lower()]
        assert len(body["tags"][0]) == 30

    def test_canonicalization_does_not_truncate(self, seeded_app_both):
        """The gate has to see the whole value to judge it."""
        from src.repositories.session_annotations_pg import canonical_tags, normalize_tags

        assert len(canonical_tags(["İ" * 40])[0]) == 80
        # The repository's own bound stays as a backstop for direct callers.
        assert len(normalize_tags(["İ" * 40])[0]) == 40


class TestAMalformedAssertionIsRefusedRatherThanIgnored:
    """Review of #2688 (🟡). The endpoint read `expected_updated_at` for its
    TRUTHINESS, so `""` and `null` — a version a client serialized wrong —
    were indistinguishable from not asserting anything at all. The write
    then went through unconditionally and answered `200`: the overwrite the
    assertion exists to prevent, reported as success.

    Presence is the question, not truth. Sending the field is the assertion;
    an unparseable value is a malformed one, and a malformed assertion is
    refused rather than silently downgraded to "no assertion"."""

    def test_an_empty_version_is_refused_not_treated_as_absent(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("stale/one.jsonl", "stale-1")
        assert _put(c, token, "stale", "one.jsonl", note="mine").status_code == 200

        refused = _put(c, token, "stale", "one.jsonl", note="theirs", expected_updated_at="")
        assert refused.status_code == 422, refused.text
        # And it really did not write.
        rows = _rows(c, token)
        row = next(r for r in rows if r["session_file"] == "stale/one.jsonl")
        assert row["annotation"]["note"] == "mine"

    def test_a_null_version_is_refused_too(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("stale/two.jsonl", "stale-2")
        _put(c, token, "stale", "two.jsonl", note="mine")
        assert _put(c, token, "stale", "two.jsonl", note="theirs",
                    expected_updated_at=None).status_code == 422

    def test_omitting_the_field_still_means_last_write_wins(self, seeded_app_both):
        """The CLI asserts nothing on purpose — a one-shot `annotate` is a
        deliberate act, not a stale form — and must keep working."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("stale/three.jsonl", "stale-3")
        _put(c, token, "stale", "three.jsonl", note="mine")
        assert _put(c, token, "stale", "three.jsonl", note="theirs").status_code == 200

    def test_a_malformed_expect_absent_is_refused_not_coerced(self, seeded_app_both):
        """The sibling of the version bug, in the same three lines: `bool()`
        turned `null`, `0`, `""` and `[]` into `False`, which is exactly what
        "no assertion" looks like. Two reviewers open an unannotated session,
        A saves, B's client sends `"expect_absent": null`, and B replaces A's
        note with a 200."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("absent/one.jsonl", "absent-1")
        assert _put(c, token, "absent", "one.jsonl", note="A got here first").status_code == 200

        for malformed in (None, 0, "", []):
            resp = _put(c, token, "absent", "one.jsonl", note="B", expect_absent=malformed)
            assert resp.status_code == 422, f"expect_absent={malformed!r}: {resp.text}"
        row = next(r for r in _rows(c, token) if r["session_file"] == "absent/one.jsonl")
        assert row["annotation"]["note"] == "A got here first"

    def test_expect_absent_false_is_a_well_formed_no_assertion(self, seeded_app_both):
        """`false` is not malformed — it says "I am not claiming absence" —
        and must keep working like omitting the field."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("absent/two.jsonl", "absent-2")
        _put(c, token, "absent", "two.jsonl", note="first")
        assert _put(c, token, "absent", "two.jsonl", note="second",
                    expect_absent=False).status_code == 200

    def test_expect_absent_true_still_guards_the_first_write(self, seeded_app_both):
        """The assertion has not been weakened — only malformed values are
        now refused instead of being read as silence."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("absent/three.jsonl", "absent-3")
        _put(c, token, "absent", "three.jsonl", note="A")
        conflict = _put(c, token, "absent", "three.jsonl", note="B", expect_absent=True)
        assert conflict.status_code == 409, conflict.text

    def test_two_contradictory_assertions_are_refused(self, seeded_app_both):
        """`expect_absent` and a version claim different things about the
        same row; honouring one silently discards the other."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("stale/four.jsonl", "stale-4")
        first = _put(c, token, "stale", "four.jsonl", note="mine").json()
        resp = _put(c, token, "stale", "four.jsonl", note="theirs",
                    expect_absent=True, expected_updated_at=first["updated_at"])
        assert resp.status_code == 422, resp.text

    def test_the_delete_half_has_the_same_rule(self, seeded_app_both):
        """The sibling the review did not name: `?expected_updated_at=` read
        as falsy turned a malformed assertion into an unconditional delete."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("stale/five.jsonl", "stale-5")
        _put(c, token, "stale", "five.jsonl", note="mine")

        refused = c.delete(
            "/api/admin/sessions/stale/five.jsonl/annotation",
            headers=_h(token),
            params={"expected_updated_at": ""},
        )
        assert refused.status_code == 422, refused.text
        row = next(r for r in _rows(c, token) if r["session_file"] == "stale/five.jsonl")
        assert row["annotation"]["note"] == "mine", "the malformed assertion must not delete"

        # Asserting nothing at all still deletes unconditionally.
        assert c.delete(
            "/api/admin/sessions/stale/five.jsonl/annotation", headers=_h(token)
        ).status_code == 204


class TestTheTagFilterBoundsWhatAWriteBounds:
    """Review of #2688 (🟡). A write canonicalizes a tag and THEN bounds it,
    so the stored value can be a full `MAX_TAG_LENGTH` characters. The
    filters bounded the raw query string instead, via FastAPI's own
    `max_length`, which runs before anything is trimmed — so a stored
    40-character tag became unfilterable the moment a caller put a space
    around it. The read was refusing what the write had accepted."""

    def test_a_maximum_length_tag_is_filterable_with_whitespace_around_it(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        longest = "b" * MAX_TAG_LENGTH
        _seed_session("tagcap/one.jsonl", "tagcap-1")
        assert _put(c, token, "tagcap", "one.jsonl", tags=[longest]).status_code == 200

        # Exactly what a copy-paste out of a terminal looks like.
        rows = _rows(c, token, tag=f"  {longest}  ")
        assert [r["session_file"] for r in rows] == ["tagcap/one.jsonl"]

    def test_internal_whitespace_is_collapsed_before_the_cap(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("tagcap/two.jsonl", "tagcap-2")
        assert _put(c, token, "tagcap", "two.jsonl", tags=["needs a look"]).status_code == 200
        rows = _rows(c, token, tag="Needs    a   look")
        assert [r["session_file"] for r in rows] == ["tagcap/two.jsonl"]

    def test_a_tag_too_long_once_normalized_is_still_refused(self, seeded_app_both):
        """The cap moved, it did not disappear — and the message says the
        bound is on the normalized value, since that is the surprising part."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = c.get(
            "/api/admin/sessions/list",
            headers=_h(token),
            params={"since_minutes": 1440, "tag": "c" * (MAX_TAG_LENGTH + 1)},
        )
        assert resp.status_code == 422, resp.text
        assert "normalized" in str(resp.json()["detail"])

    def test_a_whitespace_only_tag_is_refused_rather_than_matching_nothing(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = c.get(
            "/api/admin/sessions/list",
            headers=_h(token),
            params={"since_minutes": 1440, "tag": "   "},
        )
        assert resp.status_code == 422, resp.text

    def test_search_and_kpis_carry_the_same_rule(self, seeded_app_both):
        """All three read the tag through `_annotation_filter_terms`, so the
        rule cannot drift between them."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_annotations is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        longest = "d" * MAX_TAG_LENGTH
        for path, params in (
            ("/api/admin/sessions/search", {"q": "anything", "tag": f" {longest} "}),
            ("/api/admin/sessions/kpis", {"tag": f" {longest} "}),
        ):
            ok = c.get(path, headers=_h(token), params={"since_minutes": 1440, **params})
            assert ok.status_code == 200, f"{path}: {ok.text}"
            over = c.get(
                path,
                headers=_h(token),
                params={"since_minutes": 1440, **params, "tag": "e" * (MAX_TAG_LENGTH + 1)},
            )
            assert over.status_code == 422, f"{path}: {over.text}"


class TestAMalformedFilterIsMalformedOnBothBackends:
    """Review of #2688 (🟡), a regression the previous fix introduced.
    Moving the tag bound out of FastAPI put it behind the store-availability
    check, so the same nonsense request answered `422` on Postgres and a
    typed `501 requires_postgres_backend` on DuckDB — telling the caller
    their instance lacks a feature when what they sent was simply invalid.
    Input validation comes first; capability second."""

    def test_an_overlong_tag_is_422_on_whichever_backend_is_running(self, seeded_app_both):
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        for path, extra in (
            ("/api/admin/sessions/list", {}),
            ("/api/admin/sessions/search", {"q": "anything"}),
            ("/api/admin/sessions/kpis", {}),
        ):
            resp = c.get(
                path,
                headers=_h(token),
                params={"since_minutes": 1440, "tag": "f" * (MAX_TAG_LENGTH + 1), **extra},
            )
            assert resp.status_code == 422, f"{path} on {seeded_app_both['backend']}: {resp.text}"

    def test_a_whitespace_only_tag_is_422_on_both_too(self, seeded_app_both):
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = c.get(
            "/api/admin/sessions/list", headers=_h(token), params={"since_minutes": 1440, "tag": "   "}
        )
        assert resp.status_code == 422, resp.text

    def test_a_VALID_filter_still_reports_the_backend_cannot_serve_it(self, seeded_app_both):
        """The 501 has not gone away — it now means what it says."""
        if seeded_app_both["backend"] == "pg":
            pytest.skip("the refusal under test is the DuckDB one")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = c.get(
            "/api/admin/sessions/list", headers=_h(token), params={"since_minutes": 1440, "tag": "billing"}
        )
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"
