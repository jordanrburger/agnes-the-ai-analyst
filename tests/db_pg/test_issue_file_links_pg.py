from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
import sqlalchemy as sa

from tests.db_pg._issue_helpers import auth as _auth
from tests.db_pg._issue_helpers import backdate_comment as _backdate_comment
from tests.db_pg._issue_helpers import file_report as _file
from tests.db_pg._issue_helpers import make_due as _make_due
from tests.db_pg._issue_helpers import repo as _repo

WIRE = 3_500_000
BASE = "https://agnes.example.com"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


PG_ONLY = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature")


class _Wire:
    def __init__(self, monkeypatch):
        import app.services.support_sender as sender

        self.payloads: list[dict] = []
        self.before_comment = None
        self._next = 26872

        def _post(payload, *, op):
            self.payloads.append(payload)
            if op == "comment_attachment":
                self._next += 1
                return {"external_attachment_id": str(self._next)}
            if op == "comment":
                if self.before_comment:
                    self.before_comment()
                return {"external_comment_id": "120388"}
            if op == "file":
                return {"issue_key": "SUP-7"}
            raise AssertionError(f"unexpected op {op}")

        monkeypatch.setattr(sender, "_post", _post)

    def ops(self, op: str) -> list[dict]:
        return [p for p in self.payloads if p["op"] == op]

    def comment_body(self) -> str:
        [comment] = self.ops("comment")
        return comment["comment"]["body"]


@pytest.fixture
def wired(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: BASE)
    return _Wire(monkeypatch)


