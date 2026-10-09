"""Files a REPORTER attaches to their own comment — step 2, end to end.

The direction that did not exist: until now the only upload either side ever
carried was the filing screenshot, captured by the report dialog and sent on
``op: "file"``. A reporter answering a support question with a picture could
only describe it.

**Nothing here sends anything to the tracker.** That is step 3. What this
covers is the complete resting place step 2 is meant to be: the file uploads,
it is served back on the reporter's own thread, and support never learns of
it. Each refusal below is one a browser would otherwise discover by spending a
3 MB request on it, or one that would leak a file across reports.

The three that are not about convenience:

* **The content type is the CSRF defence.** A cross-origin HTML form can only
  produce a simple request, whose ``Content-Type`` is one of three form
  encodings — so refusing anything but ``application/octet-stream`` is what
  puts this request outside what a form can forge. A test that let a form
  encoding through would silently retire the whole argument.
* **The lookup is scoped to the report the caller was authorized for.**
  Reaching another report's file by naming its id is the one failure here
  that is a data leak rather than a missing picture.
* **The media type is a browser instruction chosen by whoever picked the
  file.** Only the allowlisted image types survive as themselves; everything
  else is handed back as a download, ``image/svg+xml`` included.
"""

from __future__ import annotations

import base64

import pytest
import sqlalchemy as sa

#: A one-pixel PNG, so the bytes that come back are comparable.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


PG_ONLY = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _octet(token: str) -> dict:
    return {**_auth(token), "Content-Type": "application/octet-stream"}


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


