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

import json

import pytest

pytestmark = pytest.mark.pg_only

#: Must clear `support_config.MIN_SECRET_LENGTH` (32). A shorter one is
#: treated as unset, so every test here would see 503 instead of what it
#: is actually asserting.
SECRET = "push-secret-for-tests-" + "x" * 16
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


def _push(client, changes: list[dict], *, token: str | None = SECRET, version: int = 1, **envelope):
    body: dict = {"contract_version": version, "changes": changes, **envelope}
    headers = _auth(token) if token is not None else {}
    return client.post("/api/support/changes", json=body, headers=headers)


def _push_raw(client, content: bytes):
    return client.post(
        "/api/support/changes", content=content, headers={**_auth(SECRET), "Content-Type": "application/json"}
    )


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


class TestAuth:
    def test_a_good_secret_is_accepted(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        assert _push(c, [_change(row["id"])]).status_code == 200

    # Each wrong token is ALSO long enough to clear the floor (bar the
    # empty one), so the 401 proves the comparison rejected it rather
    # than the length check discarding it first. The two near-misses
    # differ from SECRET by one character at each end.
    @pytest.mark.parametrize(
        "token",
        ["wrong-secret-" + "x" * 24, "", SECRET[:-1], SECRET + "s"],
    )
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

    def test_a_vault_held_secret_is_accepted_on_the_next_request(self, state_backend, seeded_app_both, monkeypatch):
        """env > vault: with the variable unset, a secret stored through the
        admin endpoint authenticates the very next push, no restart. This is
        the instance whose env file is rewritten at boot."""
        _pg_only(state_backend)
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.delenv("AGNES_SUPPORT_PUSH_SECRET", raising=False)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        assert _push(c, [_change(row["id"])]).status_code == 503

        r = c.put(
            "/api/admin/support-secrets/AGNES_SUPPORT_PUSH_SECRET",
            json={"value": SECRET},
            headers=_auth(seeded_app_both["admin_token"]),
        )
        assert r.status_code == 200, r.text
        assert _push(c, [_change(row["id"])]).status_code == 200
        assert _push(c, [], token="wrong-secret-" + "x" * 24).status_code == 401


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
        r = _push_raw(seeded_app_both["client"], b"{not json")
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
            {"category": "a\x00b"},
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

    @pytest.mark.parametrize("kind", ["agent", "", None, "REPORTER", "Support"])
    def test_an_unknown_author_kind_is_refused_rather_than_guessed(self, state_backend, seeded_app_both, kind):
        """Refusing beats defaulting.

        The author kind decides which side of the conversation a comment
        renders on. Defaulting an unrecognised value either signs a reporter's
        own words as support, or presents support's words as the reporter's. A
        400 is visible; a wrong label is not.

        Case matters: ``Support`` is not ``support``. The map is exact, so a
        sender that shouts is told rather than guessed at.
        """
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        comment = {"id": "1", "body": "hi", "author_kind": kind, "created_at": T0}
        r = _push(c, [_change(row["id"], comments=[comment])])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"

    @pytest.mark.parametrize("envelope", [{}, {"a_key_this_version_ignores": True}])
    def test_validation_runs_before_any_write(self, state_backend, seeded_app_both, envelope):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        first, second = _file_report(c, tok), _file_report(c, tok)

        r = _push(c, [_change(first["id"]), _change(second["id"], status="nope")], **envelope)
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"
        assert "rejected_changes" not in r.json()

        untouched = c.get(f"/api/issues/{first['id']}", headers=_auth(tok)).json()
        assert untouched["status"] == "open", "the valid change applied behind a 400"
        assert untouched["external_updated_at"] is None


def _long_comment() -> dict:
    return {"id": "1", "body": "x" * 70_000, "author_kind": "admin", "created_at": T0}


def _attachment(n: int) -> dict:
    return {"id": f"a{n}", "filename": f"shot-{n}.png", "media_type": "image/png", "size": 10}


class TestPerChangeResults:
    def test_one_bad_change_is_reported_and_the_others_apply(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        first, bad, last = _file_report(c, tok), _file_report(c, tok), _file_report(c, tok)

        r = _push(
            c,
            [
                _change(first["id"]),
                _change(bad["id"], issue_key="EXT-9", comments=[_long_comment()]),
                _change(last["id"], comments=[{"id": "2", "body": "hi", "author_kind": "admin", "created_at": T0}]),
            ],
            per_change_results=True,
        )

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert (body["applied"], body["rejected"], body["comments_added"]) == (2, 1, 1)
        [rejection] = body["rejected_changes"]
        assert {k: rejection[k] for k in ("index", "issue_id", "issue_key", "error")} == {
            "index": 1,
            "issue_id": bad["id"],
            "issue_key": "EXT-9",
            "error": "comment_body_too_long",
        }
        assert "comment body" in rejection["message"] and "xxxx" not in r.text
        for applied in (first, last):
            assert c.get(f"/api/issues/{applied['id']}", headers=_auth(tok)).json()["status"] == "resolved"
        skipped = c.get(f"/api/issues/{bad['id']}", headers=_auth(tok)).json()
        assert skipped["status"] == "open" and skipped["comments"] == []
        assert skipped["external_updated_at"] is None

    def test_a_batch_where_every_change_is_rejected_is_still_200(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = {"id": "issue-1"}
        envelope = {
            "contract_version": 1,
            "per_change_results": True,
            "changes": [
                "not-an-object",
                {**_change(row["id"]), "issue_id": 5, "status": "nope"},
                _change(row["id"], issue_key="K\ud800"),
                _change(row["id"], comments=[_long_comment()]),
                _change("i" * 129),
                _change(row["id"], comments=[{**_long_comment(), "body": "a\x00b"}]),
                _change(
                    row["id"],
                    comments=[{**_long_comment(), "body": "hi", "attachments": [_attachment(n) for n in range(26)]}],
                ),
                _change(row["id"], category="C" * 301),
                _change(row["id"], updated_at="2026-09-10T12:00:00"),
            ],
        }

        r = c.post(
            "/api/support/changes",
            content=json.dumps(envelope).encode(),
            headers={**_auth(SECRET), "Content-Type": "application/json"},
        )

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False and body["applied"] == 0 and body["rejected"] == 9
        assert [(x["index"], x["issue_id"], x["issue_key"], x["error"]) for x in body["rejected_changes"]] == [
            (0, None, None, "invalid_value"),
            (1, None, "EXT-123", "invalid_status"),
            (2, row["id"], None, "invalid_value"),
            (3, row["id"], "EXT-123", "comment_body_too_long"),
            (4, None, "EXT-123", "id_too_long"),
            (5, row["id"], "EXT-123", "invalid_value"),
            (6, row["id"], "EXT-123", "too_many_attachments"),
            (7, row["id"], "EXT-123", "name_too_long"),
            (8, row["id"], "EXT-123", "invalid_timestamp"),
        ]

    def test_a_change_the_report_ignores_is_listed_with_its_reason(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        linked, fresh, closed = _file_report(c, tok), _file_report(c, tok), _file_report(c, tok)
        assert _push(c, [_change(linked["id"], issue_key="EXT-1")]).status_code == 200
        resolved = c.post(
            f"/api/admin/issues/{closed['id']}/resolve", json={}, headers=_auth(seeded_app_both["admin_token"])
        )
        assert resolved.status_code == 200, resolved.text
        moved = _change(linked["id"], issue_key="EXT-2", updated_at=T1)

        r = _push(c, [moved, _change(fresh["id"]), _change(closed["id"], issue_key="EXT-3")], per_change_results=True)

        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["ok"], body["applied"], body["stale"], body["rejected_changes"]) == (True, 1, 2, [])
        assert body["ignored_changes"] == [
            {
                "index": 0,
                "issue_id": linked["id"],
                "issue_key": "EXT-2",
                "reason": "other_ticket",
                "linked_key": "EXT-1",
            },
            {
                "index": 2,
                "issue_id": closed["id"],
                "issue_key": "EXT-3",
                "reason": "resolved_unlinked",
                "linked_key": None,
            },
        ]
        assert "ignored_changes" not in _push(c, [moved]).json()

    @pytest.mark.parametrize(
        ("envelope", "code"),
        [
            ({"per_change_results": "yes"}, "invalid_payload"),
            ({"per_change_results": True, "version": 2}, "unsupported_version"),
        ],
    )
    def test_a_bad_envelope_still_refuses_the_whole_request(self, state_backend, seeded_app_both, envelope, code):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        r = _push(c, [_change(row["id"])], **envelope)

        assert r.status_code == 400 and r.json()["error"] == code
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["status"] == "open"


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
        # `admin` on the wire, `support` in the column. See the next test.
        assert thread[0]["author_kind"] == "support"
        assert thread[0]["author_display_name"] == "Support Person (Agnes Support)"

    def test_the_senders_admin_is_stored_as_support(self, state_backend, seeded_app_both):
        """Three parties share a thread, not two.

        `admin` means an administrator of THIS instance, who on a
        customer-run one is the customer's own staff. The sender's `admin` is
        a tracker-side agent, a different party, and storing both under one
        word badged a Keboola agent's reply **Admin** to a reporter who
        administers nothing.

        The translation is allowed because it is total: this route is the only
        path that writes an externally supplied kind, and its only client
        emits two values. It is a translation, not a re-derivation: the kind
        still comes from the sender, and nothing local is consulted.
        """
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        r = _push(
            c,
            [
                _change(
                    row["id"],
                    comments=[
                        {"id": "1", "body": "theirs", "author_kind": "admin", "created_at": T0},
                        {"id": "2", "body": "mine", "author_kind": "reporter", "created_at": T0},
                    ],
                )
            ],
        )
        assert r.status_code == 200 and r.json()["comments_added"] == 2

        thread = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"]
        assert {c2["body"]: c2["author_kind"] for c2 in thread} == {"theirs": "support", "mine": "reporter"}

    def test_support_is_accepted_on_the_wire_as_itself(self, state_backend, seeded_app_both):
        """No sender says it today, and accepting it is what gives the
        ``admin`` translation an exit.

        The tracker-side app sends ``admin`` for an agent, which is what keeps
        this to two deploys and no per-instance gate. The day it sends the
        word this side stores, this side already understands it and the alias
        can go. Refusing would have made ``admin`` mean opposite parties
        depending on which way it was travelling, permanently.
        """
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        comment = {"id": "1", "body": "we shipped a fix", "author_kind": "support", "created_at": T0}
        r = _push(c, [_change(row["id"], comments=[comment])])
        assert r.status_code == 200 and r.json()["comments_added"] == 1

        thread = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"]
        assert thread[0]["author_kind"] == "support"

    @pytest.mark.parametrize("kind", [["admin"], {"kind": "admin"}, 12, True])
    def test_an_author_kind_that_is_not_a_string_is_400_not_500(
        self, state_backend, seeded_app_both, kind
    ):
        """The lookup that replaced a tuple membership test would raise
        `TypeError` on an unhashable value, and a bare 500 is not what an
        ordinary bad payload deserves."""
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        comment = {"id": "1", "body": "hi", "author_kind": kind, "created_at": T0}
        r = _push(c, [_change(row["id"], comments=[comment])])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"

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


class TestFieldBounds:
    """Devin review on #2611 — the 5 MiB body cap bounds the request, not a field."""

    @pytest.mark.parametrize(
        "body",
        [pytest.param("x" * 65_537, id="over-the-cap"), pytest.param("cut \ud83d", id="cut-mid-character")],
    )
    def test_an_invalid_comment_body_is_refused_whole(self, state_backend, seeded_app_both, body):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        change = _change(row["id"], comments=[{"id": "1", "body": body, "author_kind": "admin", "created_at": T0}])

        r = _push_raw(c, json.dumps({"contract_version": 1, "changes": [change]}).encode())

        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"] == []

    @pytest.mark.parametrize("length", [pytest.param(8_857, id="the-refused-production-reply"), 65_536])
    def test_a_comment_body_past_the_reply_box_up_to_the_cap_is_stored_whole(
        self, state_backend, seeded_app_both, length
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        body = "x" * length
        long = {"id": "1", "body": body, "author_kind": "admin", "created_at": T0}

        assert _push(c, [_change(row["id"], comments=[long])]).status_code == 200
        assert [m["body"] for m in c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"]] == [body]

    @pytest.mark.parametrize(
        "over",
        [
            {"issue_key": "E" * 129},
            {"category": "C" * 301},
        ],
    )
    def test_oversized_metadata_is_refused(self, state_backend, seeded_app_both, over):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        r = _push(c, [{**_change(row["id"]), **over}])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"

    def test_an_oversized_display_name_is_refused(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        comment = {"id": "1", "body": "hi", "author_kind": "admin", "created_at": T0, "author_display_name": "N" * 301}
        r = _push(c, [_change(row["id"], comments=[comment])])
        assert r.status_code == 400


class TestResolvedBy:
    @pytest.mark.parametrize(
        ("over", "shown"),
        [
            ({"resolved_by": " Jane Agent\n"}, "Jane Agent"),
            ({"resolved_by": "Ž" * 300}, "Ž" * 300),
            ({"resolved_by": "   "}, None),
            ({"resolved_by": None}, None),
            ({"status": "awaiting_customer", "resolved_by": "Jane Agent"}, None),
            ({"status": "open", "resolved_by": 12}, None),
        ],
        ids=["named", "300-code-points", "blank-is-absent", "null-is-absent", "ignored-beside-another-status", "unread-when-not-resolved"],
    )
    def test_the_resolver_reaches_the_report(self, state_backend, seeded_app_both, over, shown):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        assert _push(c, [_change(row["id"], **over)]).status_code == 200

        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["resolved_by"] == shown
        admin = _auth(seeded_app_both["admin_token"])
        listed = c.get("/api/admin/issues?status=all", headers=admin).json()["data"]
        assert [x["resolved_by"] for x in listed if x["id"] == row["id"]] == [shown]

    @pytest.mark.parametrize(
        ("value", "error"),
        [(12, "invalid_value"), (["Jane"], "invalid_value"), ("N" * 301, "name_too_long")],
    )
    def test_a_bad_resolver_refuses_the_change(self, state_backend, seeded_app_both, value, error):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        r = _push(c, [_change(row["id"], resolved_by=value)], per_change_results=True)

        assert r.status_code == 200, r.text
        assert [x["error"] for x in r.json()["rejected_changes"]] == [error]
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["status"] == "open"


class TestBlankOptionalFields:
    """Devin review round 2 on #2611 — blank is absent, not present-and-empty.

    Introduced by the round-1 fixes: `_text` accepted `""` for an optional
    field, so a blank `issue_key` stored a non-NULL `external_key`. The
    resolve guard is `external_key IS NULL`, so the report then looked
    mirrored to a tracker that does not hold it, and the local Resolve was
    refused — naming the empty string as the place to go and close it.
    """

    @pytest.mark.parametrize("blank", ["", "   ", " " * 400])
    def test_a_blank_issue_key_does_not_make_a_report_look_mirrored(self, state_backend, seeded_app_both, blank):
        """The 400-char case is the ordering half of this guard.

        Blank-is-absent has to be decided BEFORE the length check, or a
        whitespace-only value past its cap is rejected over content that
        means nothing — and the sender re-pushes every 400, so it would
        retry that snapshot for ever.
        """
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        assert _push(c, [_change(row["id"], issue_key=blank)]).status_code == 200

        stored = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()
        assert stored["external_key"] is None, "a blank key must not read as an external key"

    def test_a_blank_key_leaves_local_resolve_working(self, state_backend, seeded_app_both):
        """The consequence, end to end: the admin can still close it."""
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        _push(c, [_change(row["id"], status="open", issue_key="")])

        r = c.post(
            f"/api/admin/issues/{row['id']}/resolve",
            json={"resolution_note": "fixed"},
            headers=_auth(seeded_app_both["admin_token"]),
        )
        assert r.status_code == 200, r.text

    def test_a_blank_category_is_stored_as_null(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        _push(c, [_change(row["id"], category="   ")])

        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["external_category"] is None


class TestErrorEnvelopeIsConsistent:
    def test_an_oversized_body_uses_this_route_s_envelope(self, state_backend, seeded_app_both):
        """Devin review round 2 — the 413 was FastAPI's `detail` shape.

        Every other error here answers `{ok, error, message}`. A caller
        parsing one shape should not find a different one for a single
        status, even though the sender only reads the status code.
        """
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        oversized = b'{"contract_version": 1, "changes": [' + b"x" * (5 * 1024 * 1024) + b"]}"

        r = _push_raw(c, oversized)

        assert r.status_code == 413
        body = r.json()
        assert body["ok"] is False and body["error"] == "payload_too_large"
        assert "detail" not in body, "413 fell back to FastAPI's envelope"


class TestTimestampsMustCarryAnOffset:
    """Devin review on #2611 — a naive timestamp weakens the fence.

    `external_updated_at` is `timestamptz`, so a value with no offset is
    resolved against whatever the session timezone happens to be. Since that
    column IS the ordering fence, a naive value can order two snapshots
    wrongly and apply stale tracker state.
    """

    @pytest.mark.parametrize(
        "naive",
        ["2026-09-10T12:00:00", "2026-09-10 12:00:00", "2026-09-10"],
    )
    def test_a_naive_change_timestamp_is_refused(self, state_backend, seeded_app_both, naive):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        r = _push(c, [_change(row["id"], updated_at=naive)])

        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["status"] == "open"

    def test_a_naive_comment_timestamp_is_refused(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        comment = {"id": "1", "body": "hi", "author_kind": "admin", "created_at": "2026-09-10T12:00:00"}
        r = _push(c, [_change(row["id"], comments=[comment])])
        assert r.status_code == 400

    @pytest.mark.parametrize(
        "aware", ["2026-09-10T12:00:00+00:00", "2026-09-10T12:00:00Z", "2026-09-10T14:00:00+02:00"]
    )
    def test_an_offset_bearing_timestamp_is_accepted(self, state_backend, seeded_app_both, aware):
        """Every spelling a real sender emits must still work — including
        `Z`, which `datetime.fromisoformat` accepts from 3.11 on."""
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        assert _push(c, [_change(row["id"], updated_at=aware)]).status_code == 200


class TestSyncedAuthorIsVisible:
    def test_the_display_name_is_returned_for_a_synced_comment(self, state_backend, seeded_app_both):
        """Devin review on #2611 — the column existed and nothing read it.

        A synced comment has no `author_email` and no `author_id`, so every
        display surface fell through to "—". The API must carry the name for
        the web page and both CLIs to have anything to show.
        """
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        comment = {
            "id": "10234",
            "body": "we shipped a fix",
            "author_kind": "admin",
            "author_display_name": "Taylor Support (Agnes Support)",
            "created_at": T0,
        }
        _push(c, [_change(row["id"], comments=[comment])])

        got = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"][0]
        assert got["author_display_name"] == "Taylor Support (Agnes Support)"
        assert got["author_email"] is None and got["author_id"] is None, (
            "the premise of the bug: both local identity fields are empty, so "
            "any surface that does not read author_display_name shows nothing"
        )


class TestConcurrentInsertConflict:
    """What happens when the partial unique index actually fires.

    The constraint's own behaviour is pinned separately, against a live
    database, in ``test_issue_reports_external_pg.py``.
    """

    def _raise_on(self, issue_id: str, real):
        """Patch the CLASS, so the handler's own freshly-built repo is caught.

        Both parameters matter and both were wrong at first: the patched
        attribute is an unbound function, so it receives ``repo_self``
        first, and the endpoint calls ``apply_external_change(**change)``,
        so ``issue_id`` arrives as a KEYWORD. Getting either wrong makes the
        fake silently never fire and the test pass against a 200 — which is
        exactly the shape of test this class exists to avoid.
        """
        from sqlalchemy.exc import IntegrityError

        def fake(repo_self, *args, **kw):
            target = kw.get("issue_id", args[0] if args else None)
            if target == issue_id:
                # Must name the index. Only THAT violation is a retryable
                # conflict; the endpoint re-raises anything else, so a
                # generic "duplicate key" here would not exercise the path
                # this class is about (and silently tested the wrong branch
                # until the narrowing landed).
                raise IntegrityError(
                    "INSERT ...",
                    {},
                    Exception('duplicate key value violates unique constraint "uq_issue_comments_external_id"'),
                )
            return real(repo_self, *args, **kw)

        return fake

    @pytest.mark.parametrize("envelope", [{}, {"per_change_results": True}])
    def test_a_conflict_is_a_409_not_a_500(self, state_backend, seeded_app_both, monkeypatch, envelope):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        monkeypatch.setattr(
            type(repo), "apply_external_change", self._raise_on(row["id"], type(repo).apply_external_change)
        )

        r = _push(c, [_change(row["id"])], **envelope)
        assert r.status_code == 409, "an unhandled IntegrityError would be a bare 500"
        assert r.json()["error"] == "apply_conflict"
        assert r.json()["ok"] is False, "a 2xx would tell the sender to stop re-pushing"

    def test_a_conflict_does_not_abandon_the_rest_of_the_batch(self, state_backend, seeded_app_both, monkeypatch):
        """The loop continues, so one lost race does not cost the others.

        They would eventually be re-pushed by the sweep either way, but
        "eventually" is an hour and the changes are a customer's support
        thread.
        """
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        doomed, survivor = _file_report(c, tok), _file_report(c, tok)

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        monkeypatch.setattr(
            type(repo), "apply_external_change", self._raise_on(doomed["id"], type(repo).apply_external_change)
        )

        r = _push(c, [_change(doomed["id"]), _change(survivor["id"])])

        assert r.status_code == 409
        assert r.json()["conflicts"] == 1 and r.json()["applied"] == 1
        after = c.get(f"/api/issues/{survivor['id']}", headers=_auth(tok)).json()
        assert after["status"] == "resolved", "the change after the conflict never ran"


    def test_an_unrelated_integrity_error_is_not_called_a_conflict(self, state_backend, seeded_app_both, monkeypatch):
        """Devin review on #2611 — one diagnosis for every IntegrityError.
        """
        _pg_only(state_backend)
        from sqlalchemy.exc import IntegrityError

        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()

        def fake(repo_self, *args, **kw):
            raise IntegrityError(
                "INSERT ...", {}, Exception('null value in column "body" violates not-null constraint')
            )

        monkeypatch.setattr(type(repo), "apply_external_change", fake)

        # It propagates rather than being converted here, which is the whole
        # point: `app/main.py`'s handler turns it into a real 500 with a
        # stack trace. TestClient re-raises server exceptions, so the raise
        # IS the assertion — a `409` would mean the narrowing had failed.
        with pytest.raises(IntegrityError):
            c.post(
                "/api/support/changes",
                json={"contract_version": 1, "changes": [_change(row["id"])]},
                headers=_auth(SECRET),
            )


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


class TestTheStoredKeyIsCanonical:
    """The tracker's key is stored the way every surface hands it back.

    `_text` checks `value.strip()` for emptiness but returned the ORIGINAL
    string, so a snapshot carrying `" EXT-123 "` stored it padded — while the
    drawer, `agnes issue show`, the `?report=` deep link and the MCP tools all
    trim what a reader gives them. A key that is displayed in one form and
    stored in another is one nobody can act on, and it is the receiver's job
    to normalize because it is the only place the value enters. (Devin Review
    on #2641; the lookup's own `BTRIM` is the belt to this pair of braces.)
    """

    def test_padding_is_stripped_before_it_is_stored(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        row = _file_report(c, seeded_app_both["analyst_token"])
        assert _push(c, [_change(row["id"], issue_key="  EXT-777  ")]).status_code == 200

        from src.repositories import issue_reports_repo

        stored = issue_reports_repo().get(row["id"])
        assert stored["external_key"] == "EXT-777", "stored padded, so shown and stored differ"
