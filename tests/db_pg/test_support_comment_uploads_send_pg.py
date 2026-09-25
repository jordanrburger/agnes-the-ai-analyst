"""Step 3: a reporter's files reach the ticket, and the comment names them.

Step 2 left files on this instance that support never learns of. This is the
sender, and its whole difficulty is ORDER:

1. every file first, one ``op: "comment_attachment"`` each, recording the
   tracker's numeric id in ``external_attachment_id``;
2. THEN the comment, carrying those ids in ``attachment_ids``.

Getting it backwards is silent loss on the far side, because the receiver
draws the pictures AT COMMENT WRITE TIME and nothing re-reads a comment
afterwards: a comment sent before its files names nothing, and a file sent
after its comment sits in the ticket's attachment panel with nothing in the
conversation pointing at it.

The HTTP layer (``post_comment_attachment`` / ``post_comment``) is stubbed
throughout; what is under test is the layer that reads rows, orders the
sends and records what each one meant.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg._issue_helpers import auth as _auth
from tests.db_pg._issue_helpers import file_report as _file
from tests.db_pg._issue_helpers import repo as _repo

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


@pytest.fixture
def configured(monkeypatch, tmp_path):
    """Configured, with the real wire severed — see test_support_delivery_pg."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    import app.services.support_sender as sender

    def _no_wire(*_a, **_kw):
        raise AssertionError("a test reached the real HTTP layer")

    monkeypatch.setattr(sender, "_post", _no_wire)


class _Wire:
    """Both HTTP calls, stubbed, recording the order they happened in."""

    def __init__(self, monkeypatch):
        import app.services.support_sender as sender

        self.sender = sender
        self.order: list[tuple[str, str]] = []
        self.comment_ids: list[list[str]] = []
        #: upload id -> the SendResult that file's send returns, else a fresh id.
        self.file_results: dict[str, object] = {}
        self.comment_result = None
        self._next = 26872

        def _file(row):
            return sender.SendResult(external_id="SUP-7")

        def _attachment(upload):
            self.order.append(("file", str(upload["id"])))
            if str(upload["id"]) in self.file_results:
                return self.file_results[str(upload["id"])]
            self._next += 1
            return sender.SendResult(external_id=str(self._next))

        def _comment(comment, attachment_ids=()):
            self.order.append(("comment", str(comment["id"])))
            self.comment_ids.append(list(attachment_ids))
            return self.comment_result or sender.SendResult(external_id="120388")

        monkeypatch.setattr(sender, "post_file", _file)
        monkeypatch.setattr(sender, "post_comment_attachment", _attachment)
        monkeypatch.setattr(sender, "post_comment", _comment)

    def files(self) -> list[str]:
        return [ref for kind, ref in self.order if kind == "file"]

    def comments(self) -> list[str]:
        return [ref for kind, ref in self.order if kind == "comment"]


def _filed(client, token) -> dict:
    row = _file(client, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    return row


def _comment(client, token, issue_id, *, expect: int, body: str = "here is what I see") -> dict:
    r = client.post(
        f"/api/issues/{issue_id}/comments",
        json={"body": body, "attachment_count": expect},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, token, issue_id, comment_id, *, name="console.png", media="image/png") -> dict:
    r = client.post(
        f"/api/issues/{issue_id}/comments/{comment_id}/uploads?filename={name}&media_type={media}",
        content=PNG,
        headers={**_auth(token), "Content-Type": "application/octet-stream"},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _uploads(comment_id: str) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text("SELECT * FROM issue_comment_uploads WHERE comment_id = :id ORDER BY created_at, id"),
                {"id": comment_id},
            ).mappings()
        ]


def _comment_row(comment_id: str) -> dict:
    return _repo().get_comment(comment_id)


def _make_uploads_due() -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_comment_uploads SET next_attempt_at = current_timestamp"))
        conn.execute(sa.text("UPDATE issue_comments SET next_attempt_at = current_timestamp"))


def _staged(client, token, *, files: int = 2):
    """A filed report and a comment announcing ``files`` uploads, all landed.

    The write path's own sends run through whatever ``_Wire`` is installed,
    so a test that wants to drive delivery itself stubs the file send to
    fail transiently first, or resets what the background tasks recorded."""
    row = _filed(client, token)
    comment = _comment(client, token, row["id"], expect=files)
    ups = [_upload(client, token, row["id"], comment["id"], name=f"shot{n}.png") for n in range(files)]
    return row, _comment_row(comment["id"]), ups


# ---------------------------------------------------------------------------
# The order
# ---------------------------------------------------------------------------