def _report(client, token: str, title: str = "The chart axis is inverted") -> dict:
    r = client.post("/api/issues", json={"title": title}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _comment(client, token: str, issue_id: str, *, expect: int = 1, body: str = "here is what I see") -> dict:
    r = client.post(
        f"/api/issues/{issue_id}/comments",
        json={"body": body, "attachment_count": expect},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, token, issue_id, comment_id, *, name="console.png", media="image/png", data=PNG):
    return client.post(
        f"/api/issues/{issue_id}/comments/{comment_id}/uploads?filename={name}&media_type={media}",
        content=data,
        headers=_octet(token),
    )


@PG_ONLY
class TestTheRoundTrip:
    def test_a_file_uploads_and_comes_back(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])

        up = _upload(c, tok, row["id"], comment["id"])
        assert up.status_code == 201, up.text
        assert up.json()["filename"] == "console.png"
        assert up.json()["size_bytes"] == len(PNG)

        got = c.get(f"/api/issues/{row['id']}/uploads/{up.json()['id']}", headers=_auth(tok))
        assert got.status_code == 200, got.text
        assert got.content == PNG
        assert got.headers["content-type"].startswith("image/png")
        assert got.headers["x-content-type-options"] == "nosniff"
        assert got.headers["content-disposition"] == 'inline; filename="console.png"'

    def test_the_thread_carries_the_rows(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """``list_comments`` is what the strip under a comment is built from,
        and it returned no attachments of any kind before this change."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        _upload(c, tok, row["id"], comment["id"], name="a.png")
        _upload(c, tok, row["id"], comment["id"], name="b.log", media="text/plain")

        thread = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()
        assert [u["filename"] for u in thread["comments"][0]["uploads"]] == ["a.png", "b.log"]

    def test_a_comment_with_no_uploads_still_has_the_key(self, state_backend, seeded_app_both):
        """Empty rather than absent, on BOTH paths — the POST's own response
        and the thread read. A key that exists on one and not the other is
        how a renderer acquires a branch."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        posted = _comment(c, tok, row["id"], expect=0)
        assert posted["uploads"] == []
        thread = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()
        assert thread["comments"][0]["uploads"] == []

    def test_two_files_may_share_a_name(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """No uniqueness beyond the primary key: a person attaching
        ``screenshot.png`` twice is a thing people do."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        first = _upload(c, tok, row["id"], comment["id"], name="screenshot.png")
        second = _upload(c, tok, row["id"], comment["id"], name="screenshot.png")
        assert first.status_code == 201 and second.status_code == 201
        assert first.json()["id"] != second.json()["id"]


@PG_ONLY
class TestTheContentTypeIsTheCsrfDefence:
    """A cross-origin HTML form can only send one of three encodings, and
    none of them is this one. Each row below is a form's whole vocabulary."""

    @pytest.mark.parametrize(
        "content_type",
        ["multipart/form-data; boundary=x", "application/x-www-form-urlencoded", "text/plain", "image/png", ""],
    )
    def test_anything_a_form_could_send_is_refused(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch, content_type
    ):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        r = c.post(
            f"/api/issues/{row['id']}/comments/{comment['id']}/uploads?filename=a.png",
            content=PNG,
            headers={**_auth(tok), "Content-Type": content_type} if content_type else _auth(tok),
        )
        assert r.status_code == 415, r.text
        assert r.json()["detail"]["error"] == "unsupported_content_type"

    def test_image_png_is_refused_although_the_file_IS_a_png(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """The transport type is fixed rather than "the file's own type", and
        this is why: ``text/plain`` IS form-encodable, so accepting the
        browser's declared type would hand a plain-text log upload exactly
        the shape the CSRF argument rules out. The file's type travels as a
        query parameter, where it is data."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        r = c.post(
            f"/api/issues/{row['id']}/comments/{comment['id']}/uploads?filename=a.png",
            content=PNG,
            headers={**_auth(tok), "Content-Type": "image/png"},
        )
        assert r.status_code == 415, r.text


class TestTheLimits:
    def test_the_user_guide_names_the_same_limit_the_refusal_does(self):
        from pathlib import Path

        from app.api.issues import _MAX_LINKED_UPLOAD_BYTES
        from app.services.issue_file_links import size_in_mb
        from src.models.issue_reports import WIRE_UPLOAD_MAX_BYTES as _MAX_UPLOAD_BYTES

        text = (Path(__file__).resolve().parents[2] / "app" / "user_docs" / "troubleshooting.md").read_text(
            encoding="utf-8"
        )
        assert f"Each file can be up to {size_in_mb(_MAX_LINKED_UPLOAD_BYTES)} MB." in text
        assert f"A file over {size_in_mb(_MAX_UPLOAD_BYTES)} MB reaches support as a" in text

    @PG_ONLY
    def test_with_no_https_public_url_a_file_over_the_wire_cap_is_refused_naming_it(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: "")
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        from src.models.issue_reports import WIRE_UPLOAD_MAX_BYTES as _MAX_UPLOAD_BYTES

        r = _upload(c, tok, row["id"], comment["id"], data=b"x" * (_MAX_UPLOAD_BYTES + 1))
        assert r.status_code == 413, r.text
        detail = r.json()["detail"]
        assert detail["error"] == "upload_too_large"
        assert detail["message"] == "that file is over 3.5 MB, too large to attach here"
        assert "hint" not in detail

    @PG_ONLY
    def test_an_http_public_url_does_not_raise_the_cap(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: "http://agnes.example.com")
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        from src.models.issue_reports import WIRE_UPLOAD_MAX_BYTES as _MAX_UPLOAD_BYTES

        r = _upload(c, tok, row["id"], comment["id"], data=b"x" * (_MAX_UPLOAD_BYTES + 1))
        assert r.status_code == 413, r.text

    @PG_ONLY
    def test_with_an_https_public_url_a_file_up_to_50_mb_is_accepted_and_one_byte_more_is_refused(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: "https://agnes.example.com")
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)
        from app.api.issues import _MAX_LINKED_UPLOAD_BYTES

        assert _MAX_LINKED_UPLOAD_BYTES == 50_000_000
        at_cap = _upload(c, tok, row["id"], comment["id"], name="capture.mp4", data=b"x" * _MAX_LINKED_UPLOAD_BYTES)
        assert at_cap.status_code == 201, at_cap.text
        assert at_cap.json()["size_bytes"] == _MAX_LINKED_UPLOAD_BYTES

        over = _upload(c, tok, row["id"], comment["id"], name="bigger.mp4", data=b"x" * (_MAX_LINKED_UPLOAD_BYTES + 1))
        assert over.status_code == 413, over.text
        detail = over.json()["detail"]
        assert detail["error"] == "upload_too_large"
        assert detail["message"] == "that file is over 50 MB, too large to attach here"
        assert "hint" not in detail

    @PG_ONLY
    def test_the_sixth_file_on_one_comment_is_refused(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        from app.api.issues import _MAX_UPLOADS_PER_COMMENT

        row = _report(c, tok)
        comment = _comment(c, tok, row["id"], expect=_MAX_UPLOADS_PER_COMMENT)
        for i in range(_MAX_UPLOADS_PER_COMMENT):
            assert _upload(c, tok, row["id"], comment["id"], name=f"f{i}.png").status_code == 201
        over = _upload(c, tok, row["id"], comment["id"], name="one-too-many.png")
        assert over.status_code == 400, over.text
        assert over.json()["detail"]["error"] == "too_many_uploads"

    @PG_ONLY
    def test_an_empty_body_is_refused(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        r = _upload(c, tok, row["id"], comment["id"], data=b"")
        assert r.status_code == 400 and r.json()["detail"]["error"] == "empty_upload"

    @PG_ONLY
    def test_attachment_count_is_optional_and_capped(self, state_backend, seeded_app_both):
        """The default of ``0`` is what keeps three non-web callers working;
        the ceiling is what stops a client announcing a number no upload
        route would ever satisfy and parking its own comment."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        bare = c.post(f"/api/issues/{row['id']}/comments", json={"body": "no files"}, headers=_auth(tok))
        assert bare.status_code == 201, bare.text
        too_many = c.post(
            f"/api/issues/{row['id']}/comments",
            json={"body": "lying", "attachment_count": 99},
            headers=_auth(tok),
        )
        assert too_many.status_code == 422, too_many.text


@PG_ONLY
class TestACommentThatIsOnlyFiles:
    """A reporter answering with nothing but a PDF: the file is the message.

    What announces the file is ``attachment_count``, the same field the send
    queue already reads, because the files arrive on later requests and this
    route never sees them."""

    def test_no_text_is_accepted_when_a_file_is_announced(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        for body in ("", "   \n\t"):
            # Stored empty, not as the whitespace that arrived.
            assert _comment(c, tok, row["id"], body=body)["body"] == ""

    def test_no_text_and_no_file_is_still_refused(self, state_backend, seeded_app_both):
        """The CLI and MCP callers send ``{body}`` alone; for them nothing
        changes."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        for payload in ({"body": ""}, {"body": "  "}, {"body": "", "attachment_count": 0}):
            r = c.post(f"/api/issues/{row['id']}/comments", json=payload, headers=_auth(tok))
            assert r.status_code == 400, (payload, r.text)
            assert r.json()["detail"]["error"] == "missing_body"

    def test_a_stranger_gets_404_whatever_the_body(self, state_backend, seeded_app_both):
        """The ownership check runs before the relaxed body check, so a blank
        body cannot be used to tell a report that exists from one that does
        not."""
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        from src.repositories import issue_reports_repo

        theirs = issue_reports_repo().create(
            title="somebody else's report",
            body=None,
            kind="bug",
            created_by="other-user",
            created_by_email=None,
            source_surface="web",
            page_url=None,
            context=None,
        )
        for payload in ({"body": ""}, {"body": "", "attachment_count": 1}, {"body": "hi"}):
            r = c.post(
                f"/api/issues/{theirs['id']}/comments",
                json=payload,
                headers=_auth(seeded_app_both["analyst_token"]),
            )
            assert r.status_code == 404, (payload, r.text)

    def test_the_thread_carries_it_with_its_file(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"], body="")
        assert _upload(c, tok, row["id"], comment["id"], name="invoice.pdf", media="application/pdf").status_code == 201

        (only,) = c.get(f"/api/issues/{row['id']}", headers=_auth(tok)).json()["comments"]
        assert only["body"] == ""
        assert [u["filename"] for u in only["uploads"]] == ["invoice.pdf"]


@PG_ONLY
class TestWhoMayAttach:
    def test_an_admin_may_attach_to_their_own_reply(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """The rule is ``_owned_or_admin``, NOT ``put_screenshot``'s
        owner-only. That rule does not generalise: a screenshot of the page
        the reporter saw is a claim about their session and an admin cannot
        make it for them; a file from a picker carries no such claim. The
        admin comment gate widened on 2026-09-22 and the file follows the
        words."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c = seeded_app_both["client"]
        analyst, admin = seeded_app_both["analyst_token"], seeded_app_both["admin_token"]
        row = _report(c, analyst)
        reply = _comment(c, admin, row["id"])
        assert reply["author_kind"] == "admin"
        assert _upload(c, admin, row["id"], reply["id"]).status_code == 201

    def test_a_stranger_cannot_attach_to_a_report_they_cannot_see(self, state_backend, seeded_app_both):
        """404 rather than 403, like every other ownership refusal here: ids
        must not be probeable."""
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        from src.repositories import issue_reports_repo

        theirs = issue_reports_repo().create(
            title="somebody else's report",
            body=None,
            kind="bug",
            created_by="other-user",
            created_by_email=None,
            source_surface="web",
            page_url=None,
            context=None,
        )
        r = _upload(c, seeded_app_both["analyst_token"], theirs["id"], "isc_whatever")
        assert r.status_code == 404, r.text

    def test_a_file_cannot_be_put_on_somebody_elses_comment(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """Narrower than the gate, and it follows from the same sentence: a
        comment's ``author_kind`` is what says whose its files are, so
        attaching to a comment somebody else wrote would attribute the file
        to them. An admin may reply and attach to THEIR OWN reply; they may
        not drop a file into the reporter's words."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c = seeded_app_both["client"]
        analyst, admin = seeded_app_both["analyst_token"], seeded_app_both["admin_token"]
        row = _report(c, analyst)
        reporters_own = _comment(c, analyst, row["id"])
        r = _upload(c, admin, row["id"], reporters_own["id"])
        assert r.status_code == 404, r.text
        assert r.json()["detail"]["error"] == "comment_not_found"

    def test_a_comment_from_another_report_is_refused(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """The comment has to belong to the report in the path, or the
        authorization was done against a report that has nothing to do with
        where the file lands."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        here, there = _report(c, tok), _report(c, tok, title="a second report")
        elsewhere = _comment(c, tok, there["id"])
        r = _upload(c, tok, here["id"], elsewhere["id"])
        assert r.status_code == 404, r.text


@PG_ONLY
class TestServing:
    def _stored(self, c, tok, tmp_path, monkeypatch, **over):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        up = _upload(c, tok, row["id"], comment["id"], **over)
        assert up.status_code == 201, up.text
        return row, up.json()

    def test_another_reports_upload_is_not_reachable_by_id(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """The lookup is scoped to the report the caller was authorized for.
        This is the one failure here that leaks data rather than a picture,
        and the two reports share ONE reporter, so it exercises the
        repository's scoping rather than the ownership gate."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        holder, upload = self._stored(c, tok, tmp_path, monkeypatch)
        other = _report(c, tok, title="a second report")
        assert other["id"] != holder["id"]
        assert c.get(f"/api/issues/{other['id']}/uploads/{upload['id']}", headers=_auth(tok)).status_code == 404

    def test_another_users_upload_is_refused_and_an_admin_reads_it(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        c = seeded_app_both["client"]
        analyst, admin = seeded_app_both["analyst_token"], seeded_app_both["admin_token"]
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
        # Written through the repository, because the route would (rightly)
        # refuse either of these callers on somebody else's report.
        from app.api.issues import upload_dir, upload_rel_path

        comment = repo.add_comment(
            theirs["id"], author_id="other-user", author_email=None, author_kind="reporter", body="mine"
        )
        target = upload_dir(theirs["id"])
        target.mkdir(parents=True, exist_ok=True)
        (target / "abc123").write_bytes(PNG)
        repo.create_upload(
            upload_id="abc123",
            comment_id=comment["id"],
            issue_id=theirs["id"],
            filename="theirs.png",
            media_type="image/png",
            size_bytes=len(PNG),
            stored_path=upload_rel_path(theirs["id"], "abc123"),
            max_uploads=5,
        )

        url = f"/api/issues/{theirs['id']}/uploads/abc123"
        assert c.get(url, headers=_auth(analyst)).status_code == 404
        assert c.get(url, headers=_auth(admin)).status_code == 200

    @pytest.mark.parametrize(
        ("media", "name"),
        [("image/svg+xml", "evil.svg"), ("text/html", "evil.html"), ("application/pdf", "report.pdf")],
    )
    def test_a_non_allowlisted_type_is_a_download_and_never_typed_inline(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch, media, name
    ):
        """A media type is a browser instruction chosen by whoever picked the
        file. ``image/svg+xml`` is deliberately absent from the allowlist: an
        SVG is a document that can carry script, and serving one inline on
        this origin would hand that script the reporter's session."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        _, upload = self._stored(c, tok, tmp_path, monkeypatch, media=media, name=name)
        got = c.get(f"/api/issues/{upload['issue_id']}/uploads/{upload['id']}", headers=_auth(tok))
        assert got.status_code == 200, got.text
        assert got.headers["content-type"].startswith("application/octet-stream")
        assert got.headers["content-disposition"].startswith("attachment;")

    def test_an_unknown_upload_id_is_404(self, state_backend, seeded_app_both):
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        assert c.get(f"/api/issues/{row['id']}/uploads/deadbeef", headers=_auth(tok)).status_code == 404

    def test_a_traversal_id_never_reaches_the_filesystem(self, state_backend, seeded_app_both):
        """The id is minted by this module and re-validated where it is
        appended to a directory — "another layer validated it" is exactly the
        implicit coupling the security playbook says not to rely on."""
        _pg_only(state_backend)
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        # Percent-encoded, because a BARE ``..`` never reaches the server at
        # all: every HTTP client resolves it out of the path first, so a probe
        # spelled that way tests the client and passes for the wrong reason.
        for probe in ("..%2F..%2Fetc%2Fpasswd", "%2e%2e%2f", "%2e%2e"):
            got = c.get(f"/api/issues/{row['id']}/uploads/{probe}", headers=_auth(tok))
            assert got.status_code == 404, got.text


@PG_ONLY
class TestStorageLayout:
    def test_uploads_live_beside_inbound_attachments_never_in_them(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """Separate directory, separate table, separate route segment. Sharing
        the directory would let an id minted here collide with a tracker id
        and serve the wrong file under the right authorization."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        up = _upload(c, tok, row["id"], comment["id"]).json()

        from app.api.issues import attachment_dir, upload_dir

        assert (upload_dir(row["id"]) / up["id"]).is_file()
        assert upload_dir(row["id"]) != attachment_dir(row["id"])
        assert not (attachment_dir(row["id"]) / up["id"]).exists()

    def test_no_part_file_survives_a_successful_upload(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """Published atomically, like ``put_screenshot``: a reader holding the
        path sees a whole file or nothing."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        _upload(c, tok, row["id"], comment["id"])

        from app.api.issues import upload_dir

        assert [p.name for p in upload_dir(row["id"]).iterdir() if p.name.endswith(".part")] == []


@PG_ONLY
class TestTheCapIsDecidedInTheDatabase:
    """The count and the insert are one transaction, under the comment's own
    row lock.

    They used to be two: the route counted, then `create_upload` inserted, and
    two uploads landing together both read four files and both wrote one more.
    A scripted caller is all it takes — the browser is sequential — and the
    result is a comment carrying more files than any surface will send.

    The race itself cannot be staged deterministically here, so what is
    asserted is the contract that makes the race impossible: the repository,
    not the route, is what refuses, and it refuses by returning ``None``.
    """

    def test_the_repository_refuses_past_the_cap(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"], expect=2)

        from app.api.issues import upload_rel_path
        from src.repositories import issue_reports_repo

        repo = issue_reports_repo()

        def write(n: str, cap: int):
            return repo.create_upload(
                upload_id=n,
                comment_id=comment["id"],
                issue_id=row["id"],
                filename=f"{n}.png",
                media_type="image/png",
                size_bytes=len(PNG),
                stored_path=upload_rel_path(row["id"], n),
                max_uploads=cap,
            )

        assert write("aaa", 2) is not None
        assert write("bbb", 2) is not None
        # The third is refused by the repository, not by a check upstream of
        # it — which is the whole point: an upstream check can be outrun.
        assert write("ccc", 2) is None

    def test_a_refused_upload_leaves_no_file_behind(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """The bytes are on disk before the row exists, so the route has to
        take them back off when the row is refused. Otherwise a comment at its
        cap accumulates orphan files nothing points at."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        from app.api.issues import _MAX_UPLOADS_PER_COMMENT, upload_dir

        row = _report(c, tok)
        comment = _comment(c, tok, row["id"], expect=_MAX_UPLOADS_PER_COMMENT)
        for i in range(_MAX_UPLOADS_PER_COMMENT):
            assert _upload(c, tok, row["id"], comment["id"], name=f"f{i}.png").status_code == 201
        assert _upload(c, tok, row["id"], comment["id"], name="over.png").status_code == 400
        assert len(list(upload_dir(row["id"]).iterdir())) == _MAX_UPLOADS_PER_COMMENT

    def test_an_oversized_upload_leaves_no_file_behind(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """The body is streamed straight into the `.part` file, so the refusal
        happens with a partial file already written — inside the publish
        context manager, which is what unlinks it."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        from app.api.issues import upload_dir
        from src.models.issue_reports import WIRE_UPLOAD_MAX_BYTES as _MAX_UPLOAD_BYTES

        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        assert _upload(c, tok, row["id"], comment["id"], data=b"x" * (_MAX_UPLOAD_BYTES + 1)).status_code == 413
        target = upload_dir(row["id"])
        assert not target.exists() or list(target.iterdir()) == []


@PG_ONLY
class TestBothServeRoutesAnswerAlike:
    def test_the_two_routes_emit_the_same_security_headers(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """The inbound and outbound serve routes share one function, and this
        is what says so from the outside. The allowlist, `nosniff`, the CSP
        and the framing rule are one contract about files chosen by people
        outside this instance; two hand-kept copies is how the next hardening
        reaches one of them.
        """
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        comment = _comment(c, tok, row["id"])
        mine = _upload(c, tok, row["id"], comment["id"]).json()

        from app.api.issues import attachment_dir
        from src.repositories import issue_reports_repo

        # An inbound attachment on the same report. Written straight into the
        # table rather than through a staged tracker push: the only writer is
        # `apply_external_change`, and standing that whole path up here would
        # make a test about two response header sets depend on the inbound
        # contract. The sibling suite
        # (tests/db_pg/test_issue_comment_attachments_pg.py) covers the real
        # path.
        repo = issue_reports_repo()
        theirs = repo.add_comment(
            row["id"],
            author_id=None,
            author_email=None,
            author_kind="support",
            body="here is what I see",
        )
        target = attachment_dir(row["id"])
        target.mkdir(parents=True, exist_ok=True)
        (target / "26793").write_bytes(PNG)
        with repo._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO issue_comment_attachments
                      (id, comment_id, issue_id, external_attachment_id, filename, media_type, size_bytes,
                       stored_path, created_at)
                    VALUES (:id, :comment_id, :issue_id, '26793', 'console.png', 'image/png', :size,
                            :stored_path, current_timestamp)
                    """
                ),
                {
                    "id": "ica_headers",
                    "comment_id": theirs["id"],
                    "issue_id": row["id"],
                    "size": len(PNG),
                    "stored_path": f"issues/{row['id']}/attachments/26793",
                },
            )

        inbound = c.get(f"/api/issues/{row['id']}/attachments/26793", headers=_auth(tok))
        outbound = c.get(f"/api/issues/{row['id']}/uploads/{mine['id']}", headers=_auth(tok))
        assert inbound.status_code == 200 and outbound.status_code == 200

        keys = (
            "x-content-type-options",
            "x-frame-options",
            "cache-control",
            "content-security-policy",
            "content-type",
        )
        assert {k: inbound.headers[k] for k in keys} == {k: outbound.headers[k] for k in keys}


@PG_ONLY
class TestTheScreenshotRouteStreamsToo:
    """The sibling this PR's own streaming fix left behind.

    ``put_screenshot`` read the entire body into memory before it could check
    one byte against the cap, so a refusal cost as much as an accepted capture
    and the cap bounded what was STORED rather than what was held — the
    identical defect class fixed one route away in the same file. Swept and
    fixed here rather than filed (adversarial review, #2730).
    """

    def _png_headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}", "Content-Type": "image/png"}

    def test_a_valid_screenshot_still_round_trips(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        put = c.put(f"/api/issues/{row['id']}/screenshot", content=PNG, headers=self._png_headers(tok))
        assert put.status_code == 204, put.text
        got = c.get(f"/api/issues/{row['id']}/screenshot", headers=_auth(tok))
        assert got.status_code == 200 and got.content == PNG

    def test_a_non_png_is_refused_and_leaves_the_previous_one_intact(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        """The refusal now happens mid-stream, with a partial file already
        written — so what matters is that the reporter's existing screenshot
        survives it rather than being replaced by half a rejected upload."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        assert (
            c.put(f"/api/issues/{row['id']}/screenshot", content=PNG, headers=self._png_headers(tok)).status_code == 204
        )

        bad = c.put(
            f"/api/issues/{row['id']}/screenshot", content=b"GIF89a" + b"x" * 100, headers=self._png_headers(tok)
        )
        assert bad.status_code == 400 and bad.json()["detail"]["error"] == "screenshot_not_png"
        still = c.get(f"/api/issues/{row['id']}/screenshot", headers=_auth(tok))
        assert still.content == PNG, "a refused upload must not take the good screenshot with it"

    def test_a_body_too_short_to_be_a_png_is_refused(self, state_backend, seeded_app_both, tmp_path, monkeypatch):
        """Shorter than the magic number, so the per-chunk test never fires —
        which is why the check runs once more after the stream ends."""
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        row = _report(c, tok)
        for body in (b"", b"\x89PNG"):
            r = c.put(f"/api/issues/{row['id']}/screenshot", content=body, headers=self._png_headers(tok))
            assert r.status_code == 400, r.text
            assert r.json()["detail"]["error"] == "screenshot_not_png"

    def test_an_oversized_screenshot_is_refused_and_leaves_no_file(
        self, state_backend, seeded_app_both, tmp_path, monkeypatch
    ):
        _pg_only(state_backend)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
        from app.api.issues import _MAX_SCREENSHOT_BYTES, _screenshot_dir

        row = _report(c, tok)
        oversized = PNG + b"x" * _MAX_SCREENSHOT_BYTES
        r = c.put(f"/api/issues/{row['id']}/screenshot", content=oversized, headers=self._png_headers(tok))
        assert r.status_code == 413, r.text
        target = _screenshot_dir(row["id"])
        assert not target.exists() or [p.name for p in target.iterdir()] == []
