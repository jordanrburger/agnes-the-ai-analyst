"""Files that came with a comment synced from the external tracker.

The push names each file as a REF; the bytes are fetched afterwards through
the outbound credentials and stored beside the report. Three surfaces meet
here and each has a way of going wrong that the others cannot see:

* **The receiver** validates refs with the rest of the batch, before the
  first write — so a malformed attachment refuses the whole push rather than
  half-applying it. Same property ``test_validation_runs_before_any_write``
  asserts for a bad status, and for the same reason: the sender treats a 400
  as "nothing happened".
* **The fetch** must leave a failed file fetchable. A transient failure that
  stamped ``fetch_error`` would strand a screenshot permanently, which is the
  blast radius the outbound path already refuses for a bad secret.
* **The serve route** must scope the lookup to the report the caller was
  authorized for. Reaching another report's file by naming its id is the one
  failure here that is a data leak rather than a missing picture.
"""

from __future__ import annotations

import base64

import pytest

from tests.db_pg._issue_helpers import make_attachments_due, store_attachment_bytes

SECRET = "push-secret-for-tests-" + "x" * 16
T0 = "2026-09-10T12:00:00+00:00"

#: A one-pixel PNG, so the bytes that come back are comparable.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


PG_ONLY = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


@pytest.fixture(autouse=True)
def _push_secret(monkeypatch):
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", SECRET)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