class TestFilesGoFirst:
    def test_every_file_is_sent_before_the_comment_and_the_comment_names_them(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, comment, ups = _staged(c, tok, files=2)
        wire.order.clear()
        wire.comment_ids.clear()
        # Undo whatever the background tasks recorded, so this call is the
        # one that orders the sends.
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(sa.text("UPDATE issue_comment_uploads SET external_attachment_id = NULL"))
            conn.execute(sa.text("UPDATE issue_comments SET external_comment_id = NULL"))

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is True

        assert wire.order == [("file", ups[0]["id"]), ("file", ups[1]["id"]), ("comment", comment["id"])]
        stored = [u["external_attachment_id"] for u in _uploads(comment["id"])]
        assert all(stored), "each file's tracker id is recorded"
        assert wire.comment_ids == [stored], "the comment names exactly the ids its files came back with"
        assert _comment_row(comment["id"])["external_comment_id"] == "120388"

    def test_the_last_upload_landing_is_what_sends_it(self, state_backend, seeded_app_both, configured, monkeypatch):
        """No worker tick in the loop: the comment's own 201 deferred (its
        files were still coming), so the upload that completes the announced
        set is the trigger. Without it a reply carrying a picture waits a
        whole retry interval to reach support."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        assert wire.comments() == [], "the comment waits for its announced files"

        _upload(c, tok, row["id"], comment["id"], name="a.png")
        assert wire.comments() == [], "one of two is not the set"

        _upload(c, tok, row["id"], comment["id"], name="b.png")
        assert wire.comments() == [comment["id"]]
        assert len(wire.files()) == 2 and wire.order[-1] == ("comment", comment["id"])
        assert len(wire.comment_ids[-1]) == 2

    def test_a_file_already_sent_is_not_sent_again(self, state_backend, seeded_app_both, configured, monkeypatch):
        """The receiver would replay it, but a replay still costs a whole
        file on the wire."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, comment, ups = _staged(c, tok, files=1)
        wire.order.clear()
        _repo().mark_upload_external(ups[0]["id"], external_attachment_id="555")
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(sa.text("UPDATE issue_comments SET external_comment_id = NULL"))

        wire.sender.deliver_comment(_comment_row(comment["id"]))

        assert wire.files() == []
        assert wire.comment_ids[-1] == ["555"]

    def test_no_file_is_sent_before_its_report_has_filed(self, state_backend, seeded_app_both, configured, monkeypatch):
        """The receiver resolves the ticket from ``idem:file:`` and answers
        ``unknown_issue``, NON-retryable, for a report it has not filed — so
        sending early would stamp every file permanently."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        monkeypatch.setattr(wire.sender, "post_file", lambda row: wire.sender.SendResult())  # never files
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        _upload(c, tok, row["id"], comment["id"])

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert wire.sender.send_pending_uploads() == 0
        assert wire.files() == []
        assert _repo().list_pending_uploads(limit=10) == []


# ---------------------------------------------------------------------------
# One file fails
# ---------------------------------------------------------------------------


class TestOneFileFailing:
    def test_a_permanent_refusal_does_not_hold_the_words_hostage(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """The call this step makes: the comment still goes, with the files
        that worked, and the refused one is stamped so the record says it
        never reached the thread."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        bad = _upload(c, tok, row["id"], comment["id"], name="bad.png")
        wire.file_results[bad["id"]] = wire.sender.SendResult(permanent_error="400 jira_rejected from support intake")
        good = _upload(c, tok, row["id"], comment["id"], name="good.png")

        assert wire.comments() == [comment["id"]]
        by_id = {u["id"]: u for u in _uploads(comment["id"])}
        assert by_id[bad["id"]]["external_error"] and by_id[bad["id"]]["external_attachment_id"] is None
        assert wire.comment_ids[-1] == [by_id[good["id"]]["external_attachment_id"]]

    def test_a_transient_failure_holds_the_comment_and_backs_the_file_off(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A blip must not cost the picture: the comment waits, because a
        file sent after it is invisible."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        # The first send of the file blips; every later one works.
        calls: list[str] = []
        real = wire.sender.post_comment_attachment

        def _first_fails(upload):
            calls.append(upload["id"])
            return wire.sender.SendResult() if len(calls) == 1 else real(upload)

        monkeypatch.setattr(wire.sender, "post_comment_attachment", _first_fails)
        _upload(c, tok, row["id"], comment["id"])

        assert wire.comments() == []
        (up,) = _uploads(comment["id"])
        assert up["attempts"] == 1 and up["external_error"] is None
        assert up["next_attempt_at"] > datetime.now(UTC), "backed off, not retried in a hot loop"
        assert _comment_row(comment["id"])["external_comment_id"] is None

        # The blip passes; the next attempt carries it.
        _make_uploads_due()
        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is True
        assert len(wire.comment_ids[-1]) == 1

    def test_a_file_backing_off_is_not_retried_early(self, state_backend, seeded_app_both, configured, monkeypatch):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        _upload(c, tok, row["id"], comment["id"])
        calls: list[str] = []
        monkeypatch.setattr(
            wire.sender, "post_comment_attachment", lambda u: calls.append(u["id"]) or wire.sender.SendResult()
        )

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert calls == [], "its schedule says not yet"

    def test_the_hold_is_bounded_and_the_file_is_abandoned_only_when_the_comment_goes(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A file that never crosses must not hold the reply for ever. After
        ``_UPLOAD_HOLD_ATTEMPTS`` failures it stops holding — but it is tried
        once more right before the comment, and it is stamped only once the
        comment has actually gone. During an outage the comment fails too, so
        nothing is abandoned by an outage alone."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        up = _upload(c, tok, row["id"], comment["id"])
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(
                sa.text("UPDATE issue_comment_uploads SET attempts = :n, next_attempt_at = :later WHERE id = :id"),
                {
                    "n": wire.sender._UPLOAD_HOLD_ATTEMPTS,
                    "later": datetime.now(UTC) + timedelta(hours=3),
                    "id": up["id"],
                },
            )

        # An outage: the comment fails too. Nothing is abandoned.
        last_try: list[str] = []
        monkeypatch.setattr(
            wire.sender, "post_comment_attachment", lambda u: last_try.append(u["id"]) or wire.sender.SendResult()
        )
        wire.comment_result = wire.sender.SendResult()
        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert last_try == [up["id"]], "one last try, schedule notwithstanding, before giving the file up"
        assert _uploads(comment["id"])[0]["external_error"] is None

        # The tracker is back for comments but still will not take the file.
        wire.comment_result = None
        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is True
        assert wire.comment_ids[-1] == []
        assert "without" in (_uploads(comment["id"])[0]["external_error"] or "")

    def test_an_unconfigured_instance_records_no_attempt(self, state_backend, seeded_app_both, configured, monkeypatch):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult(attempted=False))
        _upload(c, tok, row["id"], comment["id"])

        (up,) = _uploads(comment["id"])
        assert up["attempts"] == 0
        assert wire.comments() == []


# ---------------------------------------------------------------------------
# A comment that is only files
# ---------------------------------------------------------------------------


def _backdate_comment(comment_id: str) -> None:
    """Put a comment past the window in which its announced files may land."""
    import app.services.support_sender as sender
    from src.db_pg import get_engine

    stale = datetime.now(UTC) - timedelta(seconds=sender._SCREENSHOT_GIVE_UP_SECONDS + 60)
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_comments SET created_at = :t WHERE id = :id"), {"t": stale, "id": comment_id}
        )


class TestACommentThatIsOnlyFiles:
    """No words, so the files are the whole message.

    **It never goes without a file.** The receiver refuses a blank body naming
    none, permanently, and there would be nothing to read anyway. Where a
    comment with words would go without its files, this one is stamped and
    leaves the queue instead, so it cannot hold the thread behind it."""

    def test_it_goes_with_its_file_and_an_empty_body(self, state_backend, seeded_app_both, configured, monkeypatch):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        _upload(c, tok, row["id"], comment["id"], name="invoice.pdf", media="application/pdf")

        assert wire.comments() == [comment["id"]]
        (up,) = _uploads(comment["id"])
        assert wire.comment_ids[-1] == [up["external_attachment_id"]]
        assert _comment_row(comment["id"])["external_comment_id"] == "120388"

    def test_the_payload_carries_the_empty_body_and_the_ids(self, configured, monkeypatch):
        """The wire itself, since `_Wire` stubs `post_comment` whole."""
        import app.services.support_sender as sender

        sent: list[dict] = []
        monkeypatch.setattr(
            sender, "_post", lambda payload, *, op: sent.append(payload) or {"external_comment_id": "9"}
        )
        result = sender.post_comment(
            {"id": "isc_1", "issue_id": "iss_1", "body": "", "author_kind": "reporter"}, attachment_ids=["26872"]
        )
        assert result.ok and result.external_id == "9"
        assert sent[0]["comment"]["body"] == ""
        assert sent[0]["comment"]["attachment_ids"] == ["26872"]

    def test_with_its_only_file_refused_it_is_not_sent_and_leaves_the_queue(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """Sent, it would be refused for good and name nothing. Stamped here
        instead, so it leaves the queue rather than holding every later reply
        on the thread behind it."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        # The next upload id is not known yet, so refuse every file.
        refused = wire.sender.SendResult(permanent_error="400 file_rejected from support intake")
        monkeypatch.setattr(
            wire.sender, "post_comment_attachment", lambda u: wire.order.append(("file", u["id"])) or refused
        )
        _upload(c, tok, row["id"], comment["id"])

        assert wire.comments() == [], "a blank body naming no file is never put on the wire"
        assert "no text" in (_comment_row(comment["id"])["external_error"] or "")
        (up,) = _uploads(comment["id"])
        assert up["external_error"] == "400 file_rejected from support intake", "the file keeps its own verdict"

        later = _comment(c, tok, row["id"], expect=0, body="never mind, it is fixed")
        assert wire.comments() == [later["id"]], "the thread is not held behind it"

    def test_a_file_that_never_arrived_does_not_send_an_empty_comment(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """The tab closed before the upload started. Past the window, a
        comment with words goes without its file; this one has nothing to
        go with."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        _backdate_comment(comment["id"])

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert wire.comments() == []
        assert _comment_row(comment["id"])["external_error"]

    def _failing_file(self, c, tok, wire, monkeypatch, *, attempts: int):
        """A comment with no words and one file failing transiently, ``attempts`` deep."""
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        up = _upload(c, tok, row["id"], comment["id"])
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE issue_comment_uploads SET attempts = :n, next_attempt_at = current_timestamp WHERE id = :id"
                ),
                {"n": attempts, "id": up["id"]},
            )
        return row, comment

    def test_inside_the_bound_a_transient_failure_holds_it(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, comment = self._failing_file(c, tok, wire, monkeypatch, attempts=1)

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert wire.comments() == []
        assert _comment_row(comment["id"])["external_error"] is None, "a blip does not cost it"

        # The tracker recovers; the file crosses and the comment follows it.
        monkeypatch.setattr(
            wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult(external_id="31000")
        )
        _make_uploads_due()
        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is True
        assert wire.comment_ids[-1] == ["31000"]

    def test_past_the_bound_it_is_stamped_and_the_thread_moves_on(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """Where a comment with words would go without the file, this one has
        nothing to go with. Holding it for ever would hold every later reply
        on the thread behind it."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, comment = self._failing_file(c, tok, wire, monkeypatch, attempts=wire.sender._UPLOAD_HOLD_ATTEMPTS)

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert wire.comments() == []
        assert _comment_row(comment["id"])["external_error"] == wire.sender._WORDLESS_COMMENT_ERROR
        assert _uploads(comment["id"])[0]["external_error"] == wire.sender._WORDLESS_COMMENT_FILE_ERROR

        later = _comment(c, tok, row["id"], expect=0, body="any news?")
        assert wire.comments() == [later["id"]]

    def test_a_count_that_fails_defers_it_rather_than_stamping_it(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A comment with words sends on a failed count and costs at most a
        picture. This one would be stamped as having nothing to send, over a
        blip."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        repo = _repo()

        def _boom(_comment_id):
            raise RuntimeError("connection reset")

        monkeypatch.setattr(type(repo), "count_uploads", lambda self, cid: _boom(cid))

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert _comment_row(comment["id"])["external_error"] is None

    def test_the_stamp_is_guarded_on_the_ticket(self, state_backend, seeded_app_both, configured, monkeypatch):
        """An unlink while the delivery held its claim has already released the
        stamps; an unguarded write would strand the comment for the next
        filing. A guard that refuses leaves the files unstamped too."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        _backdate_comment(comment["id"])
        repo = _repo()
        seen: list[dict] = []
        monkeypatch.setattr(
            type(repo),
            "mark_comment_external_error",
            lambda self, cid, *, error, issue_key=None: seen.append({"error": error, "issue_key": issue_key}) or False,
        )
        stamped: list[str] = []
        monkeypatch.setattr(wire.sender, "_stamp_refused_comment_files", lambda *a, **kw: stamped.append(a[1]))

        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert seen == [{"error": wire.sender._WORDLESS_COMMENT_ERROR, "issue_key": "SUP-7"}]
        assert stamped == [], "the ticket moved, so nothing is stamped against it"

    def test_a_file_uploaded_after_it_was_stamped_says_why(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A Retry after the window. The file cannot reach the thread, and its
        stamp says so for the right reason rather than blaming the tracker."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        _backdate_comment(comment["id"])
        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False
        wire.order.clear()

        _upload(c, tok, row["id"], comment["id"])

        assert wire.files() == []
        assert _uploads(comment["id"])[0]["external_error"] == wire.sender._WORDLESS_COMMENT_FILE_ERROR


# ---------------------------------------------------------------------------
# The receiver refused to draw one
# ---------------------------------------------------------------------------


def test_a_dropped_id_is_recorded_on_the_file_not_only_logged(state_backend, seeded_app_both, configured, monkeypatch):
    """``dropped_attachment_ids`` means the two sides disagree: Agnes holds
    the file as delivered and support never saw it. ``external_comment_id``
    takes the comment out of the queue the moment this returns, so a log line
    would be the only trace — which is no trace."""
    _pg_only(state_backend)
    wire = _Wire(monkeypatch)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _filed(c, tok)
    comment = _comment(c, tok, row["id"], expect=2)
    wire.comment_result = wire.sender.SendResult(external_id="120388", dropped_attachment_ids=("26874",))
    _upload(c, tok, row["id"], comment["id"], name="a.png")  # -> 26873
    _upload(c, tok, row["id"], comment["id"], name="b.png")  # -> 26874, dropped

    by_ext = {u["external_attachment_id"]: u for u in _uploads(comment["id"])}
    assert by_ext["26873"]["external_error"] is None
    assert "dropped" in (by_ext["26874"]["external_error"] or "")
    assert _comment_row(comment["id"])["external_comment_id"] == "120388", "the comment itself did go"


# ---------------------------------------------------------------------------
# The queue
# ---------------------------------------------------------------------------


class TestTheSendQueue:
    def test_the_queue_is_the_absence_of_an_external_id(self, state_backend, seeded_app_both, configured, monkeypatch):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, _cm, ups = _staged(c, tok, files=3)
        _make_uploads_due()
        _repo().mark_upload_external(ups[0]["id"], external_attachment_id="1")
        _repo().mark_upload_external_error(ups[1]["id"], error="refused")

        assert [u["id"] for u in _repo().list_pending_uploads(limit=10)] == [ups[2]["id"]]

    def test_a_backed_off_file_yields_its_slot(self, state_backend, seeded_app_both, configured, monkeypatch):
        """The starvation guard ``0126`` and ``0134`` both carry: ordered by
        the schedule, so a file that keeps failing stops being first."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, _cm, ups = _staged(c, tok, files=2)
        _make_uploads_due()
        _repo().record_failed_upload_send(ups[0]["id"], base_seconds=60, max_seconds=3600)

        assert [u["id"] for u in _repo().list_pending_uploads(limit=10)] == [ups[1]["id"]]

    def test_files_on_a_comment_already_sent_are_not_queued(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A file that lands after its comment went can never be drawn —
        sending it would only put an orphan in the ticket's panel."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _row, comment, _ups = _staged(c, tok, files=1)
        _make_uploads_due()
        _repo().mark_comment_external(comment["id"], external_comment_id="9")

        assert _repo().list_pending_uploads(limit=10) == []

    def test_the_drain_sends_and_records(self, state_backend, seeded_app_both, configured, monkeypatch):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        _row, comment, _ups = _staged(c, tok, files=2)
        _make_uploads_due()
        wire2 = _Wire(monkeypatch)

        assert wire2.sender.send_pending_uploads(limit=10) == 2
        assert all(u["external_attachment_id"] for u in _uploads(comment["id"]))

    def test_a_second_drain_does_not_wait_on_the_first(self, state_backend, seeded_app_both, configured, monkeypatch):
        _pg_only(state_backend)
        import app.services.support_sender as sender

        assert sender._UPLOAD_DRAIN_LOCK.acquire(blocking=False)
        try:
            assert sender.send_pending_uploads(limit=10) == 0
        finally:
            sender._UPLOAD_DRAIN_LOCK.release()


# ---------------------------------------------------------------------------
# The worker
# ---------------------------------------------------------------------------


def test_the_worker_sends_files_before_comments(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    wire = _Wire(monkeypatch)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
    _row, comment, ups = _staged(c, tok, files=2)
    _make_uploads_due()
    wire2 = _Wire(monkeypatch)

    from app.worker.kinds_support_sync import run_support_sync

    summary = run_support_sync({})

    assert summary["uploads_sent"] == 2
    assert summary["comments_sent"] == 1
    assert wire2.order == [("file", ups[0]["id"]), ("file", ups[1]["id"]), ("comment", comment["id"])]


# ---------------------------------------------------------------------------
# Unlinking a report releases its files' stamps too
# ---------------------------------------------------------------------------


def test_unlinking_releases_the_stamps_on_an_unsent_comments_files(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """``clear_external_link`` releases a thread's comment stamps because
    they were recorded through the wrong link; its files' stamps were
    recorded through the same one."""
    _pg_only(state_backend)
    wire = _Wire(monkeypatch)
    monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row, comment, ups = _staged(c, tok, files=1)
    _repo().mark_upload_external_error(ups[0]["id"], error="404 unknown_issue from support intake")

    _repo().clear_external_link(row["id"])

    (up,) = _uploads(comment["id"])
    assert up["external_error"] is None and up["attempts"] == 0


# ---------------------------------------------------------------------------
# A file that is not in the thread is always recorded as such
# ---------------------------------------------------------------------------


class TestNothingSitsUnmarked:
    def test_a_file_uploaded_after_its_comment_went_is_recorded_as_left_out(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """The route still answers 201 (a chip's retry, an API caller that
        announced nothing), but the receiver cannot draw a file into a comment
        it has already written — so without a stamp the row would sit unsent
        and unmarked for ever, and the queue would never look at it."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=0)
        assert _comment_row(comment["id"])["external_comment_id"] == "120388", "sent at its own 201"

        late = _upload(c, tok, row["id"], comment["id"])

        assert wire.files() == [], "nothing to send it into"
        (up,) = _uploads(comment["id"])
        assert up["id"] == late["id"] and "after the comment" in (up["external_error"] or "")

    def test_a_file_the_drain_sent_while_the_comment_went_without_it_is_stamped(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """ "Has an id" is not "is in the thread": the drain can land a file
        between the comment reading its files and the comment going out."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        up = _upload(c, tok, row["id"], comment["id"])
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(
                sa.text("UPDATE issue_comment_uploads SET attempts = :n WHERE id = :id"),
                {"n": wire.sender._UPLOAD_HOLD_ATTEMPTS, "id": up["id"]},
            )

        real_comment = wire.sender.post_comment

        def _drain_wins_meanwhile(cm, attachment_ids=()):
            _repo().mark_upload_external(up["id"], external_attachment_id="26999")
            return real_comment(cm, attachment_ids=attachment_ids)

        monkeypatch.setattr(wire.sender, "post_comment", _drain_wins_meanwhile)
        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is True

        assert wire.comment_ids[-1] == []
        (stored,) = _uploads(comment["id"])
        assert stored["external_attachment_id"] == "26999"
        assert "not in the thread" in (stored["external_error"] or "")

    def test_a_failure_recording_the_files_does_not_unsend_the_comment(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """The comment is already marked sent; reporting it failed would stall
        its thread over bookkeeping."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        _upload(c, tok, row["id"], comment["id"])
        _make_uploads_due()
        wire2 = _Wire(monkeypatch)
        repo_cls = type(_repo())

        def _boom(self, *a, **kw):
            raise RuntimeError("database went away")

        monkeypatch.setattr(repo_cls, "mark_uploads_left_out", _boom)

        assert wire2.sender.deliver_comment(_comment_row(comment["id"])) is True
        assert _comment_row(comment["id"])["external_comment_id"] == "120388"


def test_a_separator_in_a_name_is_one_string_everywhere(state_backend, seeded_app_both, configured, monkeypatch):
    """Stored, shown in the thread, named on download, and sent to the
    tracker: the same string, because the route normalizes it before the row
    is written. Before, Agnes showed the raw name and the ticket carried a
    rewritten one."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    sent_names: list[str] = []

    def _post(payload, *, op):
        # The real payload builders run; only the wire itself is replaced.
        if op == "comment_attachment":
            sent_names.append(payload["attachment"]["filename"])
            return {"ok": True, "external_attachment_id": "26880"}
        return {"ok": True, "external_comment_id": "120388"}

    monkeypatch.setattr(sender, "_post", _post)
    monkeypatch.setattr(sender, "post_file", lambda row: sender.SendResult(external_id="SUP-7"))
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _filed(c, tok)
    comment = _comment(c, tok, row["id"], expect=1)

    r = c.post(
        f"/api/issues/{row['id']}/comments/{comment['id']}/uploads",
        params={"filename": "logs/2026\\run.png", "media_type": "image/png"},
        content=PNG,
        headers={**_auth(tok), "Content-Type": "application/octet-stream"},
    )
    assert r.status_code == 201, r.text
    expected = "logs_2026_run.png"

    assert r.json()["filename"] == expected, "the 201 the chip is drawn from"
    thread = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()
    assert thread["comments"][0]["uploads"][0]["filename"] == expected, "the strip"
    got = c.get(f"/api/issues/{row['id']}/uploads/{r.json()['id']}", headers=_auth(tok))
    assert f'filename="{expected}"' in got.headers["content-disposition"], "the download"
    assert _uploads(comment["id"])[0]["filename"] == expected, "the row"
    assert sent_names == [expected], "the tracker"


def test_a_name_over_the_routes_limit_is_refused_before_anything_is_stored(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """The one length rule, and the reason the receiver's 1,000-character
    refusal can never be reached: nothing longer than 255 is ever stored."""
    _pg_only(state_backend)
    _Wire(monkeypatch)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _filed(c, tok)
    comment = _comment(c, tok, row["id"], expect=1)

    r = c.post(
        f"/api/issues/{row['id']}/comments/{comment['id']}/uploads",
        params={"filename": "x" * 300 + ".png"},
        content=PNG,
        headers={**_auth(tok), "Content-Type": "application/octet-stream"},
    )

    assert r.status_code == 400 and "filename_too_long" in r.text
    assert _uploads(comment["id"]) == []


# ---------------------------------------------------------------------------
# A refused comment takes its files out of the thread with it
# ---------------------------------------------------------------------------


class TestARefusedComment:
    def test_its_files_are_stamped_when_the_tracker_refuses_it(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A permanently refused comment leaves the queue, and so does every
        file on it (the queue excludes errored comments) — so without a stamp
        its files would sit unsent and unmarked for ever, sent ones included:
        they are in the ticket's panel, but in no comment."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        wire.comment_result = wire.sender.SendResult(permanent_error="400 jira_rejected from support intake")
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        _upload(c, tok, row["id"], comment["id"])

        assert _comment_row(comment["id"])["external_error"]
        (up,) = _uploads(comment["id"])
        assert up["external_attachment_id"], "the file itself did cross"
        assert "refused" in (up["external_error"] or "")

    def test_a_file_uploaded_onto_it_afterwards_is_stamped_too(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        wire.comment_result = wire.sender.SendResult(permanent_error="400 jira_rejected from support intake")
        comment = _comment(c, tok, row["id"], expect=0)
        assert _comment_row(comment["id"])["external_error"], "refused at its own 201"
        wire.order.clear()

        _upload(c, tok, row["id"], comment["id"])

        assert wire.files() == [], "nothing to send it into"
        (up,) = _uploads(comment["id"])
        assert "refused" in (up["external_error"] or "")

    def test_unlinking_releases_both_again(self, state_backend, seeded_app_both, configured, monkeypatch):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        wire.comment_result = wire.sender.SendResult(permanent_error="404 unknown_issue from support intake")
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        _upload(c, tok, row["id"], comment["id"])

        _repo().clear_external_link(row["id"])

        assert _comment_row(comment["id"])["external_error"] is None
        assert _uploads(comment["id"])[0]["external_error"] is None


def test_the_worker_does_not_force_an_upload_past_its_slice(state_backend, seeded_app_both, configured, monkeypatch):
    """A standalone drain always tries its first row, so a short interval
    cannot strand its queue. Inside the worker that guarantee would spend the
    comments' time: at a 60 s interval a report overrun plus one forced upload
    leaves nothing, every tick. The worker opts out — no file is stranded by
    it, because a comment's own delivery and the upload trigger still send
    them."""
    _pg_only(state_backend)
    wire = _Wire(monkeypatch)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
    _staged(c, tok, files=1)
    _make_uploads_due()
    wire2 = _Wire(monkeypatch)
    import app.worker.kinds_support_sync as worker

    # A budget already spent: the upload slice is over before the phase runs.
    monkeypatch.setattr(worker, "_tick_budget_seconds", lambda: 1e-9)

    summary = worker.run_support_sync({})

    assert summary["uploads_sent"] == 0
    assert wire2.files() == []


def test_unlinking_re_arms_a_file_that_crossed_to_the_old_ticket(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """Its tracker id belongs to the ticket being unlinked from. Kept, the
    re-filed comment would name it and the new ticket would drop it; cleared,
    the file goes again to the new ticket. A file on a comment that already
    went is left alone — it can never be drawn into that comment again."""
    _pg_only(state_backend)
    wire = _Wire(monkeypatch)
    wire.comment_result = wire.sender.SendResult()  # the comment keeps failing transiently
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _filed(c, tok)
    unsent = _comment(c, tok, row["id"], expect=1)
    _upload(c, tok, row["id"], unsent["id"])
    assert _uploads(unsent["id"])[0]["external_attachment_id"], "crossed to the old ticket"

    wire.comment_result = None
    sent = _comment(c, tok, row["id"], expect=1, body="an older thread's reply")
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_comments SET external_comment_id = '999' WHERE id = :id"), {"id": sent["id"]}
        )
        conn.execute(
            sa.text(
                "INSERT INTO issue_comment_uploads (id, comment_id, issue_id, filename, media_type, size_bytes, "
                "stored_path, external_attachment_id) VALUES ('f' || md5(random()::text), :c, :i, 'x.png', "
                "'image/png', 1, 'issues/x', '555')"
            ),
            {"c": sent["id"], "i": row["id"]},
        )

    _repo().clear_external_link(row["id"])

    (rearmed,) = _uploads(unsent["id"])
    assert rearmed["external_attachment_id"] is None and rearmed["external_error"] is None
    assert rearmed["attempts"] == 0
    assert _uploads(sent["id"])[0]["external_attachment_id"] == "555", "a sent comment's file is untouched"


# ---------------------------------------------------------------------------
# One delivery of a comment at a time, across every process
# ---------------------------------------------------------------------------


class TestOneDeliveryAtATime:
    """The upload trigger and a worker tick can both reach one comment. The
    receiver keeps the FIRST payload it is sent for a comment id and replays
    it to the second, so two deliveries that read different file sets would
    each record their own set against a thread that holds only one of them."""

    def test_a_second_claim_on_the_same_comment_is_refused(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        _pg_only(state_backend)
        _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)  # unfiled, so nothing delivers these comments meanwhile
        one = _comment(c, tok, row["id"], expect=0)["id"]
        other = _comment(c, tok, row["id"], expect=0, body="another")["id"]
        repo = _repo()
        with repo.claim_comment_delivery(one) as first:
            assert first is True
            with repo.claim_comment_delivery(one) as second:
                assert second is False, "a second process must not deliver it concurrently"
            with repo.claim_comment_delivery(other) as unrelated:
                assert unrelated is True, "the claim is per comment"
        with repo.claim_comment_delivery(one) as again:
            assert again is True, "released on exit"

    def test_a_claim_is_a_lease_not_a_held_connection(self, state_backend, seeded_app_both, configured, monkeypatch):
        """The claim lives in the row, in short transactions, so a delivery
        waiting on the tracker holds no pooled connection — and a delivery
        that crashed without releasing is reclaimable once its lease is up."""
        _pg_only(state_backend)
        _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        cid = _comment(c, tok, row["id"], expect=0)["id"]
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(
                sa.text("UPDATE issue_comments SET delivery_claimed_until = :t WHERE id = :id"),
                {"t": datetime.now(UTC) + timedelta(minutes=5), "id": cid},
            )
        with _repo().claim_comment_delivery(cid) as won:
            assert won is False, "a live lease is honoured"
        with get_engine().begin() as conn:
            conn.execute(
                sa.text("UPDATE issue_comments SET delivery_claimed_until = :t WHERE id = :id"),
                {"t": datetime.now(UTC) - timedelta(seconds=1), "id": cid},
            )
        with _repo().claim_comment_delivery(cid) as won:
            assert won is True, "an expired lease — a crashed delivery — is reclaimable"
        assert _comment_row(cid)["delivery_claimed_until"] is None

    def test_a_holder_that_outlived_its_lease_does_not_clear_its_successors(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A delivery can outlast ``delivery_claimed_until``; by then another
        may have reclaimed the row. When the first one finishes, its release
        must leave the successor's lease standing — clearing it would let a
        third delivery start while the second is still sending, and the same
        comment would go twice."""
        _pg_only(state_backend)
        _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        cid = _comment(c, tok, row["id"], expect=0)["id"]
        from src.db_pg import get_engine

        successor = datetime.now(UTC) + timedelta(minutes=5)
        with _repo().claim_comment_delivery(cid) as first:
            assert first is True
            # The first holder's lease lapses and a second delivery reclaims it.
            with get_engine().begin() as conn:
                conn.execute(
                    sa.text("UPDATE issue_comments SET delivery_claimed_until = :t WHERE id = :id"),
                    {"t": successor, "id": cid},
                )
        # The first holder has released; the successor's lease must survive it.
        assert _comment_row(cid)["delivery_claimed_until"] == successor
        with _repo().claim_comment_delivery(cid) as third:
            assert third is False, "a third delivery must not start while the successor holds it"

    def test_a_comment_being_delivered_elsewhere_is_left_to_that_delivery(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        monkeypatch.setattr(wire.sender, "post_comment", lambda cm, **_kw: wire.sender.SendResult())
        comment = _comment(c, tok, row["id"], expect=0)
        _make_uploads_due()
        wire2 = _Wire(monkeypatch)

        with _repo().claim_comment_delivery(comment["id"]):
            assert wire2.sender.deliver_comment(_comment_row(comment["id"])) is False
        assert wire2.order == [], "nothing sent while another delivery holds it"

    def test_the_row_is_read_again_once_the_claim_is_held(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """A caller's row can be a moment old: the delivery that held the
        claim before it may have just sent the comment."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=0)
        stale = {**_comment_row(comment["id"]), "external_comment_id": None}
        wire.order.clear()

        assert wire.sender.deliver_comment(stale) is True
        assert wire.order == [], "already sent; nothing goes twice"


def test_a_send_that_finishes_after_an_unlink_does_not_restore_the_old_id(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """The id a file comes back with belongs to the ticket the request went
    to. If the report was unlinked while the request was in flight, that is
    no longer the report's ticket: recording it would have the re-filed
    comment name an attachment the new ticket does not hold."""
    _pg_only(state_backend)
    wire = _Wire(monkeypatch)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _filed(c, tok)
    monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
    comment = _comment(c, tok, row["id"], expect=1)
    _upload(c, tok, row["id"], comment["id"])
    _make_uploads_due()

    def _unlinked_mid_flight(upload):
        _repo().clear_external_link(row["id"])
        _repo().mark_external_filed(row["id"], external_key="SUP-8")
        return wire.sender.SendResult(external_id="555")

    monkeypatch.setattr(wire.sender, "post_comment_attachment", _unlinked_mid_flight)
    wire.sender.send_pending_uploads()

    (up,) = _uploads(comment["id"])
    assert up["external_attachment_id"] is None, "the old ticket's id must not be recorded"
    assert [u["id"] for u in _repo().list_pending_uploads(limit=10)] == [up["id"]], "still queued for SUP-8"


# ---------------------------------------------------------------------------
# Every tracker-derived outcome is guarded on the ticket it came from
# ---------------------------------------------------------------------------


class TestAnUnlinkMidFlight:
    """The delivery claim serializes deliveries, not an unlink. So any
    answer from the tracker is written only if the report still points at the
    ticket the request went to; otherwise the unlink's re-arm stands."""

    def _unlink_during(self, row_id):
        _repo().clear_external_link(row_id)
        _repo().mark_external_filed(row_id, external_key="SUP-8")

    def test_a_comment_that_reached_the_old_ticket_is_not_sent_again(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        """The tracker accepted it, so it is on the old ticket. Its id is not
        recorded — that ticket is no longer the report's — but re-queueing it
        would post the same reply to the new ticket as well. It is stamped
        with where it went instead, which leaves the decision to a person."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        monkeypatch.setattr(wire.sender, "post_comment", lambda cm, **_kw: wire.sender.SendResult())
        comment = _comment(c, tok, row["id"], expect=0)
        _make_uploads_due()

        def _unlinked_mid_flight(cm, **_kw):
            self._unlink_during(row["id"])
            return wire.sender.SendResult(external_id="120388")

        monkeypatch.setattr(wire.sender, "post_comment", _unlinked_mid_flight)
        assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False

        stored = _comment_row(comment["id"])
        assert stored["external_comment_id"] is None, "the old ticket's id is not recorded"
        assert "SUP-7" in (stored["external_error"] or ""), "the stamp names where it went"
        assert comment["id"] not in [cm["id"] for cm in _repo().list_pending_comments()], "not posted twice"

    def test_a_refusal_from_the_old_ticket_does_not_strand_the_comment(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        monkeypatch.setattr(wire.sender, "post_comment", lambda cm, **_kw: wire.sender.SendResult())
        comment = _comment(c, tok, row["id"], expect=0)
        _make_uploads_due()

        def _refused_after_unlink(cm, **_kw):
            self._unlink_during(row["id"])
            return wire.sender.SendResult(permanent_error="404 unknown_issue from support intake")

        monkeypatch.setattr(wire.sender, "post_comment", _refused_after_unlink)
        wire.sender.deliver_comment(_comment_row(comment["id"]))

        assert _comment_row(comment["id"])["external_error"] is None

    def test_a_file_refused_by_the_old_ticket_is_not_re_stamped(
        self, state_backend, seeded_app_both, configured, monkeypatch
    ):
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        comment = _comment(c, tok, row["id"], expect=1)
        _upload(c, tok, row["id"], comment["id"])
        _make_uploads_due()

        def _refused_after_unlink(upload):
            self._unlink_during(row["id"])
            return wire.sender.SendResult(permanent_error="404 unknown_issue from support intake")

        monkeypatch.setattr(wire.sender, "post_comment_attachment", _refused_after_unlink)
        wire.sender.send_pending_uploads()

        (up,) = _uploads(comment["id"])
        assert up["external_error"] is None, "re-armed for SUP-8, not re-stamped by SUP-7's answer"

    def test_a_local_failure_is_still_permanent(self, state_backend, seeded_app_both, configured, monkeypatch):
        """Missing bytes are this instance's, whichever ticket is current."""
        _pg_only(state_backend)
        wire = _Wire(monkeypatch)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
        comment = _comment(c, tok, row["id"], expect=1)
        _upload(c, tok, row["id"], comment["id"])
        _make_uploads_due()
        monkeypatch.setattr(
            wire.sender,
            "post_comment_attachment",
            lambda u: wire.sender.SendResult(permanent_error="the file is no longer stored", attempted=False),
        )

        wire.sender.send_pending_uploads()

        assert _uploads(comment["id"])[0]["external_error"] == "the file is no longer stored"


def test_a_refusal_the_guard_rejects_defers_the_comment(state_backend, seeded_app_both, configured, monkeypatch):
    """The inline pass: a file refused by a ticket the report has just been
    unlinked from is not a verdict on this delivery, so the comment must not
    go on to post under that stale ticket either."""
    _pg_only(state_backend)
    wire = _Wire(monkeypatch)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _filed(c, tok)
    monkeypatch.setattr(wire.sender, "post_comment_attachment", lambda u: wire.sender.SendResult())
    comment = _comment(c, tok, row["id"], expect=1)
    _upload(c, tok, row["id"], comment["id"])
    _make_uploads_due()
    wire.order.clear()

    def _refused_after_unlink(upload):
        _repo().clear_external_link(row["id"])
        _repo().mark_external_filed(row["id"], external_key="SUP-8")
        return wire.sender.SendResult(permanent_error="404 unknown_issue from support intake")

    monkeypatch.setattr(wire.sender, "post_comment_attachment", _refused_after_unlink)
    assert wire.sender.deliver_comment(_comment_row(comment["id"])) is False

    assert wire.comments() == [], "no comment posted under the unlinked ticket"
    assert _uploads(comment["id"])[0]["external_error"] is None
