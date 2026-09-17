"""``POST /api/support/changes`` — the inbound receiver, on Postgres.

The endpoint the external tracker pushes to. Its whole job is to apply a
snapshot durably and only then answer 200: a non-2xx costs nothing, because
the sender's sweep re-pushes, while a premature 200 loses the change in
silence.

Four properties under test that are not obvious from the handler:

* **Auth comes before the backend.** The push secret is checked before any
  repository is resolved, so an unauthenticated caller learns nothing about
  this instance — not even which app-state backend it runs. That is also
  what keeps the mutation parity sweep clean without an exemption: with no
  secret configured both backends answer the same 503.
* **Unconfigured is 503, not 404 or 401.** An operator who has not set the
  secret has a misconfiguration, and 503 says so without pretending the
  route is absent or that the caller guessed wrong.
* **A validation failure applies nothing.** The payload is validated whole
  before the first write, so a bad comment in the second change cannot leave
  the first one half-applied behind a 400.
* **An unknown issue is skipped, not fatal.** A report deleted locally must
  not wedge every other change in the batch for ever — the sweep would
  re-push the same batch hourly and it would 4xx every time.
"""

from __future__ import annotations

import pytest

SECRET = "push-secret-for-tests"
T0 = "2026-09-10T12:00:00+00:00"
T1 = "2026-09-10T12:05:00+00:00"


@pytest.fixture(autouse=True)
def _push_secret(monkeypatch):
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", SECRET)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _file_report(client, analyst_token: str) -> dict:
    r = client.post("/api/issues", json={"title": "Tables render raw"}, headers=_auth(analyst_token))
    assert r.status_code == 201, r.text
    return r.json()


def _change(issue_id: str, **over) -> dict:
    change = {
        "issue_id": issue_id,
        "issue_key": "EXT-123",
        "status": "resolved",
        "category": "Technical issues",
        "updated_at": T0,
        "comments": [],
    }
    change.update(over)
    return change


def _push(client, changes: list[dict], *, token: str | None = SECRET, version: int = 1):
    body: dict = {"contract_version": version, "changes": changes}
    headers = _auth(token) if token is not None else {}
    return client.post("/api/support/changes", json=body, headers=headers)


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