def _file_report(client, token: str) -> dict:
    r = client.post("/api/issues", json={"title": "Chart axis is inverted"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _attachment(**over) -> dict:
    ref = {"id": "26793", "filename": "screenshot.png", "media_type": "image/png", "size": 25044}
    ref.update(over)
    return ref


def _change(issue_id: str, attachments: list[dict] | None, **over) -> dict:
    comment = {
        "id": "10234",
        "body": "Here is what I see: ![screenshot.png](/api/issues/x/attachments/26793)",
        "author_kind": "admin",
        "author_display_name": "Support Person (Agnes Support)",
        "created_at": T0,
    }
    if attachments is not None:
        comment["attachments"] = attachments
    change = {
        "issue_id": issue_id,
        "issue_key": "EXT-123",
        "status": "open",
        "category": None,
        "updated_at": T0,
        "comments": [comment],
    }
    change.update(over)
    return change


def _push(client, changes: list[dict]):
    return client.post(
        "/api/support/changes",
        json={"contract_version": 1, "changes": changes},
        headers=_auth(SECRET),
    )


@PG_ONLY
class TestReceiverValidation:
    """A malformed ref refuses the batch. It never lands half-applied."""

    @pytest.mark.parametrize(
        "over",
        [
            {"id": ""},
            {"id": None},
            {"filename": None},
            {"media_type": None},
            {"size": "25044"},  # a string, not an integer
            {"size": True},  # bool is an int in Python; it is not a byte count
            {"size": -1},
            {"size": 2 * 1024 * 1024 * 1024},
        ],
    )
    def test_a_malformed_attachment_is_refused(self, state_backend, seeded_app_both, over):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        r = _push(c, [_change(row["id"], [_attachment(**over)])])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"
        # and nothing was written
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"] == []

    def test_attachments_are_optional(self, state_backend, seeded_app_both):
        """Every comment written before this field existed carries no key, and
        a sender with nothing to declare should not have to send an empty
        list to say so."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        r = _push(c, [_change(row["id"], None)])
        assert r.status_code == 200
        assert r.json()["comments_added"] == 1 and r.json()["attachments_added"] == 0

    def test_too_many_attachments_on_one_comment_is_refused(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        many = [_attachment(id=str(n)) for n in range(26)]
        assert _push(c, [_change(row["id"], many)]).status_code == 400

    def test_a_padded_id_is_trimmed_rather_than_stored_as_typed(self, state_backend, seeded_app_both):
        """An identifier, not prose. Stored padded it would pass validation
        here, fail the sender's own path check, and be stamped permanently --
        a file lost to a space, with the minted URL unable to match it
        either."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        assert _push(c, [_change(row["id"], [_attachment(id="  26793  ")])]).status_code == 200

        from src.repositories import issue_reports_repo

        assert issue_reports_repo().get_attachment(row["id"], "26793") is not None

    def test_an_id_that_is_only_whitespace_is_refused(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        assert _push(c, [_change(row["id"], [_attachment(id="   ")])]).status_code == 400

    def test_duplicate_ids_within_one_comment_are_refused(self, state_backend, seeded_app_both):
        """The unique index would abort the whole transaction on the second
        one, which surfaces as a retryable-looking 409 the sender would repeat
        for ever. Saying 400 names the payload instead."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        r = _push(c, [_change(row["id"], [_attachment(), _attachment()])])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"


@PG_ONLY
class TestRefsAreStored:
    def test_a_ref_arrives_and_is_queued_for_fetch(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        r = _push(c, [_change(row["id"], [_attachment()])])
        assert r.status_code == 200 and r.json()["attachments_added"] == 1

        from src.repositories import issue_reports_repo

        pending = issue_reports_repo().list_pending_attachments()
        mine = [p for p in pending if p["issue_id"] == row["id"]]
        assert len(mine) == 1
        assert mine[0]["external_attachment_id"] == "26793"
        assert mine[0]["filename"] == "screenshot.png"
        assert mine[0]["size_bytes"] == 25044

    def test_re_pushing_the_same_snapshot_adds_no_second_ref(self, state_backend, seeded_app_both):
        """The sweep re-pushes recent tickets every run. A comment already
        held is skipped, so its refs are not offered again."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        first = _push(c, [_change(row["id"], [_attachment()])])
        again = _push(c, [_change(row["id"], [_attachment()])])
        assert first.json()["attachments_added"] == 1
        assert again.json()["attachments_added"] == 0

        from src.repositories import issue_reports_repo

        assert len([p for p in issue_reports_repo().list_pending_attachments() if p["issue_id"] == row["id"]]) == 1


@PG_ONLY
class TestServe:
    """The route answers 404 for everything that is not a stored file."""

    def _stored(self, client, token, tmp_path, monkeypatch):
        """A report carrying one attachment whose bytes are on disk."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        row = _file_report(client, token)
        assert _push(client, [_change(row["id"], [_attachment()])]).status_code == 200

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        ref = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        path = store_attachment_bytes(row["id"], "26793", PNG)
        repo.mark_attachment_stored(ref["id"], stored_path=path)
        return row

    def test_a_stored_attachment_is_served_to_its_reporter(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = self._stored(c, tok, tmp_path, monkeypatch)

        got = c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok))
        assert got.status_code == 200, got.text
        assert got.content == PNG
        assert got.headers["content-type"].startswith("image/png")
        assert got.headers["x-content-type-options"] == "nosniff"
        assert got.headers["content-disposition"] == 'inline; filename="screenshot.png"'

    def test_a_ref_whose_bytes_have_not_landed_is_404(self, state_backend, seeded_app_both):
        """Which is the same answer as "no such file", on purpose: the page
        says which by rendering the filename, not by reading a status code."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        assert _push(c, [_change(row["id"], [_attachment()])]).status_code == 200
        assert c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok)).status_code == 404

    def test_another_reports_attachment_is_not_reachable_by_id(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """The lookup is scoped to the report the caller was authorized for.
        This is the one failure here that leaks data rather than a picture."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        holder = self._stored(c, tok, tmp_path, monkeypatch)
        other = _file_report(c, tok)
        assert other["id"] != holder["id"]

        got = c.get(f"/api/issues/{other['id']}/attachments/26793", headers=_auth(tok))
        assert got.status_code == 404, got.text

    def test_another_users_attachment_is_not_reachable_at_all(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """The cross-REPORT test above shares one reporter, so it exercises
        the repository's scoping rather than the ownership gate. This one
        crosses the gate: a different person's report answers 404, and an
        admin reads it, which is the posture `_owned_or_admin` states."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        monkeypatch.setenv("DATA_DIR", str(tmp_path))

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        theirs = repo.create(
            title="somebody else's report",
            body=None,
            kind="bug",
            created_by="other-user",
            created_by_email=None,
            source_surface="web",
            page_url=None,
            context=None,
        )
        assert _push(c, [_change(theirs["id"], [_attachment()])]).status_code == 200

        ref = next(p for p in repo.list_pending_attachments() if p["issue_id"] == theirs["id"])
        repo.mark_attachment_stored(
            ref["id"], stored_path=store_attachment_bytes(theirs["id"], "26793", PNG)
        )

        url = f"/api/issues/{theirs['id']}/attachments/26793"
        assert c.get(url, headers=_auth(tok)).status_code == 404
        assert c.get(url, headers=_auth(seeded_app_both["admin_token"])).status_code == 200

    def test_a_non_image_is_sent_as_a_download_and_never_typed_inline(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """A media type is a browser instruction chosen by whoever uploaded
        the file, so only the allowlisted image types survive; an SVG is
        deliberately not among them."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        ref = _attachment(id="26794", filename="evil.svg", media_type="image/svg+xml")
        assert _push(c, [_change(row["id"], [ref])]).status_code == 200

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        stored = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        repo.mark_attachment_stored(
            stored["id"], stored_path=store_attachment_bytes(row["id"], "26794", b"<svg/>")
        )

        got = c.get(f"/api/issues/{row['id']}/attachments/26794", headers=_auth(tok))
        assert got.status_code == 200, got.text
        assert got.headers["content-type"].startswith("application/octet-stream")
        assert got.headers["content-disposition"].startswith("attachment;")

    def test_a_filename_cannot_inject_a_response_header(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """The name is the tracker's, which got it from whoever uploaded the
        file — so a quote or a newline in it is header injection rather than
        a cosmetic problem."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        ref = _attachment(id="26795", filename='a".png\r\nX-Evil: 1')
        assert _push(c, [_change(row["id"], [ref])]).status_code == 200

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        stored = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        repo.mark_attachment_stored(
            stored["id"], stored_path=store_attachment_bytes(row["id"], "26795", PNG)
        )

        got = c.get(f"/api/issues/{row['id']}/attachments/26795", headers=_auth(tok))
        assert got.status_code == 200, got.text
        assert "x-evil" not in {k.lower() for k in got.headers}
        # CR, LF and the quote are stripped before the basename is taken, so
        # nothing can close the quoted string or start a second header; what
        # is left of the name then survives as RFC 5987 percent-encoding
        # rather than as a row of underscores.
        disposition = got.headers["content-disposition"]
        assert "\r" not in disposition and "\n" not in disposition and '"' not in disposition
        assert disposition == "inline; filename*=utf-8''a.pngX-Evil%3A%201"


def _thread(client, token, issue_id) -> list[dict]:
    r = client.get(f"/api/issues/{issue_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["comments"]


def _queued_refs(repo, issue_id) -> dict[str, list[dict]]:
    refs: dict[str, list[dict]] = {}
    for ref in repo.list_pending_attachments(limit=100):
        if ref["issue_id"] == issue_id:
            refs.setdefault(ref["external_attachment_id"], []).append(ref)
    return refs


@PG_ONLY
class TestTheThreadNamesAFileThatIsNotHere:
    def test_a_stamped_file_is_unavailable_and_an_unfetched_one_pending(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        files = [
            _attachment(id="1", filename="shot.png"),
            _attachment(id="2", filename="trace.log", media_type="text/plain"),
            _attachment(id="3", filename="later.png"),
        ]
        assert _push(c, [_change(row["id"], files)]).status_code == 200
        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        refs = _queued_refs(repo, row["id"])
        repo.mark_attachment_stored(refs["1"][0]["id"], stored_path=store_attachment_bytes(row["id"], "1", PNG))
        repo.mark_attachment_error(refs["2"][0]["id"], error="400 invalid_payload from support intake")

        [comment] = _thread(c, tok, row["id"])
        assert comment["unavailable_attachments"] == [{"id": "2", "filename": "trace.log"}]
        assert comment["pending_attachments"] == [{"id": "3", "filename": "later.png"}]
        assert comment["removed_attachments"] == []
        assert "invalid_payload" not in str(comment)

    def test_a_removed_file_stays_removed_when_it_was_also_stamped(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        assert _push(c, [_change(row["id"], [_attachment()])]).status_code == 200
        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        [ref] = _queued_refs(repo, row["id"])["26793"]
        repo.mark_attachment_error(ref["id"], error="too large")
        removal = _change(row["id"], None, updated_at="2026-09-10T13:00:00+00:00", removed_attachments=["26793"])
        removal["comments"] = []
        assert _push(c, [removal]).status_code == 200

        [comment] = _thread(c, tok, row["id"])
        assert comment["removed_attachments"] == [{"id": "26793", "filename": "screenshot.png"}]
        assert comment["unavailable_attachments"] == []
        assert comment["pending_attachments"] == []

    def test_a_file_two_comments_share_is_judged_on_all_its_copies(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        change = _change(row["id"], [_attachment(id="7"), _attachment(id="8", filename="b.png")])
        change["comments"].append({**change["comments"][0], "id": "10235"})
        assert _push(c, [change]).status_code == 200
        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        refs = _queued_refs(repo, row["id"])
        repo.mark_attachment_error(refs["7"][0]["id"], error="x")
        repo.mark_attachment_stored(refs["7"][1]["id"], stored_path=store_attachment_bytes(row["id"], "7", PNG))
        repo.mark_attachment_error(refs["8"][0]["id"], error="x")

        lists = [(cm["unavailable_attachments"], cm["pending_attachments"]) for cm in _thread(c, tok, row["id"])]
        assert lists == [([], [{"id": "8", "filename": "b.png"}])] * 2

        repo.mark_attachment_error(refs["8"][1]["id"], error="x")
        lists = [(cm["unavailable_attachments"], cm["pending_attachments"]) for cm in _thread(c, tok, row["id"])]
        assert lists == [([{"id": "8", "filename": "b.png"}], [])] * 2


@PG_ONLY
class TestFetchClassification:
    """A failed fetch must leave the file fetchable unless it truly cannot be."""

    def _queued(self, client, token):
        row = _file_report(client, token)
        assert _push(client, [_change(row["id"], [_attachment()])]).status_code == 200

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        return repo, next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])

    def test_a_transient_failure_backs_off_and_stays_in_the_queue(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        repo, ref = self._queued(seeded_app_both["client"], seeded_app_both["analyst_token"])

        assert repo.record_failed_attachment_fetch(ref["id"], base_seconds=60, max_seconds=3600) == (1, 0)
        # Still pending, and simply not due yet — the row was never stamped.
        assert ref["id"] not in {p["id"] for p in repo.list_pending_attachments()}
        assert repo.get_attachment(ref["issue_id"], "26793")["fetch_error"] is None

    def test_a_permanent_refusal_leaves_the_queue_and_keeps_the_ref(self, state_backend, seeded_app_both):
        """A file past the tracker's response ceiling will never be handed
        over. The ref stays, so the thread still says a file existed."""
        _pg_only(state_backend)
        repo, ref = self._queued(seeded_app_both["client"], seeded_app_both["analyst_token"])

        repo.mark_attachment_error(ref["id"], error="400 invalid_payload from support intake")
        assert ref["id"] not in {p["id"] for p in repo.list_pending_attachments()}
        stored = repo.get_attachment(ref["issue_id"], "26793")
        assert stored["fetch_error"] == "400 invalid_payload from support intake"
        assert stored["filename"] == "screenshot.png" and stored["size_bytes"] == 25044

    def test_an_error_is_clearable_so_one_blip_does_not_strand_a_file(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        repo, ref = self._queued(seeded_app_both["client"], seeded_app_both["analyst_token"])

        repo.mark_attachment_error(ref["id"], error="whatever")
        repo.mark_attachment_error(ref["id"], error=None)
        assert ref["id"] in {p["id"] for p in repo.list_pending_attachments()}

    def test_storing_the_bytes_clears_the_failure_counter(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        repo, ref = self._queued(seeded_app_both["client"], seeded_app_both["analyst_token"])

        repo.record_failed_attachment_fetch(ref["id"], base_seconds=60, max_seconds=3600)
        repo.mark_attachment_stored(ref["id"], stored_path="issues/x/attachments/26793")
        stored = repo.get_attachment(ref["issue_id"], "26793")
        assert stored["stored_path"] == "issues/x/attachments/26793"
        assert stored["fetch_error"] is None


@PG_ONLY
class TestFetchGuards:
    """What the fetch refuses before it ever makes a request."""

    def test_a_file_too_large_to_hold_is_stamped_without_being_requested(
        self, state_backend, seeded_app_both, monkeypatch
    ):
        """The response is read whole into memory and decoded into a second
        copy, so a ref declaring more than this instance will hold is refused
        rather than attempted. The size is the tracker's own metadata, so the
        answer cannot change on a retry."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        huge = _attachment(size=64 * 1024 * 1024)
        assert _push(c, [_change(row["id"], [huge])]).status_code == 200

        import app.services.support_sender as sender
        from src.repositories import issue_reports_repo

        posted = []
        monkeypatch.setattr(sender, "_post", lambda *a, **k: posted.append(a) or {})

        repo = issue_reports_repo()
        ref = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        assert sender.fetch_attachment(ref) is False
        assert posted == []
        assert "fetch limit" in repo.get_attachment(row["id"], "26793")["fetch_error"]

    def test_an_empty_file_is_stored_rather_than_retried_for_ever(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """`""` is the valid base64 encoding of an empty file, and a declared
        size of zero is accepted, so a truthiness test on the encoded string
        would classify a legitimately empty attachment as corruption."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        empty = _attachment(id="26799", filename="notes.txt", media_type="text/plain", size=0)
        assert _push(c, [_change(row["id"], [empty])]).status_code == 200

        import app.services.support_sender as sender
        from src.repositories import issue_reports_repo

        monkeypatch.setattr(sender, "_post", lambda *a, **k: {"data_base64": ""})
        repo = issue_reports_repo()
        ref = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        assert sender.fetch_attachment(ref) is True

        stored = repo.get_attachment(row["id"], "26799")
        assert stored["stored_path"] and stored["fetch_error"] is None
        got = c.get(f"/api/issues/{row['id']}/attachments/26799", headers=_auth(tok))
        assert got.status_code == 200 and got.content == b""

    def test_a_nonempty_file_that_comes_back_empty_is_not_believed(
        self, state_backend, seeded_app_both, monkeypatch
    ):
        """The counterpart to the test above, and the reason it needs one:
        accepting every empty payload would store a real screenshot as a
        zero-byte file and mark it delivered, erasing it with nothing left to
        retry. The declared size is the only thing that separates the two."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        assert _push(c, [_change(row["id"], [_attachment()])]).status_code == 200

        import app.services.support_sender as sender
        from src.repositories import issue_reports_repo

        monkeypatch.setattr(sender, "_post", lambda *a, **k: {"data_base64": ""})
        repo = issue_reports_repo()
        ref = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        assert sender.fetch_attachment(ref) is False

        stored = repo.get_attachment(row["id"], "26793")
        assert stored["stored_path"] is None, "nothing may be recorded as delivered"
        assert stored["fetch_error"] is None, "and it stays retryable"

    def test_a_send_that_never_left_does_not_burn_the_backoff(
        self, state_backend, seeded_app_both, monkeypatch
    ):
        """Configuration went away between the queue's gate and this row.
        Counting it would push a backlog into the future, exponentially, for a
        typo the operator is in the middle of fixing."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        assert _push(c, [_change(row["id"], [_attachment()])]).status_code == 200

        import app.services.support_sender as sender
        from src.repositories import issue_reports_repo

        monkeypatch.setattr(sender, "_post", lambda *a, **k: sender.SendResult(attempted=False))

        repo = issue_reports_repo()
        ref = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        assert sender.fetch_attachment(ref) is False
        # Still due now: nothing was counted and nothing was stamped.
        again = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        assert again["attempts"] == 0
        assert repo.get_attachment(row["id"], "26793")["fetch_error"] is None

    def test_the_drain_stops_at_its_deadline_BETWEEN_files(
        self, state_backend, seeded_app_both, monkeypatch
    ):
        """Each fetch is a whole file against a 30 s timeout, so a batch
        entered just before the deadline would run minutes past it.

        **Between, not before.** One attempt is always allowed however little
        budget is left, because a retry interval short enough to make the
        budget smaller than the margin would otherwise strand every queued
        file for ever. So an expired deadline takes exactly one row and leaves
        the rest queued, rather than taking none."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        refs = [_attachment(id=str(26800 + n)) for n in range(3)]
        assert _push(c, [_change(row["id"], refs)]).status_code == 200

        import app.services.support_sender as sender

        monkeypatch.setattr(sender.support_config, "outbound_can_reach_tracker", lambda: True)
        calls = []
        monkeypatch.setattr(sender, "fetch_attachment", lambda r, **k: calls.append(r) or True)
        assert sender.fetch_pending_attachments(deadline=sender.time.monotonic() - 1) == 1
        assert len(calls) == 1


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _sender_in_pieces(data: bytes, step: int, second_piece=None):
    asked: list[int] = []

    def post(payload, *, op):
        offset = payload["offset"]
        asked.append(offset)
        piece = data[offset : offset + step]
        end = offset + len(piece)
        answer = {
            "ok": True,
            "size": len(data),
            "offset": offset,
            "next_offset": end if end < len(data) else None,
            "data_base64": _b64(piece),
        }
        if second_piece is not None and offset == step:
            answer = second_piece(answer)
        return answer

    return post, asked


@PG_ONLY
class TestChunkedFetch:
    STEP = 32

    def _queued(self, client, token, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        row = _file_report(client, token)
        assert _push(client, [_change(row["id"], [_attachment(size=len(PNG))])]).status_code == 200

        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()
        return row, repo, next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])

    def _left_on_disk(self, issue_id):
        from app.api.issues import attachment_dir

        directory = attachment_dir(issue_id)
        return sorted(p.name for p in directory.iterdir()) if directory.exists() else []

    def test_a_file_in_pieces_lands_whole(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        post, asked = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(sender, "_post", post)
        assert sender.fetch_attachment(ref) is True

        assert asked == list(range(0, len(PNG), self.STEP)) and len(asked) == 3
        assert self._left_on_disk(row["id"]) == ["26793"]
        got = c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok))
        assert got.status_code == 200 and got.content == PNG

    @pytest.mark.parametrize(
        "second_piece",
        [
            lambda a: {**a, "next_offset": a["next_offset"] + 1},
            lambda a: {**a, "data_base64": _b64(PNG)},
            lambda a: {k: v for k, v in a.items() if k != "next_offset"},
        ],
        ids=["gap-after-piece", "past-the-end", "whole-file-mid-way"],
    )
    def test_a_bad_piece_discards_the_file_and_backs_off(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch, second_piece
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        post, asked = _sender_in_pieces(PNG, self.STEP, second_piece)
        monkeypatch.setattr(sender, "_post", post)
        assert sender.fetch_attachment(ref) is False

        assert asked[:2] == [0, self.STEP]
        assert self._left_on_disk(row["id"]) == []
        stored = repo.get_attachment(row["id"], "26793")
        assert stored["stored_path"] is None and stored["fetch_error"] is None
        assert ref["id"] not in {p["id"] for p in repo.list_pending_attachments()}

    def test_a_permanent_refusal_mid_file_stamps_it(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        pieces, _ = _sender_in_pieces(PNG, self.STEP)
        refusal = sender.SendResult(permanent_error="400 invalid_payload from support intake")
        monkeypatch.setattr(
            sender, "_post", lambda payload, *, op: pieces(payload, op=op) if payload["offset"] == 0 else refusal
        )
        assert sender.fetch_attachment(ref) is False

        assert self._left_on_disk(row["id"]) == []
        assert repo.get_attachment(row["id"], "26793")["fetch_error"] == "400 invalid_payload from support intake"

    def test_a_fetch_cut_by_the_deadline_backs_off_without_stamping(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        post, asked = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(sender, "_post", post)
        assert sender.fetch_attachment(ref, deadline=sender.time.monotonic() - 1) is False

        assert asked == [0]
        assert self._left_on_disk(row["id"]) == []
        assert ref["id"] not in {p["id"] for p in repo.list_pending_attachments()}
        assert repo.get_attachment(row["id"], "26793")["fetch_error"] is None


    def test_the_first_file_of_a_drain_lands_whole_however_short_the_budget(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _repo, _ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        monkeypatch.setattr(sender.support_config, "outbound_can_reach_tracker", lambda: True)
        post, asked = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(sender, "_post", post)
        assert sender.fetch_pending_attachments(deadline=sender.time.monotonic() - 1) == 1

        assert len(asked) == 3
        assert self._left_on_disk(row["id"]) == ["26793"]

    def test_the_first_file_of_a_drain_still_stops_once_its_grace_runs_out(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _repo, _ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        monkeypatch.setattr(sender.support_config, "outbound_can_reach_tracker", lambda: True)
        monkeypatch.setattr(sender, "_FIRST_FILE_GRACE_SECONDS", 0.0)
        post, asked = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(sender, "_post", post)
        assert sender.fetch_pending_attachments(deadline=sender.time.monotonic() - 1) == 0

        assert asked == [0]
        assert self._left_on_disk(row["id"]) == []

    def test_an_empty_ref_answered_in_pieces_is_held_to_the_size_the_tracker_gives(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file_report(c, tok)
        empty = _attachment(id="26799", filename="notes.txt", media_type="text/plain", size=0)
        assert _push(c, [_change(row["id"], [empty])]).status_code == 200

        import app.services.support_sender as sender
        from src.repositories import issue_reports_repo

        answer = {"size": 1, "offset": 0, "next_offset": None, "data_base64": ""}
        monkeypatch.setattr(sender, "_post", lambda *a, **k: answer)
        repo = issue_reports_repo()
        ref = next(p for p in repo.list_pending_attachments() if p["issue_id"] == row["id"])
        assert sender.fetch_attachment(ref) is False
        assert repo.get_attachment(row["id"], "26799")["stored_path"] is None

    def _failed(self, repo, ref, times, *, file_fault=True):
        import app.services.support_sender as sender

        for _ in range(times):
            repo.record_failed_attachment_fetch(
                ref["id"],
                base_seconds=sender._BACKOFF_BASE_SECONDS,
                max_seconds=sender._BACKOFF_MAX_SECONDS,
                file_fault=file_fault,
            )

    def test_the_last_allowed_failure_gives_up_and_takes_the_file_out_of_the_queue(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch, caplog
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        self._failed(repo, ref, sender._FETCH_GIVE_UP_ATTEMPTS - 1)
        pieces, _ = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(
            sender,
            "_post",
            lambda payload, *, op: pieces(payload, op=op) if payload["offset"] == 0 else sender.SendResult(),
        )
        with caplog.at_level("INFO", logger=sender.__name__):
            assert sender.fetch_attachment(ref) is False

        stored = repo.get_attachment(row["id"], "26793")
        assert stored["fetch_error"] == sender._FETCH_GAVE_UP_ERROR and stored["stored_path"] is None
        make_attachments_due(row["id"])
        assert ref["id"] not in {p["id"] for p in repo.list_pending_attachments()}
        [gave_up] = [r for r in caplog.records if r.name == sender.__name__ and r.levelname == "ERROR"]
        assert ref["id"] in gave_up.getMessage()
        assert str(sender._FETCH_GIVE_UP_ATTEMPTS) in gave_up.getMessage()

    def test_a_tracker_that_answers_nothing_never_gives_a_file_up(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        def answers_nothing(payload, *, op):
            return sender.SendResult()

        bad_piece, _ = _sender_in_pieces(PNG, self.STEP, lambda a: {**a, "data_base64": _b64(PNG)})
        self._failed(repo, ref, sender._FETCH_GIVE_UP_ATTEMPTS + 3, file_fault=False)
        for post in (answers_nothing, bad_piece):
            monkeypatch.setattr(sender, "_post", post)
            assert sender.fetch_attachment(ref) is False
        self._failed(repo, ref, sender._FETCH_GIVE_UP_ATTEMPTS - 2)
        monkeypatch.setattr(sender, "_post", answers_nothing)
        assert sender.fetch_attachment(ref) is False

        assert repo.get_attachment(row["id"], "26793")["fetch_error"] is None
        make_attachments_due(row["id"])
        assert ref["id"] in {p["id"] for p in repo.list_pending_attachments()}

    def test_a_file_that_lands_on_its_last_allowed_attempt_is_stored(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        self._failed(repo, ref, sender._FETCH_GIVE_UP_ATTEMPTS - 1)
        post, _ = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(sender, "_post", post)
        assert sender.fetch_attachment(ref) is True

        stored = repo.get_attachment(row["id"], "26793")
        assert stored["fetch_error"] is None and stored["stored_path"]

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="the give-up stamp does not check that the file is still unstored",
    )
    def test_a_give_up_does_not_stamp_a_file_another_process_stored_meanwhile(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        self._failed(repo, ref, sender._FETCH_GIVE_UP_ATTEMPTS - 1)
        pieces, _ = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(
            sender,
            "_post",
            lambda payload, *, op: pieces(payload, op=op) if payload["offset"] == 0 else sender.SendResult(),
        )

        class _OtherProcessStoresBetweenTheTwoCommits:
            def __getattr__(self, name):
                return getattr(repo, name)

            def record_failed_attachment_fetch(self, *args, **kwargs):
                counts = repo.record_failed_attachment_fetch(*args, **kwargs)
                path = store_attachment_bytes(row["id"], "26793", PNG)
                assert repo.mark_attachment_stored(ref["id"], stored_path=path) is True
                return counts

        monkeypatch.setattr(sender, "_repo", _OtherProcessStoresBetweenTheTwoCommits)
        assert sender.fetch_attachment(ref) is False

        stored = repo.get_attachment(row["id"], "26793")
        assert stored["stored_path"]
        assert stored["fetch_error"] is None

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="a permanent refusal is stamped without checking that the file is still unstored",
    )
    def test_a_permanent_refusal_does_not_stamp_a_file_another_process_stored(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, api_read = self._queued(c, tok, tmp_path, monkeypatch)
        worker_read = next(p for p in repo.list_pending_attachments() if p["id"] == api_read["id"])

        import app.services.support_sender as sender

        post, _ = _sender_in_pieces(PNG, self.STEP)
        monkeypatch.setattr(sender, "_post", post)
        assert sender.fetch_attachment(api_read) is True

        refusal = sender.SendResult(permanent_error="404 unknown_issue from support intake")
        monkeypatch.setattr(sender, "_post", lambda payload, *, op: refusal)
        assert sender.fetch_attachment(worker_read) is False

        stored = repo.get_attachment(row["id"], "26793")
        assert stored["stored_path"]
        assert stored["fetch_error"] is None

    def test_repeated_failures_warn_from_the_threshold_and_never_log_the_bytes(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch, caplog
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, repo, ref = self._queued(c, tok, tmp_path, monkeypatch)

        import app.services.support_sender as sender

        self._failed(repo, ref, sender._FETCH_WARN_ATTEMPTS - 2)
        post, _ = _sender_in_pieces(PNG, self.STEP, lambda a: {**a, "data_base64": _b64(PNG)})
        monkeypatch.setattr(sender, "_post", post)

        with caplog.at_level("INFO", logger=sender.__name__):
            assert sender.fetch_attachment(ref) is False
            assert sender.fetch_attachment(ref) is False

        backing_off = [r for r in caplog.records if r.name == sender.__name__ and "backing off" in r.getMessage()]
        assert [r.levelname for r in backing_off] == ["INFO", "WARNING"]
        warned = backing_off[1].getMessage()
        assert ref["id"] in warned and str(sender._FETCH_WARN_ATTEMPTS) in warned
        assert _b64(PNG) not in caplog.text and _b64(PNG[: self.STEP]) not in caplog.text
        assert repo.get_attachment(row["id"], "26793")["fetch_error"] is None


class TestDrainPacing:
    """The deadline must bound the drain without preventing it."""

    def test_a_short_retry_interval_still_fetches_something(self, monkeypatch):
        """**A budget smaller than the safety margin used to strand every
        file.** The worker gives a tick `retry_interval * 0.6` and the drain
        leaves `_TIMEOUT_SECONDS` of room, so an interval of 50 s or less
        produced a budget below the margin: every tick broke before its first
        fetch and the queue never drained. One attempt is always allowed."""
        import app.services.support_sender as sender

        monkeypatch.setattr(sender.support_config, "outbound_can_reach_tracker", lambda: True)
        rows = [{"id": f"ica_{n}"} for n in range(3)]
        monkeypatch.setattr(sender, "_repo", lambda: type("R", (), {"list_pending_attachments": staticmethod(lambda **k: rows)})())
        calls = []
        monkeypatch.setattr(sender, "fetch_attachment", lambda r, **k: calls.append(r["id"]) or True)

        # 18 s of budget against a 30 s margin: the old test was true on entry.
        budget = sender.time.monotonic() + 18
        assert sender.fetch_pending_attachments(deadline=budget) == 1
        assert calls == ["ica_0"], "exactly one, and never zero"

    def test_a_drain_already_running_yields_rather_than_piling_up(self, monkeypatch):
        """Selecting does not claim, so two drains would fetch the same rows."""
        import app.services.support_sender as sender

        monkeypatch.setattr(sender.support_config, "outbound_can_reach_tracker", lambda: True)
        assert sender._ATTACHMENT_DRAIN_LOCK.acquire(blocking=False)
        try:
            assert sender.fetch_pending_attachments() == 0
        finally:
            sender._ATTACHMENT_DRAIN_LOCK.release()


class TestStoragePath:
    """The id is the tracker's, so it becomes a filename only after a check."""

    @pytest.mark.parametrize("bad", ["../../etc/passwd", "a/b", "..", "with space", ""])
    def test_an_unusable_id_never_reaches_the_path_builder(self, bad):
        from src.models.issue_reports import ATTACHMENT_ID_RE

        assert ATTACHMENT_ID_RE.match(bad) is None

    def test_bytes_are_published_atomically_and_leave_no_part_file(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))

        from app.api.issues import attachment_dir

        path = store_attachment_bytes("iss_abc", "26793", PNG)
        assert path == "issues/iss_abc/attachments/26793"
        target = attachment_dir("iss_abc")
        assert (target / "26793").read_bytes() == PNG
        assert [p.name for p in target.iterdir() if p.name.startswith(".")] == []

    def test_a_rewrite_replaces_the_file_rather_than_appending(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))

        from app.api.issues import attachment_dir

        store_attachment_bytes("iss_abc", "26793", b"old")
        store_attachment_bytes("iss_abc", "26793", PNG)
        assert (attachment_dir("iss_abc") / "26793").read_bytes() == PNG