def _filed(client, token) -> dict:
    row = _file(client, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    return row


def _comment(client, token, issue_id, *, expect: int, body: str = "here is what I see") -> dict:
    r = client.post(
        f"/api/issues/{issue_id}/comments", json={"body": body, "attachment_count": expect}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, token, issue_id, comment_id, *, name: str, size: int, media: str = "application/octet-stream"):
    r = client.post(
        f"/api/issues/{issue_id}/comments/{comment_id}/uploads?filename={name}&media_type={media}",
        content=b"x" * size,
        headers={**_auth(token), "Content-Type": "application/octet-stream"},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _row(upload_id: str) -> dict:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return dict(
            conn.execute(sa.text("SELECT * FROM issue_comment_uploads WHERE id = :id"), {"id": upload_id})
            .mappings()
            .one()
        )


def _backdate_uploads(comment_id: str, when: datetime) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_comment_uploads SET created_at = :t WHERE comment_id = :id"),
            {"t": when, "id": comment_id},
        )


def _audit(action: str) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return [
            dict(r)
            for r in conn.execute(sa.text("SELECT * FROM audit_log WHERE action = :a"), {"a": action}).mappings()
        ]


def _link_path(body: str) -> str:
    url = body.split("](", 1)[1].split(")", 1)[0]
    assert url.startswith(BASE + "/api/issue-file-links/")
    return urlsplit(url).path


def _until() -> str:
    return (datetime.now(UTC) + timedelta(days=30)).date().isoformat()


@PG_ONLY
class TestWhichFilesBecomeLinks:
    def test_at_the_wire_cap_it_attaches_and_one_byte_over_it_links(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        at_cap = _upload(c, tok, row["id"], comment["id"], name="at-cap.log", size=WIRE)
        over = _upload(c, tok, row["id"], comment["id"], name="over.log", size=WIRE + 1)

        assert [p["attachment"]["id"] for p in wired.ops("comment_attachment")] == [at_cap["id"]]
        [sent] = wired.ops("comment")
        assert sent["comment"]["attachment_ids"] == [_row(at_cap["id"])["external_attachment_id"]]
        assert wired.comment_body().startswith(f"[over.log (3.5 MB, link valid until {_until()})]({BASE}/")
        assert wired.comment_body().endswith("\n\nhere is what I see")
        linked = _row(over["id"])
        assert linked["link_sent_at"] is not None
        assert linked["external_attachment_id"] is None and linked["external_error"] is None

    def test_a_reply_that_is_only_a_50_mb_file_sends_the_link_as_its_body(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1, body="")
        big = _upload(c, tok, row["id"], comment["id"], name="screen.mp4", size=50_000_000)

        assert wired.ops("comment_attachment") == []
        [sent] = wired.ops("comment")
        assert "attachment_ids" not in sent["comment"]
        body = wired.comment_body()
        assert body.startswith(f"[screen.mp4 (50 MB, link valid until {_until()})](")
        assert "\n" not in body
        stored = _repo().get_comment(comment["id"])
        assert stored["external_comment_id"] == "120388"
        assert stored["body"] == ""
        assert _row(big["id"])["link_sent_at"] is not None

    def test_the_stored_body_is_the_reporters_and_the_reporter_still_sees_the_file(
        self, state_backend, seeded_app_both, wired
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        big = _upload(c, tok, row["id"], comment["id"], name="trace.zip", size=WIRE + 10)

        assert "trace.zip" in wired.comment_body()
        assert _repo().get_comment(comment["id"])["body"] == "here is what I see"
        detail = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()
        [thread_comment] = [cm for cm in detail["comments"] if cm["id"] == comment["id"]]
        assert thread_comment["body"] == "here is what I see"
        [shown] = thread_comment["uploads"]
        assert shown["id"] == big["id"] and shown["sent"] is True and shown["deletable"] is False
        own = c.get(f"/api/issues/{row['id']}/uploads/{big['id']}", headers=_auth(tok))
        assert own.status_code == 200 and len(own.content) == WIRE + 10

    def test_the_links_come_before_the_words_so_a_cut_tail_never_takes_one(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        words = "line\n" * 1600
        comment = _comment(c, tok, row["id"], expect=2, body=words)
        _upload(c, tok, row["id"], comment["id"], name="one.bin", size=WIRE + 1)
        _upload(c, tok, row["id"], comment["id"], name="two.bin", size=WIRE + 2)

        body = wired.comment_body()
        first, second, blank, rest = body.split("\n", 3)
        assert first.startswith("[one.bin (") and second.startswith("[two.bin (")
        assert blank == ""
        assert rest == _repo().get_comment(comment["id"])["body"] == words.strip()
        assert body.rfind("](") < body.index("line")


@PG_ONLY
class TestTheLinkedFileStaysAccountedFor:
    def test_the_upload_queue_never_sends_a_file_over_the_wire_cap(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        big = _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)
        assert sender.send_pending_uploads() == 0
        assert wired.ops("comment_attachment") == []
        assert wired.ops("comment") == []
        assert _row(big["id"])["external_error"] is None

    def test_a_file_uploaded_after_the_comment_went_does_not_stamp_the_linked_one(
        self, state_backend, seeded_app_both, wired
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        big = _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)
        late = _upload(c, tok, row["id"], comment["id"], name="late.png", size=10)

        assert _row(big["id"])["external_error"] is None
        assert "uploaded after the comment had been sent" in (_row(late["id"])["external_error"] or "")

    def test_with_no_public_url_at_send_time_the_file_is_stamped_and_the_comment_goes_without_it(
        self, state_backend, seeded_app_both, wired, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        big = _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: "")
        small = _upload(c, tok, row["id"], comment["id"], name="small.png", size=10)

        assert wired.comment_body() == "here is what I see"
        assert wired.ops("comment")[0]["comment"]["attachment_ids"] == [_row(small["id"])["external_attachment_id"]]
        stamped = _row(big["id"])
        assert stamped["external_error"] == "not in the thread: the comment was sent without it"
        assert stamped["link_sent_at"] is None

    def test_a_transient_failure_with_no_public_url_stamps_nothing_and_the_retry_links_it(
        self, state_backend, seeded_app_both, wired, monkeypatch
    ):
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        big = _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)
        real_post_comment = sender.post_comment
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: "")
        monkeypatch.setattr(sender, "post_comment", lambda cm, **_kw: sender.SendResult())
        _upload(c, tok, row["id"], comment["id"], name="small.png", size=10)
        assert _row(big["id"])["external_error"] is None

        monkeypatch.setattr(sender, "post_comment", real_post_comment)
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: BASE)
        _make_due(row["id"])
        assert sender.deliver_comment(_repo().get_comment(comment["id"])) is True
        assert wired.comment_body().startswith("[big.bin (")
        assert _row(big["id"])["link_sent_at"] is not None

    def test_a_comment_that_reached_a_ticket_since_unlinked_still_records_its_link(
        self, state_backend, seeded_app_both, wired
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)

        def _unlink_during():
            _repo().clear_external_link(row["id"])
            _repo().mark_external_filed(row["id"], external_key="SUP-8")

        wired.before_comment = _unlink_during
        comment = _comment(c, tok, row["id"], expect=1)
        big = _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)

        assert "SUP-7" in (_repo().get_comment(comment["id"])["external_error"] or "")
        linked = _row(big["id"])
        assert linked["link_sent_at"] is not None
        assert linked["external_error"] is None
        r = c.delete(f"/api/issues/{row['id']}/uploads/{big['id']}", headers=_auth(tok))
        assert r.status_code == 409

    def test_a_wordless_reply_whose_only_file_cannot_be_linked_is_not_sent(
        self, state_backend, seeded_app_both, wired, monkeypatch
    ):
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2, body="")
        big = _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)
        past = datetime.now(UTC) - timedelta(seconds=sender._SCREENSHOT_GIVE_UP_SECONDS + 60)
        _backdate_comment(comment["id"], past)
        _backdate_uploads(comment["id"], past)
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: "")

        sender.deliver_comment_after_upload(comment["id"])
        assert wired.ops("comment") == []
        assert "no text" in (_repo().get_comment(comment["id"])["external_error"] or "")
        assert _row(big["id"])["external_error"] == "not in the thread: its comment had no text and was never sent"

    def test_the_reporter_cannot_delete_a_linked_file_while_its_comment_is_on_the_wire(
        self, state_backend, seeded_app_both, wired
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        answers: list[int] = []
        big_id: list[str] = []

        def _delete_during():
            [upload] = _repo().list_comment_uploads(comment["id"])
            big_id.append(upload["id"])
            r = c.delete(f"/api/issues/{row['id']}/uploads/{upload['id']}", headers=_auth(tok))
            answers.append(r.status_code)
            assert r.json()["detail"]["error"] == "upload_in_flight"

        wired.before_comment = _delete_during
        _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)

        assert answers == [409]
        linked = _row(big_id[0])
        assert linked["removed_at"] is None and linked["link_sent_at"] is not None
        assert c.get(_link_path(wired.comment_body())).status_code == 200

    def test_a_file_still_arriving_holds_its_comment_past_the_window_from_the_comment(
        self, state_backend, seeded_app_both, wired
    ):
        _pg_only(state_backend)
        import app.services.support_sender as sender

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        _upload(c, tok, row["id"], comment["id"], name="first.bin", size=WIRE + 1)
        past = datetime.now(UTC) - timedelta(seconds=sender._SCREENSHOT_GIVE_UP_SECONDS + 60)
        _backdate_comment(comment["id"], past)

        assert sender.deliver_comment(_repo().get_comment(comment["id"])) is False
        assert wired.ops("comment") == []

        _backdate_uploads(comment["id"], past)
        assert sender.deliver_comment(_repo().get_comment(comment["id"])) is True
        assert wired.comment_body().startswith("[first.bin (")

    def test_the_thread_reports_the_upload_limit_this_instance_takes(
        self, state_backend, seeded_app_both, wired, monkeypatch
    ):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["max_upload_bytes"] == 50_000_000
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: "")
        assert c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["max_upload_bytes"] == WIRE

    def test_deleting_a_linked_file_is_refused_with_its_own_reason(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _filed(c, tok)
        comment = _comment(c, tok, row["id"], expect=1)
        big = _upload(c, tok, row["id"], comment["id"], name="big.bin", size=WIRE + 1)
        r = c.delete(f"/api/issues/{row['id']}/uploads/{big['id']}", headers=_auth(tok))
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["message"] == (
            "this file has been sent to support as a download link, so deleting it here would not remove a copy they saved"
        )


@PG_ONLY
class TestTheDownloadRoute:
    def _linked(self, client, token, *, name="trace.zip", media="application/zip"):
        row = _filed(client, token)
        comment = _comment(client, token, row["id"], expect=1, body="")
        up = _upload(client, token, row["id"], comment["id"], name=name, size=WIRE + 5, media=media)
        return row, up

    def test_the_link_downloads_without_a_login_as_an_attachment(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, up = self._linked(c, tok)
        path = _link_path(wired.comment_body())
        c.cookies.clear()

        r = c.get(path)
        assert r.status_code == 200, r.text
        assert r.content == b"x" * (WIRE + 5)
        assert r.headers["content-type"] == "application/octet-stream"
        assert r.headers["content-disposition"] == 'attachment; filename="trace.zip"'
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["cache-control"] == "private, no-store"
        assert "sandbox" in r.headers["content-security-policy"]
        assert "set-cookie" not in r.headers

        [entry] = _audit("issue.file_link_download")
        assert entry["resource"] == row["id"]
        assert up["id"] in str(entry["params"])
        assert entry["user_id"] is None

    def test_a_signed_in_caller_gets_the_same_and_no_session_is_written(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        self._linked(c, tok)
        r = c.get(_link_path(wired.comment_body()), headers=_auth(tok))
        assert r.status_code == 200
        assert "set-cookie" not in r.headers
        assert _audit("issue.file_link_download")[0]["user_id"] is None

    @pytest.mark.parametrize(("name", "media"), [("page.html", "text/html"), ("pic.svg", "image/svg+xml")])
    def test_an_html_or_svg_upload_never_renders(self, state_backend, seeded_app_both, wired, name, media):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        self._linked(c, tok, name=name, media=media)
        r = c.get(_link_path(wired.comment_body()))
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/octet-stream"
        assert r.headers["content-disposition"].startswith("attachment;")

    def test_every_refusal_is_the_same_404(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        from app.services import issue_file_links

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, up = self._linked(c, tok)
        _, other = self._linked(c, tok, name="other.zip")
        good = _link_path(wired.ops("comment")[0]["comment"]["body"])
        prefix, issue_id, upload_id, expires, signature = good.rsplit("/", 4)
        assert (issue_id, upload_id) == (row["id"], up["id"])

        expired = issue_file_links.mint(issue_id, upload_id, now=datetime.now(UTC) - timedelta(days=31))
        flipped = ("0" if signature[0] != "0" else "1") + signature[1:]
        refusals = {
            "tampered": f"{prefix}/{issue_id}/{upload_id}/{expires}/{flipped}",
            "expired": urlsplit(expired.url).path,
            "another upload": f"{prefix}/{issue_id}/{other['id']}/{expires}/{signature}",
            "pushed-out expiry": f"{prefix}/{issue_id}/{upload_id}/{int(expires) + 1}/{signature}",
            "not hex": f"{prefix}/{issue_id}/{upload_id}/{expires}/{'z' * 64}",
        }
        answers = {label: c.get(path) for label, path in refusals.items()}
        assert {label: r.status_code for label, r in answers.items()} == dict.fromkeys(refusals, 404)
        assert len({r.text for r in answers.values()}) == 1

        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(
                sa.text("UPDATE issue_comment_uploads SET removed_at = current_timestamp WHERE id = :id"),
                {"id": up["id"]},
            )
        deleted = c.get(good)
        assert deleted.status_code == 404 and deleted.text == next(iter(answers.values())).text
        assert _audit("issue.file_link_download") == []

    def test_bytes_gone_from_disk_is_the_same_404(self, state_backend, seeded_app_both, wired):
        _pg_only(state_backend)
        from app.api.issues import upload_dir

        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row, up = self._linked(c, tok)
        (upload_dir(row["id"]) / up["id"]).unlink()
        r = c.get(_link_path(wired.comment_body()))
        assert r.status_code == 404
        assert r.json()["detail"] == {"error": "issue_not_found", "message": "no such file"}


@PG_ONLY
class TestTheScreenshotLink:
    @pytest.fixture
    def shot(self, state_backend, seeded_app_both, monkeypatch, tmp_path):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: BASE)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _file(c, tok)
        put = c.put(
            f"/api/issues/{row['id']}/screenshot",
            content=PNG,
            headers={**_auth(tok), "Content-Type": "image/png"},
        )
        assert put.status_code == 204, put.text
        return c, tok, row

    def test_the_link_shows_the_png_without_a_login(self, shot):
        from app.services import issue_file_links

        c, _, row = shot
        link = issue_file_links.mint_screenshot(row["id"])
        c.cookies.clear()

        r = c.get(urlsplit(link.url).path)
        assert r.status_code == 200, r.text
        assert r.content == PNG
        assert r.headers["content-type"] == "image/png"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["cache-control"] == "private, no-store"
        assert "sandbox" in r.headers["content-security-policy"]
        assert "set-cookie" not in r.headers
        [entry] = _audit("issue.screenshot_link_view")
        assert entry["resource"] == row["id"] and entry["user_id"] is None

    def test_every_refusal_is_the_same_404(self, shot):
        from app.services import issue_file_links

        c, tok, row = shot
        other = _file(c, tok, title="another report")
        good = urlsplit(issue_file_links.mint_screenshot(row["id"]).url).path
        prefix, issue_id, expires, signature = good.rsplit("/", 3)
        expired = issue_file_links.mint_screenshot(issue_id, now=datetime.now(UTC) - timedelta(days=31))
        flipped = ("0" if signature[0] != "0" else "1") + signature[1:]
        upload_signature = issue_file_links.sign(issue_id, "screenshot", int(expires))
        refusals = {
            "tampered": f"{prefix}/{issue_id}/{expires}/{flipped}",
            "expired": urlsplit(expired.url).path,
            "another report": f"{prefix}/{other['id']}/{expires}/{signature}",
            "pushed-out expiry": f"{prefix}/{issue_id}/{int(expires) + 1}/{signature}",
            "file-link key": f"{prefix}/{issue_id}/{expires}/{upload_signature}",
            "report without a screenshot": urlsplit(issue_file_links.mint_screenshot(other["id"]).url).path,
        }
        answers = {label: c.get(path) for label, path in refusals.items()}
        assert {label: r.status_code for label, r in answers.items()} == dict.fromkeys(refusals, 404)
        assert len({r.text for r in answers.values()}) == 1
        assert _audit("issue.screenshot_link_view") == []


def test_a_bad_signature_is_404_on_either_backend(seeded_app_both):
    c = seeded_app_both["client"]
    for path in (
        f"/api/issue-file-links/iss_0123456789abcdef/u1/9999999999/{'0' * 64}",
        f"/api/issue-screenshot-links/iss_0123456789abcdef/9999999999/{'0' * 64}",
    ):
        r = c.get(path)
        assert r.status_code == 404
        assert r.json()["detail"] == {"error": "issue_not_found", "message": "no such file"}