class TestAuth:
    def test_a_good_secret_is_accepted(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        assert _push(c, [_change(row["id"])]).status_code == 200

    @pytest.mark.parametrize("token", ["wrong-secret", "", "push-secret-for-test", "push-secret-for-testss"])
    def test_a_wrong_secret_is_401(self, state_backend, seeded_app_both, token):
        _pg_only(state_backend)
        r = _push(seeded_app_both["client"], [], token=token)
        assert r.status_code == 401 and r.json()["error"] == "unauthorized"

    def test_no_header_at_all_is_401(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        r = _push(seeded_app_both["client"], [], token=None)
        assert r.status_code == 401

    def test_a_session_token_is_not_accepted(self, state_backend, seeded_app_both):
        """This route has one credential and it is not a user's.

        An analyst PAT reaching it would let any signed-in user rewrite the
        status and thread of any report on the instance.
        """
        _pg_only(state_backend)
        r = _push(seeded_app_both["client"], [], token=seeded_app_both["analyst_token"])
        assert r.status_code == 401

    def test_an_admin_token_is_not_accepted_either(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        r = _push(seeded_app_both["client"], [], token=seeded_app_both["admin_token"])
        assert r.status_code == 401

    def test_unconfigured_is_503_and_never_authenticates(self, state_backend, seeded_app_both, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        c = seeded_app_both["client"]

        assert _push(c, [], token="anything").status_code == 503
        # The empty-string bearer is the case that matters: a receiver that
        # compared it against an unset secret would authenticate it.
        assert _push(c, [], token="").status_code == 503
        assert _push(c, [], token=None).status_code == 503


class TestValidation:
    def test_an_unknown_contract_version_is_refused(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        r = _push(seeded_app_both["client"], [], version=2)
        assert r.status_code == 400 and r.json()["error"] == "unsupported_version"

    @pytest.mark.parametrize(
        "body",
        [
            {"contract_version": 1},
            {"contract_version": 1, "changes": "not-a-list"},
            {"changes": []},
            [],
        ],
    )
    def test_a_malformed_envelope_is_refused(self, state_backend, seeded_app_both, body):
        _pg_only(state_backend)
        r = seeded_app_both["client"].post("/api/support/changes", json=body, headers=_auth(SECRET))
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"

    def test_a_body_that_is_not_json_is_refused(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        r = seeded_app_both["client"].post(
            "/api/support/changes", content=b"{not json", headers={**_auth(SECRET), "Content-Type": "application/json"}
        )
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"

    @pytest.mark.parametrize(
        "over",
        [
            {"status": "in_progress"},
            {"status": None},
            {"updated_at": "last Tuesday"},
            {"updated_at": None},
            {"issue_id": ""},
            {"comments": "not-a-list"},
        ],
    )
    def test_a_malformed_change_is_refused(self, state_backend, seeded_app_both, over):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        # Merged rather than passed as kwargs: `over` may replace `issue_id`,
        # which would collide with the helper's positional argument.
        r = _push(c, [{**_change(row["id"]), **over}])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"

    @pytest.mark.parametrize("kind", ["agent", "support", "", None, "REPORTER"])
    def test_an_unknown_author_kind_is_refused_rather_than_guessed(self, state_backend, seeded_app_both, kind):
        """Refusing beats defaulting.

        Agnes has exactly two author kinds and they decide which side of the
        conversation a comment renders on. Defaulting an unrecognised value
        either signs a reporter's own words as support, or presents support's
        words as the reporter's. A 400 is visible; a wrong label is not.
        """
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        comment = {"id": "1", "body": "hi", "author_kind": kind, "created_at": T0}
        r = _push(c, [_change(row["id"], comments=[comment])])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"

    def test_validation_runs_before_any_write(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        first, second = _file_report(c, tok), _file_report(c, tok)

        r = _push(c, [_change(first["id"]), _change(second["id"], status="nope")])
        assert r.status_code == 400

        untouched = c.get(f"/api/issues/{first['id']}", headers=_auth(tok)).json()
        assert untouched["status"] == "open", "the valid change applied behind a 400"
        assert untouched["external_updated_at"] is None


class TestApplying:
    def test_status_and_category_land_on_the_record(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        assert _push(c, [_change(row["id"])]).status_code == 200

        got = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()
        assert got["status"] == "resolved"
        assert got["external_category"] == "Technical issues"
        assert got["external_key"] == "EXT-123"

    def test_a_null_category_is_stored_as_null(self, state_backend, seeded_app_both):
        """Untriaged renders as nothing, never as an invented default."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        _push(c, [_change(row["id"], category=None)])

        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["external_category"] is None

    def test_comments_arrive_and_the_reporter_can_see_them(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        comment = {
            "id": "10234",
            "body": "we shipped a fix",
            "author_kind": "admin",
            "author_display_name": "Support Person (Agnes Support)",
            "created_at": T0,
        }
        r = _push(c, [_change(row["id"], comments=[comment])])
        assert r.status_code == 200 and r.json()["comments_added"] == 1

        thread = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"]
        assert len(thread) == 1
        assert thread[0]["body"] == "we shipped a fix"
        assert thread[0]["author_kind"] == "admin"
        assert thread[0]["author_display_name"] == "Support Person (Agnes Support)"

    def test_re_pushing_the_same_snapshot_changes_nothing(self, state_backend, seeded_app_both):
        """The sweep re-pushes recent tickets every run. That must be inert."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        comment = {"id": "10234", "body": "hi", "author_kind": "admin", "created_at": T0}

        first = _push(c, [_change(row["id"], comments=[comment])])
        again = _push(c, [_change(row["id"], comments=[comment])])

        assert first.json()["applied"] == 1
        assert again.json() == {**again.json(), "applied": 0, "comments_added": 0}
        assert len(c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"]) == 1

    def test_an_older_snapshot_does_not_walk_the_record_backwards(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        _push(c, [_change(row["id"], status="resolved", updated_at=T1)])
        r = _push(c, [_change(row["id"], status="open", category=None, updated_at=T0)])

        assert r.status_code == 200 and r.json()["applied"] == 0
        got = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()
        assert got["status"] == "resolved" and got["external_category"] == "Technical issues"

    def test_an_unknown_issue_is_skipped_not_fatal(self, state_backend, seeded_app_both):
        """A locally deleted report must not wedge the rest of the batch.

        The sweep would re-push the same batch every hour and every change in
        it would fail behind the one that cannot apply.
        """
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        r = _push(c, [_change("iss_doesnotexist"), _change(row["id"])])

        assert r.status_code == 200
        assert r.json()["applied"] == 1 and r.json()["unknown"] == 1
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["status"] == "resolved"

    def test_several_changes_apply_in_one_call(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        first, second = _file_report(c, tok), _file_report(c, tok)

        r = _push(c, [_change(first["id"]), _change(second["id"], status="open", category=None)])

        assert r.json()["applied"] == 2
        assert c.get(f"/api/issues/{first['id']}", headers=_auth(tok)).json()["status"] == "resolved"
        assert c.get(f"/api/issues/{second['id']}", headers=_auth(tok)).json()["status"] == "open"

    def test_an_empty_batch_is_accepted(self, state_backend, seeded_app_both):
        """The sweep pushes an empty list when nothing changed."""
        _pg_only(state_backend)
        r = _push(seeded_app_both["client"], [])
        assert r.status_code == 200 and r.json()["applied"] == 0


class TestIsolation:
    def test_a_synced_reply_is_visible_to_its_reporter_and_nobody_else(self, state_backend, seeded_app_both):
        """``issue_owner_id`` in practice.

        The reply is written for the reporter; another analyst must not see
        it, and the 404 (not 403) keeps ids unprobeable, exactly as the
        locally authored path already does.
        """
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        comment = {"id": "10234", "body": "private reply", "author_kind": "admin", "created_at": T0}
        _push(c, [_change(row["id"], comments=[comment])])

        mine = c.get(f"/api/issues/{row['id']}", headers=_auth(tok))
        assert mine.status_code == 200 and len(mine.json()["comments"]) == 1

        # Same construction as `test_owner_boundary_is_404_not_403` in
        # `test_issues_api_pg.py`: a report owned by somebody who is not the
        # calling analyst, made through the repo because only two users are
        # seeded.
        from src.repositories import issue_reports_repo

        theirs = issue_reports_repo().create(
            title="theirs",
            body=None,
            kind="bug",
            created_by="other-user",
            created_by_email=None,
            source_surface="web",
            page_url=None,
            context=None,
        )
        _push(c, [_change(theirs["id"], comments=[{**comment, "id": "10235"}])])

        assert c.get(f"/api/issues/{theirs['id']}", headers=_auth(tok)).status_code == 404

        synced = issue_reports_repo().list_comments(theirs["id"])
        assert len(synced) == 1
        assert synced[0]["issue_owner_id"] == "other-user", (
            "issue_owner_id is denormalized from the report's created_by so the "
            "internal table row-filters without a join; a wrong one hides the "
            "reply from the person it was written for"
        )
