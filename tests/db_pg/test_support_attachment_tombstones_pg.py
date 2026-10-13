"""Removing a comment file: support's tombstone, and the uploader's own delete.

Two ways a file leaves a thread, and they meet in one column (``removed_at``):

* **Support removes it in the tracker.** The push names the id in
  ``removed_attachments`` (read from the ticket's changelog, never inferred
  from an id being absent). This instance unlinks the bytes and stamps the
  row, in BOTH tables — a file support sent in, and a file the reporter sent
  out — and only on the report the change is about.
* **The uploader deletes a file that never left.** Allowed only while
  ``external_attachment_id IS NULL``; once the tracker holds it the answer is
  "ask support", because deleting the local copy would not remove theirs.

Both keep the row. What this file pins is what each surface does with it:
the receiver, the fetch queue, the send queue, the serve routes and the
thread payload the page draws the placeholder from.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg._issue_helpers import auth as _auth
from tests.db_pg._issue_helpers import file_report as _file
from tests.db_pg._issue_helpers import repo as _repo

pytestmark = pytest.mark.pg_only

SECRET = "push-secret-for-tests-" + "x" * 16
T0 = "2026-09-10T12:00:00+00:00"
T1 = "2026-09-10T13:00:00+00:00"

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _store_bytes(issue_id: str, attachment_id: str, data: bytes) -> str:
    from app.api.issues import attachment_dir, attachment_rel_path, publish_bytes

    publish_bytes(attachment_dir(issue_id), attachment_id, data)
    return attachment_rel_path(issue_id, attachment_id)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", SECRET)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


def _ref(ext_id: str = "26793", **over) -> dict:
    return {"id": ext_id, "filename": "screenshot.png", "media_type": "image/png", "size": len(PNG), **over}


def _change(issue_id: str, *, comments=None, updated_at: str = T0, **over) -> dict:
    change = {
        "issue_id": issue_id,
        "issue_key": "SUP-7",
        "status": "open",
        "category": None,
        "updated_at": updated_at,
        "comments": comments or [],
    }
    change.update(over)
    return change


def _support_comment(ext_ids=("26793",), comment_id: str = "10234") -> dict:
    return {
        "id": comment_id,
        "body": "".join(f"![screenshot.png](/api/issues/x/attachments/{i}) " for i in ext_ids),
        "author_kind": "admin",
        "author_display_name": "Support Person",
        "created_at": T0,
        "attachments": [_ref(i) for i in ext_ids],
    }


def _push(client, changes: list[dict]):
    return client.post("/api/support/changes", json={"contract_version": 1, "changes": changes}, headers=_auth(SECRET))


def _rows(table: str, **where) -> list[dict]:
    from src.db_pg import get_engine

    clause = " AND ".join(f"{k} = :{k}" for k in where) or "TRUE"
    with get_engine().connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(f"SELECT * FROM {table} WHERE {clause}"), where).mappings()]


def _inbound(client, token, *, fetched: bool = True, ext_ids=("26793",)) -> dict:
    """A report with one synced support comment naming ``ext_ids``, fetched."""
    row = _file(client, token)
    assert _push(client, [_change(row["id"], comments=[_support_comment(ext_ids)])]).status_code == 200
    if fetched:
        repo = _repo()
        for ref in repo.list_pending_attachments(limit=100):
            if ref["issue_id"] == row["id"]:
                path = _store_bytes(row["id"], ref["external_attachment_id"], PNG)
                assert repo.mark_attachment_stored(ref["id"], stored_path=path) is True
    return row


def _remove(client, issue_id: str, ids, *, updated_at: str = T1):
    return _push(client, [_change(issue_id, updated_at=updated_at, removed_attachments=list(ids))])


def _comment(client, token, issue_id, *, expect: int = 1) -> dict:
    r = client.post(
        f"/api/issues/{issue_id}/comments",
        json={"body": "here is what I see", "attachment_count": expect},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, token, issue_id, comment_id) -> dict:
    r = client.post(
        f"/api/issues/{issue_id}/comments/{comment_id}/uploads?filename=console.png&media_type=image/png",
        content=PNG,
        headers={**_auth(token), "Content-Type": "application/octet-stream"},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _outbound(client, token, *, sent_as: str | None = None) -> tuple[dict, dict, dict]:
    """A report the reporter commented on with one file; optionally 'sent'."""
    row = _file(client, token)
    comment = _comment(client, token, row["id"])
    up = _upload(client, token, row["id"], comment["id"])
    if sent_as:
        assert _repo().mark_upload_external(up["id"], external_attachment_id=sent_as)
    return row, comment, up


def _upload_path(issue_id: str, upload_id: str):
    from app.api.issues import upload_dir

    return upload_dir(issue_id) / upload_id


def _attachment_path(issue_id: str, ext_id: str):
    from app.api.issues import attachment_dir

    return attachment_dir(issue_id) / ext_id


def _thread(client, token, issue_id) -> list[dict]:
    r = client.get(f"/api/issues/{issue_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["comments"]


# ---------------------------------------------------------------------------
# The receiver
# ---------------------------------------------------------------------------


class TestTheReceiverAcceptsTheKey:
    @pytest.mark.parametrize("value", [None, []])
    def test_absent_or_empty_means_none(self, state_backend, seeded_app_both, value):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        change = _change(row["id"], updated_at=T1)
        if value is not None:
            change["removed_attachments"] = value
        r = _push(c, [change])
        assert r.status_code == 200, r.text
        assert r.json()["attachments_removed"] == 0
        assert c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok)).status_code == 200

    @pytest.mark.parametrize(
        "value",
        [
            "26793",  # not a list
            [26793],  # an integer, not the string the contract names
            ["abc"],
            ["26-93"],  # the inbound grammar is wider; this key is digits only
            [""],
            [" 26793"],
            ["1" * 129],
            [None],
            ["1"] * 501,
        ],
    )
    def test_a_malformed_value_refuses_the_batch(self, state_backend, seeded_app_both, value):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        r = _push(c, [_change(row["id"], updated_at=T1, removed_attachments=value)])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload", r.text
        # Validated whole, before any write: the file is still there.
        assert c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok)).status_code == 200

    def test_the_bounds_themselves_are_accepted(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        ids = ["1" * 128] + [str(n) for n in range(499)]
        assert _remove(c, row["id"], ids).status_code == 200

    def test_unknown_ids_are_a_no_op_never_a_refusal(self, state_backend, seeded_app_both):
        """Refusing one would 400 every change in the push, and the sender
        re-pushes a 400 for ever."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        r = _remove(c, row["id"], ["999999"])
        assert r.status_code == 200 and r.json()["attachments_removed"] == 0
        assert c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok)).status_code == 200

    def test_the_count_reaches_the_audit_row(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        assert _remove(c, row["id"], ["26793"]).json()["attachments_removed"] == 1
        audits = [
            r
            for r in _rows("audit_log", action="issue.external_changes_applied")
            if (r["params"] or {}).get("attachments_removed") == 1
        ]
        assert audits, "the tombstone count is on the push's audit row"


# ---------------------------------------------------------------------------
# Inbound: a file support sent, removed by support
# ---------------------------------------------------------------------------


class TestAnInboundFileIsTombstoned:
    def test_the_bytes_go_the_row_stays_and_the_route_404s(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        assert _attachment_path(row["id"], "26793").is_file()

        assert _remove(c, row["id"], ["26793"]).json()["attachments_removed"] == 1

        assert not _attachment_path(row["id"], "26793").exists()
        [held] = _rows("issue_comment_attachments", issue_id=row["id"])
        assert held["removed_at"] is not None
        assert c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok)).status_code == 404

    def test_the_thread_names_the_removed_file_on_its_comment(self, state_backend, seeded_app_both):
        """What the page draws "Removed by support" from: the comment body
        still carries the minted URL, so the page needs the id to match it
        and the filename to say what it was."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok, ext_ids=("26793", "26794"))
        _remove(c, row["id"], ["26793"])

        [comment] = _thread(c, tok, row["id"])
        assert comment["removed_attachments"] == [{"id": "26793", "filename": "screenshot.png"}]

    def test_the_list_is_thread_wide(self, state_backend, seeded_app_both):
        """A body may draw a file whose row is on ANOTHER comment (an agent
        quoting their own earlier screenshot); the page matches on the URL,
        so every comment carries the thread's removals."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        quoting = {
            **_support_comment(()),
            "id": "10235",
            "body": f"As before: ![s](/api/issues/{row['id']}/attachments/26793)",
        }
        assert _push(c, [_change(row["id"], comments=[quoting], updated_at=T1)]).status_code == 200
        _remove(c, row["id"], ["26793"], updated_at="2026-09-10T14:00:00+00:00")

        assert [cm["removed_attachments"] for cm in _thread(c, tok, row["id"])] == [
            [{"id": "26793", "filename": "screenshot.png"}]
        ] * 2

    def test_a_thread_with_nothing_removed_carries_an_empty_list(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        assert [cm["removed_attachments"] for cm in _thread(c, tok, row["id"])] == [[]]

    def test_only_the_changes_own_issue_is_touched(self, state_backend, seeded_app_both):
        """The id is the tracker's, and the push is about ONE ticket. A second
        report holding a file with the same id is a different file."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        mine = _inbound(c, tok)
        other = _inbound(c, tok)

        _remove(c, mine["id"], ["26793"])

        assert c.get(f"/api/issues/{mine['id']}/attachments/26793", headers=_auth(tok)).status_code == 404
        assert c.get(f"/api/issues/{other['id']}/attachments/26793", headers=_auth(tok)).status_code == 200
        assert _attachment_path(other["id"], "26793").is_file()

    def test_repeating_it_is_a_no_op(self, state_backend, seeded_app_both):
        """Intake sends the same ids on every push of that ticket, for ever."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        first = _remove(c, row["id"], ["26793"])
        [held] = _rows("issue_comment_attachments", issue_id=row["id"])

        again = _remove(c, row["id"], ["26793"], updated_at="2026-09-10T14:00:00+00:00")

        assert first.json()["attachments_removed"] == 1
        assert again.status_code == 200 and again.json()["attachments_removed"] == 0
        [still] = _rows("issue_comment_attachments", issue_id=row["id"])
        assert still["removed_at"] == held["removed_at"], "the first removal's time is kept"

    def test_bytes_a_failed_unlink_left_behind_go_on_the_next_push(self, state_backend, seeded_app_both):
        """The row is stamped once; the unlink is retried by every repeat, so
        a filesystem blip (or a crash after the commit) heals on the next
        push instead of leaving the bytes for good."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        _remove(c, row["id"], ["26793"])
        leftover = _attachment_path(row["id"], "26793")
        leftover.write_bytes(PNG)  # as if that unlink had failed

        again = _remove(c, row["id"], ["26793"], updated_at="2026-09-10T14:00:00+00:00")

        assert again.json()["attachments_removed"] == 0
        assert not leftover.exists()

    def test_a_stale_snapshot_still_removes(self, state_backend, seeded_app_both):
        """A removal is monotonic: the tracker never un-deletes an id, so
        there is no ordering to protect. Fencing it behind
        ``external_updated_at`` would only let a delayed push carry a
        removal that then never lands."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok)
        assert _push(c, [_change(row["id"], updated_at=T1)]).json()["applied"] == 1

        r = _remove(c, row["id"], ["26793"], updated_at=T0)

        assert r.json()["stale"] == 1 and r.json()["attachments_removed"] == 1
        assert c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok)).status_code == 404

    def test_a_ref_and_its_removal_in_one_change_land_removed(self, state_backend, seeded_app_both):
        """The comment arrives and the file was already deleted: the ref is
        written, then the removal applies to it, so nothing ever fetches it."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        r = _push(c, [_change(row["id"], comments=[_support_comment()], removed_attachments=["26793"])])
        assert r.json()["attachments_added"] == 1 and r.json()["attachments_removed"] == 1
        assert [p for p in _repo().list_pending_attachments(limit=100) if p["issue_id"] == row["id"]] == []


class TestAnUnfetchedFileLeavesTheQueue:
    def test_it_is_never_asked_for(self, state_backend, seeded_app_both):
        """``attachment_get`` would answer ``unknown_issue`` for it, which the
        fetch stamps and intake alerts on, reading like an enumeration."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok, fetched=False)
        assert [p for p in _repo().list_pending_attachments(limit=100) if p["issue_id"] == row["id"]]

        _remove(c, row["id"], ["26793"])

        assert [p for p in _repo().list_pending_attachments(limit=100) if p["issue_id"] == row["id"]] == []
        [held] = _rows("issue_comment_attachments", issue_id=row["id"])
        assert held["removed_at"] is not None and held["fetch_error"] is None

    def test_a_fetch_already_in_flight_does_not_resurrect_it(self, state_backend, seeded_app_both, monkeypatch):
        """The queue read happened before the tombstone and the bytes came
        back after it. Recording them would serve a file support removed."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _inbound(c, tok, fetched=False)
        [pending] = [p for p in _repo().list_pending_attachments(limit=100) if p["issue_id"] == row["id"]]
        _remove(c, row["id"], ["26793"])

        import app.services.support_sender as sender

        monkeypatch.setattr(
            sender, "_post", lambda *_a, **_kw: {"ok": True, "data_base64": base64.b64encode(PNG).decode()}
        )
        assert sender._fetch_attachment(pending) is False

        assert not _attachment_path(row["id"], "26793").exists(), "the bytes that raced in are unlinked"
        [held] = _rows("issue_comment_attachments", issue_id=row["id"])
        assert held["stored_path"] is None and held["removed_at"] is not None
        assert c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok)).status_code == 404


# ---------------------------------------------------------------------------
# Outbound: a file the reporter sent, removed by support
# ---------------------------------------------------------------------------


class TestASentUploadIsTombstoned:
    def test_the_bytes_go_the_row_stays_and_the_route_404s(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _comment_row, up = _outbound(c, tok, sent_as="26880")
        assert _upload_path(row["id"], up["id"]).is_file()

        assert _remove(c, row["id"], ["26880"]).json()["attachments_removed"] == 1

        assert not _upload_path(row["id"], up["id"]).exists()
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["removed_at"] is not None and held["external_attachment_id"] == "26880"
        assert c.get(f"/api/issues/{row['id']}/uploads/{up['id']}", headers=_auth(tok)).status_code == 404

    def test_the_strip_still_lists_it_as_removed(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok, sent_as="26880")
        _remove(c, row["id"], ["26880"])

        [comment] = _thread(c, tok, row["id"])
        [listed] = comment["uploads"]
        assert listed["id"] == up["id"] and listed["filename"] == "console.png"
        assert listed["removed"] is True and listed["deletable"] is False

    def test_a_removal_that_arrives_before_the_id_is_recorded_still_applies(self, state_backend, seeded_app_both):
        """The file reached the tracker and support removed it while this
        instance was still waiting for the upload's answer: the push matched
        nothing then, and recording the id must apply it."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        assert _remove(c, row["id"], ["26880"]).json()["attachments_removed"] == 0

        assert _repo().mark_upload_external(up["id"], external_attachment_id="26880") is True

        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["removed_at"] is not None and held["external_attachment_id"] == "26880"
        assert not _upload_path(row["id"], up["id"]).exists()
        assert c.get(f"/api/issues/{row['id']}/uploads/{up['id']}", headers=_auth(tok)).status_code == 404

    def test_a_removal_committed_while_the_id_is_being_recorded_still_applies(self, state_backend, seeded_app_both):
        """Both transaction orders, deterministically: the push holds the
        report's lock (as `apply_external_change` does) with its upload scan
        already done, and `mark_upload_external` must wait for it and then
        read the committed removal, not a snapshot from before it."""
        _pg_only(state_backend)
        import threading

        from src.db_pg import get_engine

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        push = get_engine().connect()
        tx = push.begin()
        push.execute(
            sa.text("UPDATE issue_reports SET removed_attachment_ids = ARRAY['26880'] WHERE id = :id"),
            {"id": row["id"]},
        )
        # The push's scan runs now, while the upload still has no id: a miss.
        assert (
            push.execute(
                sa.text(
                    "SELECT count(*) FROM issue_comment_uploads WHERE id = :id AND external_attachment_id = '26880'"
                ),
                {"id": up["id"]},
            ).scalar()
            == 0
        )
        recorder = threading.Thread(
            target=lambda: _repo().mark_upload_external(up["id"], external_attachment_id="26880")
        )
        recorder.start()
        recorder.join(timeout=1.0)
        assert recorder.is_alive(), "the recorder waits on the report's lock"
        tx.commit()
        push.close()
        recorder.join(timeout=10)
        assert not recorder.is_alive()

        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["removed_at"] is not None, "it read the committed removal"
        assert not _upload_path(row["id"], up["id"]).exists()

    def test_a_push_from_another_ticket_removes_nothing(self, state_backend, seeded_app_both):
        """After an unlink and a refile, a late push from the old ticket names
        the old ticket's ids; they are not this ticket's."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok, sent_as="26880")
        assert _push(c, [_change(row["id"])]).status_code == 200  # the report now points at SUP-7

        r = _push(c, [_change(row["id"], issue_key="SUP-OLD", updated_at=T1, removed_attachments=["26880"])])

        assert r.json()["attachments_removed"] == 0
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["removed_at"] is None
        [report] = _rows("issue_reports", id=row["id"])
        assert report["removed_attachment_ids"] is None

    def test_unlinking_forgets_the_old_tickets_removals(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        _remove(c, row["id"], ["26880"])
        _repo().clear_external_link(row["id"])
        [report] = _rows("issue_reports", id=row["id"])
        assert report["removed_attachment_ids"] is None

    def test_the_remembered_ids_only_grow(self, state_backend, seeded_app_both):
        """A stale push carries a subset of the history; it must not make the
        report forget a newer removal."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        _remove(c, row["id"], ["1", "2"], updated_at="2026-09-10T14:00:00+00:00")
        _remove(c, row["id"], ["1"], updated_at=T1)
        [report] = _rows("issue_reports", id=row["id"])
        assert sorted(report["removed_attachment_ids"]) == ["1", "2"]

    def test_an_unsent_upload_is_out_of_a_tombstones_reach(self, state_backend, seeded_app_both):
        """A tombstone names a TRACKER id, and a file the tracker never got
        has none."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _remove(c, row["id"], ["26880"])
        assert c.get(f"/api/issues/{row['id']}/uploads/{up['id']}", headers=_auth(tok)).status_code == 200


# ---------------------------------------------------------------------------
# The uploader's own delete
# ---------------------------------------------------------------------------


def _delete(client, token, issue_id, upload_id, **headers):
    return client.delete(f"/api/issues/{issue_id}/uploads/{upload_id}", headers={**_auth(token), **headers})


@pytest.fixture
def no_send(monkeypatch):
    """The upload route schedules a send; keep it off the wire, so the file
    stays unsent unless a test says otherwise. Records what was scheduled."""
    import app.services.support_sender as sender

    scheduled: list[str] = []
    monkeypatch.setattr(sender, "deliver_comment_after_upload", lambda cid, *_a, **_kw: scheduled.append(cid) or False)
    return scheduled


class TestTheUploaderMayDeleteAnUnsentFile:
    def test_it_is_deleted(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)

        r = _delete(c, tok, row["id"], up["id"])

        assert r.status_code == 204, r.text
        assert not _upload_path(row["id"], up["id"]).exists()
        assert c.get(f"/api/issues/{row['id']}/uploads/{up['id']}", headers=_auth(tok)).status_code == 404
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["removed_at"] is not None and held["external_attachment_id"] is None

    def test_the_thread_no_longer_lists_it(self, state_backend, seeded_app_both, no_send):
        """The person who wrote it removed it; there is nothing to tell them."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _delete(c, tok, row["id"], up["id"])
        assert [cm["uploads"] for cm in _thread(c, tok, row["id"])] == [[]]

    def test_it_leaves_the_send_queue(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _repo().mark_external_filed(row["id"], external_key="SUP-7")
        assert up["id"] in [u["id"] for u in _repo().list_pending_uploads(limit=100)]

        _delete(c, tok, row["id"], up["id"])

        assert up["id"] not in [u["id"] for u in _repo().list_pending_uploads(limit=100)]
        assert [u["id"] for u in _repo().list_comment_uploads(up["comment_id"])] == []

    def test_the_thread_marks_it_deletable_for_its_uploader_only(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        assert up["deletable"] is True, "the upload's own 201 says so, for the chip it paints"
        [mine] = _thread(c, tok, row["id"])
        assert mine["uploads"][0]["deletable"] is True
        [as_admin] = _thread(c, seeded_app_both["admin_token"], row["id"])
        assert as_admin["uploads"][0]["deletable"] is False

    def test_it_retries_the_comment_it_may_have_been_holding(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, comment, up = _outbound(c, tok)
        no_send.clear()
        _delete(c, tok, row["id"], up["id"])
        assert no_send == [comment["id"]]

    def test_a_deleted_file_frees_its_slot(self, state_backend, seeded_app_both, no_send):
        """The per-comment cap counts live files; picking the right one after
        deleting the wrong one must not be refused as a sixth."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        comment = _comment(c, tok, row["id"], expect=5)
        ups = [_upload(c, tok, row["id"], comment["id"]) for _ in range(5)]
        assert _delete(c, tok, row["id"], ups[0]["id"]).status_code == 204
        _upload(c, tok, row["id"], comment["id"])  # asserts 201

    def test_it_is_audited(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _delete(c, tok, row["id"], up["id"])
        [audit] = _rows("audit_log", action="issue.comment_upload_delete")
        assert audit["resource"] == row["id"]
        assert audit["params"]["upload_id"] == up["id"]


class TestWhatTheUploaderMayNotDelete:
    def test_a_sent_file_is_refused_with_the_way_forward(self, state_backend, seeded_app_both, no_send):
        """The tracker holds its own copy; deleting ours would remove nothing
        support can see and leave the reporter believing it was gone."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok, sent_as="26880")

        r = _delete(c, tok, row["id"], up["id"])

        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "already_sent"
        assert "support" in r.json()["detail"]["hint"].lower()
        assert _upload_path(row["id"], up["id"]).is_file()

    def test_a_file_whose_send_was_attempted_is_refused(self, state_backend, seeded_app_both, no_send):
        """A send that timed out leaves the id NULL, yet the tracker may have
        stored the file. "Removed for good" would then be false."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _repo().record_failed_upload_send(up["id"], base_seconds=1, max_seconds=1)

        r = _delete(c, tok, row["id"], up["id"])

        assert r.status_code == 409 and r.json()["detail"]["error"] == "already_sent", r.text
        assert _upload_path(row["id"], up["id"]).is_file()
        [listed] = _thread(c, tok, row["id"])[0]["uploads"]
        assert listed["sent"] is True and listed["deletable"] is False

    def test_someone_elses_file_is_not_found(self, state_backend, seeded_app_both, no_send):
        """An admin can read the thread, and still may not delete the
        reporter's file: it is theirs, not the admin's."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        assert _delete(c, seeded_app_both["admin_token"], row["id"], up["id"]).status_code == 404
        assert _upload_path(row["id"], up["id"]).is_file()

    def test_another_reports_file_is_not_reachable_by_id(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        other = _file(c, tok)
        assert _delete(c, tok, other["id"], up["id"]).status_code == 404
        assert _upload_path(row["id"], up["id"]).is_file()

    @pytest.mark.parametrize("upload_id", ["0" * 32, "a.b", ".hidden"])
    def test_an_unknown_id_is_not_found(self, state_backend, seeded_app_both, no_send, upload_id):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, _up = _outbound(c, tok)
        assert _delete(c, tok, row["id"], upload_id).status_code == 404

    def test_a_failed_unlink_is_finished_by_repeating_the_delete(
        self, state_backend, seeded_app_both, no_send, monkeypatch
    ):
        """The row is committed as removed before the unlink (a rollback
        cannot undo an unlink), so a failed unlink leaves bytes nothing
        serves; no later event names the file, so repeating the delete is
        the retry."""
        _pg_only(state_backend)
        from pathlib import Path

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        target = _upload_path(row["id"], up["id"])
        real_unlink = Path.unlink

        def _refuse(self, *a, **kw):
            if self == target:
                raise PermissionError("read-only for this test")
            return real_unlink(self, *a, **kw)

        monkeypatch.setattr(Path, "unlink", _refuse)
        r = _delete(c, tok, row["id"], up["id"])
        monkeypatch.setattr(Path, "unlink", real_unlink)

        assert r.status_code == 503 and r.json()["detail"]["error"] == "delete_failed", r.text
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["removed_at"] is not None and target.is_file()
        assert c.get(f"/api/issues/{row['id']}/uploads/{up['id']}", headers=_auth(tok)).status_code == 404

        no_send.clear()
        assert _delete(c, tok, row["id"], up["id"]).status_code == 204, "the retry finishes it"
        assert not target.exists()
        assert no_send == [up["comment_id"]], "and does what a first delete does"
        # The handler's own row (the failed attempt got the middleware's).
        assert [
            r for r in _rows("audit_log", action="issue.comment_upload_delete") if (r["params"] or {}).get("upload_id")
        ]
        assert _delete(c, tok, row["id"], up["id"]).status_code == 404

    def test_a_second_delete_is_not_found(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        assert _delete(c, tok, row["id"], up["id"]).status_code == 204
        assert _delete(c, tok, row["id"], up["id"]).status_code == 404

    def test_a_file_on_its_way_to_support_is_refused(self, state_backend, seeded_app_both, no_send):
        """The send holds the file's claim while its bytes are on the wire.
        Deleting under it would leave the reporter believing a file was gone
        that support is about to receive."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        with _repo().claim_upload_send(up["id"]) as won:
            assert won
            r = _delete(c, tok, row["id"], up["id"])
        assert r.status_code == 409 and r.json()["detail"]["error"] == "upload_in_flight", r.text
        assert _upload_path(row["id"], up["id"]).is_file()

    def test_a_crashed_send_still_refuses(self, state_backend, seeded_app_both, no_send):
        """A send that died after its request went out leaves attempts at 0,
        no tracker id and (once lapsed) no claim; ``send_attempted_at``,
        stamped before the request, is what still refuses the delete."""
        _pg_only(state_backend)
        from src.db_pg import get_engine

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        with get_engine().begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE issue_comment_uploads SET send_attempted_at = current_timestamp, "
                    "send_claimed_until = current_timestamp - interval '1 second' WHERE id = :id"
                ),
                {"id": up["id"]},
            )
        r = _delete(c, tok, row["id"], up["id"])
        assert r.status_code == 409 and r.json()["detail"]["error"] == "already_sent", r.text
        assert _upload_path(row["id"], up["id"]).is_file()

    def test_a_cross_site_request_is_refused(self, state_backend, seeded_app_both, no_send):
        """DELETE is not a method a form can send, so a cross-site page must
        use fetch — which preflights, and the Origin gate refuses."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        c.cookies.set("access_token", tok)
        try:
            r = c.delete(
                f"/api/issues/{row['id']}/uploads/{up['id']}",
                headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
            )
        finally:
            c.cookies.clear()
        assert r.status_code == 403, r.text
        assert _upload_path(row["id"], up["id"]).is_file()


class TestTheSendClaim:
    def test_a_send_that_raises_releases_its_claim_but_records_the_attempt(
        self, state_backend, seeded_app_both, configured, no_send, monkeypatch
    ):
        """The claim is only the exclusion; whether the file may have crossed
        is recorded before the request, so an exception after it cannot make
        the file deletable again."""
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _repo().mark_external_filed(row["id"], external_key="SUP-7")
        [queued] = [u for u in _repo().list_pending_uploads(limit=100) if u["id"] == up["id"]]

        def _lost(_upload):
            raise RuntimeError("the answer was lost")

        monkeypatch.setattr(sender, "post_comment_attachment", _lost)
        with pytest.raises(RuntimeError):
            sender._send_upload(queued, _repo())

        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["send_claimed_until"] is None and held["send_attempted_at"] is not None
        r = _delete(c, tok, row["id"], up["id"])
        assert r.status_code == 409 and r.json()["detail"]["error"] == "already_sent", r.text

    def test_a_send_that_finishes_releases_its_claim(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, _cm, up = _outbound(c, tok)
        with _repo().claim_upload_send(up["id"]) as won:
            assert won
            with _repo().claim_upload_send(up["id"]) as second:
                assert second is False, "one holder at a time"
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["send_claimed_until"] is None

    def test_an_expired_holder_does_not_release_its_successors_claim(self, state_backend, seeded_app_both, no_send):
        """A outlives its lease, B reclaims the row, then A finishes: A's
        release must leave B's claim standing."""
        _pg_only(state_backend)
        from src.db_pg import get_engine

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, _cm, up = _outbound(c, tok)
        expire = sa.text(
            "UPDATE issue_comment_uploads SET send_claimed_until = current_timestamp - interval '1 second' "
            "WHERE id = :id"
        )
        with _repo().claim_upload_send(up["id"]) as a:
            assert a
            with get_engine().begin() as conn:
                conn.execute(expire, {"id": up["id"]})
            b_cm = _repo().claim_upload_send(up["id"])
            assert b_cm.__enter__() is True
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["send_claimed_until"] is not None, "B still holds it"
        b_cm.__exit__(None, None, None)
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["send_claimed_until"] is None

    def test_the_delivery_claim_is_owner_guarded_too(self, state_backend, seeded_app_both, no_send):
        _pg_only(state_backend)
        from src.db_pg import get_engine

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, comment, _up = _outbound(c, tok)
        with _repo().claim_comment_delivery(comment["id"]) as a:
            assert a
            with get_engine().begin() as conn:
                conn.execute(
                    sa.text(
                        "UPDATE issue_comments SET delivery_claimed_until = current_timestamp - interval '1 second' "
                        "WHERE id = :id"
                    ),
                    {"id": comment["id"]},
                )
            b_cm = _repo().claim_comment_delivery(comment["id"])
            assert b_cm.__enter__() is True
        [held] = _rows("issue_comments", id=comment["id"])
        assert held["delivery_claimed_until"] is not None
        b_cm.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# The sender, against a removed file
# ---------------------------------------------------------------------------


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())


class TestTheSenderRespectsARemoval:
    def test_a_file_deleted_after_the_queue_read_is_not_sent(
        self, state_backend, seeded_app_both, configured, no_send, monkeypatch
    ):
        """The drain read the row, then the uploader deleted it. The send
        re-reads under the file's claim and stops."""
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _repo().mark_external_filed(row["id"], external_key="SUP-7")
        [queued] = [u for u in _repo().list_pending_uploads(limit=100) if u["id"] == up["id"]]
        assert _delete(c, tok, row["id"], up["id"]).status_code == 204

        sent: list[str] = []
        monkeypatch.setattr(sender, "post_comment_attachment", lambda u: sent.append(u["id"]) or sender.SendResult())
        result, _attempts = sender._send_upload(queued, _repo())

        assert sent == [] and result.ok is False
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["external_error"] is None and held["attempts"] == 0

    def test_a_file_already_sent_by_a_concurrent_drain_is_not_sent_twice(
        self, state_backend, seeded_app_both, configured, no_send, monkeypatch
    ):
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok)
        _repo().mark_external_filed(row["id"], external_key="SUP-7")
        [queued] = [u for u in _repo().list_pending_uploads(limit=100) if u["id"] == up["id"]]
        _repo().mark_upload_external(up["id"], external_attachment_id="26880")

        sent: list[str] = []
        monkeypatch.setattr(sender, "post_comment_attachment", lambda u: sent.append(u["id"]) or sender.SendResult())
        result, _attempts = sender._send_upload(queued, _repo())

        assert sent == []
        assert result.ok and result.external_id == "26880", "the comment still names what the tracker holds"

    def test_a_support_removed_file_is_not_named_on_its_comment(
        self, state_backend, seeded_app_both, configured, no_send, monkeypatch
    ):
        """Sent, then removed by support before the comment went: naming it
        would draw a file the ticket no longer holds."""
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, comment, up = _outbound(c, tok, sent_as="26880")
        _repo().mark_external_filed(row["id"], external_key="SUP-7")
        _remove(c, row["id"], ["26880"])

        named: list[list[str]] = []
        monkeypatch.setattr(
            sender,
            "post_comment",
            lambda cm, attachment_ids=(), link_lines=(): named.append(list(attachment_ids)) or sender.SendResult(external_id="120388"),
        )
        assert sender.deliver_comment(_repo().get_comment(comment["id"])) is True
        assert named == [[]]
        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["external_error"] is None, "a removed file is not also stamped as left out"

    def test_unlinking_the_report_does_not_re_arm_a_removed_file(self, state_backend, seeded_app_both, no_send):
        """The re-arm clears tracker ids so a re-filed comment re-sends its
        files. A removed file has no bytes to re-send, and clearing its id
        would make support's removal look like the reporter's."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, _cm, up = _outbound(c, tok, sent_as="26880")
        _repo().mark_external_filed(row["id"], external_key="SUP-7")
        _remove(c, row["id"], ["26880"])

        _repo().clear_external_link(row["id"])

        [held] = _rows("issue_comment_uploads", id=up["id"])
        assert held["external_attachment_id"] == "26880" and held["removed_at"] is not None
