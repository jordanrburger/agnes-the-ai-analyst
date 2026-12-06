from __future__ import annotations

import pytest

from tests.helpers.unsafe_urls import UNSAFE_DESTINATIONS

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
BAD_PNG = b"\xff\xd8\xff" + b"\x00" * 16  # JPEG magic, not PNG


pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_report_then_mine_then_show(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.post(
        "/api/issues",
        json={
            "title": "Tables render raw",
            "body": "while streaming",
            "kind": "bug",
            "page_url": "/chat?session=abc",
            "context": {"user_agent": "UA", "recent_errors": []},
        },
        headers=tok,
    )
    assert r.status_code == 201, r.text
    row = r.json()
    assert row["status"] == "open" and row["source_surface"] == "web"
    assert row["context_json"]["app_version"] and "request_id" in row["context_json"]
    assert row["context_json"]["user_agent"] == "UA"

    mine = c.get("/api/issues/mine", headers=tok).json()
    assert mine["count"] == 1 and mine["data"][0]["id"] == row["id"] and mine["truncated"] is None

    show = c.get(f"/api/issues/{row['number']}", headers=tok).json()
    assert show["id"] == row["id"] and show["comments"] == []


def test_validation_errors_are_typed(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    assert c.post("/api/issues", json={"title": "   "}, headers=tok).json()["detail"]["error"] == "missing_title"

    bad_kind = c.post("/api/issues", json={"title": "x", "kind": "nope"}, headers=tok)
    assert bad_kind.status_code == 422

    # Every string LEAF is capped to 300 chars server-side, so a single huge
    # string does not trip the 32 KB ceiling — the volume has to survive
    # truncation: 64 keys (the dict cap) x a 50-item list (the list cap) of
    # 300-char strings each is ~960 KB even after every leaf is capped.
    big = {"title": "x", "context": {f"k{i}": ["a" * 300 for _ in range(50)] for i in range(64)}}
    assert c.post("/api/issues", json=big, headers=tok).json()["detail"]["error"] == "context_too_large"


def test_owner_boundary_is_404_not_403(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    theirs = issue_reports_repo().create(
        title="theirs",
        body=None,
        kind="bug",
        created_by="other-user",
        created_by_email="deleted@example.test",
        source_surface="web",
        page_url=None,
        context=None,
    )
    assert c.get(f"/api/issues/{theirs['id']}", headers=_auth(seeded_app_both["analyst_token"])).status_code == 404
    admin = c.get(f"/api/issues/{theirs['id']}", headers=_auth(seeded_app_both["admin_token"]))
    assert admin.status_code == 200
    assert admin.json()["created_by_deleted"] is True
    assert admin.json()["created_by_email"] == "deleted@example.test"
    put = c.put(
        f"/api/issues/{theirs['id']}/screenshot",
        content=PNG,
        headers={**_auth(seeded_app_both["analyst_token"]), "Content-Type": "image/png"},
    )
    assert put.status_code == 404


def test_screenshot_roundtrip_and_png_check(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    tmp_path = seeded_app_both["data_dir"]

    row = c.post("/api/issues", json={"title": "x"}, headers=tok).json()

    bad = c.put(f"/api/issues/{row['id']}/screenshot", content=BAD_PNG, headers={**tok, "Content-Type": "image/png"})
    assert bad.status_code == 400 and bad.json()["detail"]["error"] == "screenshot_not_png"

    ok = c.put(f"/api/issues/{row['id']}/screenshot", content=PNG, headers={**tok, "Content-Type": "image/png"})
    assert ok.status_code == 204
    assert (tmp_path / "issues" / row["id"] / "screenshot.png").read_bytes() == PNG

    got = c.get(f"/api/issues/{row['id']}/screenshot", headers=tok)
    assert got.status_code == 200 and got.headers["content-type"].startswith("image/png")
    assert "frame-ancestors" in got.headers.get("content-security-policy", "")

    assert (
        c.get(f"/api/issues/{row['id']}/screenshot", headers=_auth(seeded_app_both["admin_token"])).status_code == 200
    )


def test_screenshot_too_large_is_refused(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = c.post("/api/issues", json={"title": "x"}, headers=tok).json()

    oversized = b"\x89PNG\r\n\x1a\n" + b"\x00" * (3 * 1024 * 1024 + 1)
    resp = c.put(f"/api/issues/{row['id']}/screenshot", content=oversized, headers={**tok, "Content-Type": "image/png"})
    assert resp.status_code == 413 and resp.json()["detail"]["error"] == "screenshot_too_large"


def test_comments_and_resolve(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok, adm = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    row = c.post("/api/issues", json={"title": "x"}, headers=tok).json()

    mine = c.post(f"/api/issues/{row['id']}/comments", json={"body": "more detail"}, headers=tok).json()
    theirs = c.post(f"/api/issues/{row['id']}/comments", json={"body": "on it"}, headers=adm).json()
    assert (mine["author_kind"], theirs["author_kind"]) == ("reporter", "admin")
    assert (mine["author_display_name"], theirs["author_display_name"]) == ("Analyst", "Admin")
    assert (mine["author_deleted"], theirs["author_deleted"]) == (False, False)

    assert c.get("/api/admin/issues", headers=adm).json()["count"] >= 1

    done = c.post(f"/api/admin/issues/{row['id']}/resolve", json={"resolution_note": "fixed"}, headers=adm)
    assert done.status_code == 200 and done.json()["status"] == "resolved"

    again = c.post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=adm)
    assert again.status_code == 409 and again.json()["detail"]["error"] == "already_resolved"

    assert [
        (x["body"], x["author_display_name"]) for x in c.get(f"/api/issues/{row['id']}", headers=tok).json()["comments"]
    ] == [("more detail", "Analyst"), ("on it", "Admin")]


def test_resolve_of_an_unknown_issue_is_a_404(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    resp = seeded_app_both["client"].post(
        "/api/admin/issues/iss_nope/resolve", json={}, headers=_auth(seeded_app_both["admin_token"])
    )
    assert resp.status_code == 404 and resp.json()["detail"]["error"] == "issue_not_found"


def test_queue_filters_on_status_and_refuses_unknown_status(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok, adm = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )

    first = c.post("/api/issues", json={"title": "one"}, headers=tok).json()
    c.post("/api/issues", json={"title": "two"}, headers=tok)
    c.post(f"/api/admin/issues/{first['id']}/resolve", json={}, headers=adm)

    open_items = c.get("/api/admin/issues?status=open", headers=adm).json()["data"]
    assert [i["title"] for i in open_items] == ["two"]

    resolved_items = c.get("/api/admin/issues?status=resolved", headers=adm).json()["data"]
    assert [i["title"] for i in resolved_items] == ["one"]

    bad_status = c.get("/api/admin/issues?status=nope", headers=adm)
    assert bad_status.status_code == 400 and bad_status.json()["detail"]["error"] == "invalid_status"


def test_queue_response_model_serializes_the_full_row(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok, adm = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )

    created = c.post(
        "/api/issues",
        json={"title": "Response model row", "body": "detail", "kind": "bug"},
        headers=tok,
    ).json()
    c.post(f"/api/issues/{created['id']}/comments", json={"body": "a reply"}, headers=tok)

    resp = c.get("/api/admin/issues?status=all", headers=adm)
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["data"] if r["id"] == created["id"])
    assert isinstance(resp.json()["categorizes"], bool)
    assert isinstance(resp.json()["mirror_gap"], list)

    for field in (
        "id",
        "number",
        "title",
        "body",
        "kind",
        "status",
        "created_by",
        "created_by_email",
        "source_surface",
        "page_url",
        "context_json",
        "screenshot_path",
        "created_at",
        "updated_at",
        "last_activity_at",
        "resolved_at",
        "resolved_by",
        "resolution_note",
        "webhook_delivered_at",
        "external_key",
        "external_filed_at",
        "external_error",
        "external_category",
        "external_updated_at",
        "next_attempt_at",
        "external_attempts",
        "screenshot_expected",
        "removed_attachment_ids",
        "comment_count",
    ):
        assert field in row, f"IssueQueueRow dropped {field!r} from the response"

    assert row["title"] == "Response model row"
    assert row["body"] == "detail"
    assert row["status"] == "open"
    assert row["comment_count"] == 1
    assert row["external_key"] is None
    assert isinstance(row["context_json"], dict)


def test_mine_response_model_matches_the_repo_row(state_backend, seeded_app_both):
    """``/api/issues/mine`` gained ``response_model=IssueQueueEnvelope`` — pin
    that the typed row still carries every field the untyped dict did, by
    diffing it against ``IssueQueueRow`` applied directly to the repo's own
    row for the same report."""
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    import json

    from app.api.issues import IssueQueueRow
    from src.repositories import issue_reports_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    created = c.post(
        "/api/issues",
        json={"title": "Typed mine row", "body": "detail", "kind": "bug"},
        headers=tok,
    ).json()
    c.post(f"/api/issues/{created['id']}/comments", json={"body": "a reply"}, headers=tok)

    resp = c.get("/api/issues/mine?status=all", headers=tok)
    assert resp.status_code == 200, resp.text
    envelope = resp.json()
    assert isinstance(envelope["categorizes"], bool)
    typed_row = next(r for r in envelope["data"] if r["id"] == created["id"])

    raw_row = next(r for r in issue_reports_repo().list_for_user("analyst1", status=None) if r["id"] == created["id"])
    assert set(typed_row) == set(raw_row)
    expected = json.loads(IssueQueueRow(**raw_row).model_dump_json())
    assert typed_row == expected


def test_awaiting_customer_is_filterable_and_does_not_fall_out_of_the_open_view(state_backend, seeded_app_both):
    """`awaiting_customer` is the state that asks the REPORTER to act, so the
    view they actually look at must show it.

    The filter is exact equality, so `status=open` alone would drop a report
    the tracker parked on its reporter out of the default list and tell them
    nothing. `active` is the token the Open tab and the CLI defaults send: not
    a stored value, just "not resolved". The exact-equality tokens still work,
    including on the new status.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from datetime import UTC, datetime

    from src.repositories import issue_reports_repo

    c, tok, adm = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )

    c.post("/api/issues", json={"title": "still open"}, headers=tok)
    parked = c.post("/api/issues", json={"title": "parked on the reporter"}, headers=tok).json()
    done = c.post("/api/issues", json={"title": "done"}, headers=tok).json()

    c.post(f"/api/admin/issues/{done['id']}/resolve", json={}, headers=adm)
    issue_reports_repo().apply_external_change(
        parked["id"],
        status="awaiting_customer",
        external_category="Technical issues",
        external_updated_at=datetime.now(UTC),
        comments=[],
        external_key="SUP-901",
    )

    def titles(url: str, headers: dict) -> set[str]:
        return {row["title"] for row in c.get(url, headers=headers).json()["data"]}

    assert titles("/api/issues/mine?status=active", tok) == {"still open", "parked on the reporter"}
    assert titles("/api/issues/mine?status=open", tok) == {"still open"}
    assert titles("/api/issues/mine?status=awaiting_customer", tok) == {"parked on the reporter"}
    assert titles("/api/issues/mine?status=all", tok) == {"still open", "parked on the reporter", "done"}
    assert titles("/api/issues/mine?status=open&status=awaiting_customer", tok) == {
        "still open",
        "parked on the reporter",
    }
    assert titles("/api/issues/mine?status=open&status=resolved", tok) == {"still open", "done"}
    assert titles("/api/issues/mine?status=active&status=resolved", tok) == {
        "still open",
        "parked on the reporter",
        "done",
    }
    assert titles("/api/admin/issues?status=awaiting_customer&status=resolved", adm) >= {
        "parked on the reporter",
        "done",
    }
    assert "still open" not in titles("/api/admin/issues?status=awaiting_customer&status=resolved", adm)
    assert c.get("/api/issues/mine?status=open&status=closed", headers=tok).status_code == 400
    assert c.get("/api/issues/mine?status=all&status=closed", headers=tok).status_code == 400

    # `_count` runs the same clause as `_list`, and only `truncated.total` ever
    # surfaces its answer: `_envelope` sets `count` to `len(rows)`
    # unconditionally, so comparing those two can never fail. A limit below the
    # row count is what makes the count observable at all.
    narrowed = c.get("/api/issues/mine?status=active&limit=1", headers=tok).json()
    assert len(narrowed["data"]) == 1
    assert narrowed["truncated"] == {"limit": 1, "total": 2}

    def page(url: str, headers: dict) -> tuple[list[str], dict | None]:
        answer = c.get(url, headers=headers).json()
        return [row["id"] for row in answer["data"]], answer["truncated"]

    last, more = page("/api/issues/mine?status=active&limit=1&offset=1", tok)
    assert len(last) == 1 and last != [narrowed["data"][0]["id"]] and more is None
    assert page("/api/issues/mine?status=active&offset=2", tok) == ([], None)
    both, _ = page("/api/admin/issues?status=all&limit=2", adm)
    first, more = page("/api/admin/issues?status=all&limit=1", adm)
    second, _ = page("/api/admin/issues?status=all&limit=1&offset=1", adm)
    assert first + second == both and more["total"] >= 3
    for refused in ("-1", "99999999999999999999"):
        assert c.get(f"/api/issues/mine?offset={refused}", headers=tok).status_code == 422

    # And the admin queue narrows the same way, on the other column spelling.
    assert titles("/api/admin/issues?status=active", adm) >= {"still open", "parked on the reporter"}
    assert "done" not in titles("/api/admin/issues?status=active", adm)


def test_webhook_is_posted_in_the_background_and_marked(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from app.services import issue_notifier

    seen = {}
    monkeypatch.setenv("AGNES_ISSUES_WEBHOOK_URL", "https://hooks.example.com/x")
    monkeypatch.setattr(issue_notifier, "post_webhook", lambda url, payload, **kw: seen.update(payload) or True)

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = c.post("/api/issues", json={"title": "Tables render raw", "kind": "bug"}, headers=tok).json()

    # The headline names the report and the reporter, never a classification:
    # with no caller sending a kind, printing one was a constant.
    assert f"New issue #{row['number']} from " in seen["text"]
    assert c.get(f"/api/issues/{row['id']}", headers=tok).json()["webhook_delivered_at"] is not None


def test_unconfigured_webhook_leaves_delivery_null(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    monkeypatch.delenv("AGNES_ISSUES_WEBHOOK_URL", raising=False)
    from app.services import issue_notifier

    monkeypatch.setattr(issue_notifier, "_config_value", lambda: "")

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = c.post("/api/issues", json={"title": "x"}, headers=tok).json()
    assert row["webhook_delivered_at"] is None


# ---------------------------------------------------------------------------
# #2402 — the three defects it found, each pinned by a test
# that fails on the code as reviewed.
# ---------------------------------------------------------------------------


def test_resolve_race_produces_exactly_one_winner(state_backend, seeded_app_both):
    """Two admins resolving at once: one 200, one 409 — never two 200s.

    The read-then-write this replaced let both callers pass the status check
    before either wrote, so the loser returned success and silently overwrote
    who closed the report. Driven through the repository rather than the HTTP
    layer because the interleaving has to be exact: caller B must act after
    A's UPDATE has committed and while B still believes the report is open,
    which is precisely the window a SELECT-first implementation opens.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    from src.repositories import issue_reports_repo
    from src.repositories.issue_reports_pg import IssueAlreadyResolved

    repo = issue_reports_repo()
    row = repo.create(
        title="raced",
        body=None,
        kind="bug",
        created_by="u-race",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )

    first = repo.resolve(row["id"], resolved_by="admin-a", resolution_note="a")
    assert first is not None and first["status"] == "resolved"

    with pytest.raises(IssueAlreadyResolved):
        repo.resolve(row["id"], resolved_by="admin-b", resolution_note="b")

    # The winner's signature survives — the loser must not overwrite it.
    assert repo.get(row["id"])["resolved_by"] == "admin-a"
    assert repo.get(row["id"])["resolution_note"] == "a"

    # A report that is simply gone is a different answer from a resolved one.
    assert repo.resolve("iss_gone", resolved_by="admin-a", resolution_note=None) is None


def test_webhook_names_the_screenshot_uploaded_after_the_201(state_backend, seeded_app_both, monkeypatch):
    """The operator message links a screenshot that lands after the 201.

    The upload is a SECOND request the client cannot start until the 201 has
    been received, so mirroring the creation snapshot always produced a
    message with no screenshot line — the gap Devin flagged, and one a live
    run reproduced.

    The late arrival is written through the repository rather than the HTTP
    route on purpose: ``TestClient`` runs background tasks inside the
    request/response cycle, so a second HTTP call could not overlap the
    waiting mirror at all and the test would deadlock instead of testing
    anything. What is under test is the mirror's wait-and-re-read, and this
    reproduces exactly the state transition it has to notice.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    import threading

    from app.services import issue_notifier
    from src.repositories import issue_reports_repo
    from tests._wait import wait_until

    monkeypatch.setenv("AGNES_ISSUES_WEBHOOK_URL", "https://hooks.example.com/x")
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 10.0)
    monkeypatch.setattr("app.api.issues._SCREENSHOT_POLL_SEC", 0.05)

    posted: list[dict] = []
    monkeypatch.setattr(issue_notifier, "post_webhook", lambda url, payload, **kw: posted.append(payload) or True)

    title = "with a late screenshot"

    def _attach_when_the_row_appears() -> None:
        repo = issue_reports_repo()
        match = wait_until(lambda: next((r for r in repo.list_all(limit=50) if r["title"] == title), None), timeout=8)
        repo.set_screenshot(match["id"], f"issues/{match['id']}/screenshot.png")

    attacher = threading.Thread(target=_attach_when_the_row_appears, daemon=True)
    attacher.start()

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    created = c.post("/api/issues", json={"title": title, "kind": "bug", "expect_screenshot": True}, headers=tok)
    attacher.join(timeout=15)

    assert created.status_code == 201, created.text
    assert posted, "the operator mirror posted nothing"
    text = posted[-1]["text"]
    assert f"/api/issues/{created.json()['id']}/screenshot" in text, f"message never named the screenshot: {text!r}"


def test_report_without_a_screenshot_is_mirrored_immediately(state_backend, seeded_app_both, monkeypatch):
    """No screenshot promised, no waiting — the common case stays fast."""
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    from app.services import issue_notifier

    monkeypatch.setenv("AGNES_ISSUES_WEBHOOK_URL", "https://hooks.example.com/x")
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 30.0)  # would hang if consulted

    posted: list[dict] = []
    monkeypatch.setattr(issue_notifier, "post_webhook", lambda url, payload, **kw: posted.append(payload) or True)

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.post("/api/issues", json={"title": "no screenshot", "kind": "bug"}, headers=tok)
    assert r.status_code == 201, r.text
    assert posted and "Screenshot:" not in posted[-1]["text"]


def test_replacing_a_screenshot_is_atomic(state_backend, seeded_app_both, tmp_path, monkeypatch):
    """A reader never sees a half-written PNG.

    The upload used to write straight over the live path, so a GET served
    while a replacement was in flight could return truncated bytes (Devin
    review on #2402). Publishing through a temp file plus `os.replace` makes
    every read see one whole image, and leaves no `.part` behind.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    png_headers = {**tok, "Content-Type": "image/png"}

    first = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
    second = b"\x89PNG\r\n\x1a\n" + b"\x02" * 4096

    row = c.post("/api/issues", json={"title": "screenshot replaced", "kind": "bug"}, headers=tok).json()
    assert c.put(f"/api/issues/{row['id']}/screenshot", content=first, headers=png_headers).status_code == 204
    assert c.get(f"/api/issues/{row['id']}/screenshot", headers=tok).content == first

    assert c.put(f"/api/issues/{row['id']}/screenshot", content=second, headers=png_headers).status_code == 204
    served = c.get(f"/api/issues/{row['id']}/screenshot", headers=tok).content
    assert served == second, "a replacement must be published whole, never partially"

    shot_dir = tmp_path / "issues" / row["id"]
    leftovers = [p.name for p in shot_dir.iterdir() if p.name != "screenshot.png"]
    assert leftovers == [], f"temp files left behind: {leftovers}"


def test_a_rejected_screenshot_leaves_no_temp_file(state_backend, seeded_app_both, tmp_path, monkeypatch):
    """A refused upload must not litter the directory either."""
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    row = c.post("/api/issues", json={"title": "bad upload", "kind": "bug"}, headers=tok).json()
    bad = c.put(
        f"/api/issues/{row['id']}/screenshot",
        content=b"\xff\xd8\xff" + b"\x00" * 16,  # JPEG magic, declared as PNG
        headers={**tok, "Content-Type": "image/png"},
    )
    assert bad.status_code == 400 and bad.json()["detail"]["error"] == "screenshot_not_png"

    shot_dir = tmp_path / "issues" / row["id"]
    if shot_dir.exists():
        assert list(shot_dir.iterdir()) == [], "a refused upload wrote something"


def test_the_409_names_who_actually_resolved_it(state_backend, seeded_app_both):
    """The losing admin learns who won, not "resolved by None at None".

    The conflict used to be formatted from the row read while the report was
    still open, so it omitted exactly the two facts it exists to carry
    (#2402).
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok, adm = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    row = c.post("/api/issues", json={"title": "resolved twice", "kind": "bug"}, headers=tok).json()

    first = c.post(f"/api/admin/issues/{row['id']}/resolve", json={"resolution_note": "done"}, headers=adm)
    assert first.status_code == 200, first.text

    second = c.post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=adm)
    assert second.status_code == 409, second.text
    message = second.json()["detail"]["message"]
    assert "None" not in message, f"the conflict hid the winner: {message!r}"
    assert first.json()["resolved_by"] in message


def test_the_list_row_carries_what_the_page_renders(state_backend, seeded_app_both):
    """`/api/issues/mine` must carry `external_key` and `external_category`.

    The `/me/issues` row is named by the tracker's key and classified by its
    category, and it is a static shell — this list response is the only place
    it can read either from. `GET /api/issues/{id}` carrying them is not
    enough: the list is what renders before anything is opened.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from datetime import UTC, datetime

    from src.repositories import issue_reports_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    filed = c.post("/api/issues", json={"title": "Tables render raw"}, headers=tok).json()
    queued = c.post("/api/issues", json={"title": "Still in the queue"}, headers=tok).json()

    issue_reports_repo().apply_external_change(
        filed["id"],
        status="open",
        external_category="Technical issues",
        external_updated_at=datetime.now(UTC),
        comments=[],
        external_key="SUP-123",
    )

    rows = {r["id"]: r for r in c.get("/api/issues/mine", headers=tok).json()["data"]}
    assert rows[filed["id"]]["external_key"] == "SUP-123"
    assert rows[filed["id"]]["external_category"] == "Technical issues"
    # And the untriaged one carries them as null rather than omitting the
    # keys — the row renders "no ticket yet", which it cannot do from an
    # absent field without guessing.
    assert rows[queued["id"]]["external_key"] is None
    assert rows[queued["id"]]["external_category"] is None


def test_has_unmirrored_asks_what_is_still_waiting_not_what_exists(state_backend, seeded_app_both):
    """`_support_mirror_gap` renders its notice off this, so it has to mean
    "a report is still waiting to reach a tracker" and not "a report exists".

    The retired-tracker instance is why: every row there carries a key, and a
    notice reading "nothing here is mirrored" over a queue full of tracker
    links is false. Each of the three row states `_deliver_report` refuses to
    send takes a report back out of the answer.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from src.repositories import issue_reports_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    admin = _auth(seeded_app_both["admin_token"])
    repo = issue_reports_repo()

    assert repo.has_unmirrored() is False, "an instance nobody has reported on is not ambiguous"

    filed = c.post("/api/issues", json={"title": "Tables render raw"}, headers=tok).json()
    assert repo.has_unmirrored() is True

    # Filed on the tracker: this row is mirrored and stops asking the question.
    repo.mark_external_filed(filed["id"], external_key="SUP-123")
    assert repo.has_unmirrored() is False, "a report the tracker holds is not waiting for one"

    # Permanently refused: out of the queue until a human clears it, so it is
    # not evidence that mirroring is unconfigured either.
    refused = c.post("/api/issues", json={"title": "Refused"}, headers=tok).json()
    assert repo.has_unmirrored() is True
    repo.mark_external_error(refused["id"], error="rejected")
    assert repo.has_unmirrored() is False

    # Resolved locally: `_deliver_report` will not file it, so neither does this.
    closed = c.post("/api/issues", json={"title": "Closed here"}, headers=tok).json()
    assert repo.has_unmirrored() is True
    c.post(f"/api/admin/issues/{closed['id']}/resolve", json={}, headers=admin)
    assert repo.has_unmirrored() is False

    # And a plain new report puts it back.
    c.post("/api/issues", json={"title": "Still waiting"}, headers=tok)
    assert repo.has_unmirrored() is True


def test_has_unmirrored_ignores_reports_a_configured_cutover_excludes(state_backend, seeded_app_both):
    """A report older than a configured cutover is excluded from delivery for
    ever (`_deliver_report`), so it is not a backlog any of the named
    variables could drain. Counting it would have the notice send an operator
    to fix settings that would move nothing.

    An ABSENT cutover applies no boundary, which is the opposite of what it
    means to `list_pending_reports`: there it means "mirror nothing" and must
    fail toward silence, here it is itself one of the missing settings and the
    operator has yet to pick the instant that decides the scope.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from datetime import UTC, datetime, timedelta

    from src.repositories import issue_reports_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    repo = issue_reports_repo()
    c.post("/api/issues", json={"title": "Filed just now"}, headers=tok)

    assert repo.has_unmirrored(cutover_at=None) is True, "no cutover chosen yet means no boundary"
    assert repo.has_unmirrored(cutover_at=datetime.now(UTC) - timedelta(days=1)) is True
    assert repo.has_unmirrored(cutover_at=datetime.now(UTC) + timedelta(days=1)) is False, (
        "a report the cutover excludes for ever is not waiting for a tracker"
    )


def test_the_two_surfaces_agree_on_which_reports_are_waiting(state_backend, seeded_app_both, caplog):
    """The log line and the /admin/issues notice must answer "is this report
    waiting for a tracker" the same way, on every row state and both sides of
    a cutover.

    They did not, and that is why this exists: `has_unmirrored` applied the
    cutover while the sender's warning did not, so a report older than a
    configured cutover was named as a backlog the missing variables would
    drain (Devin review on #2670). The row-state half carries the same risk -
    `has_unmirrored` states not-filed / not-errored / not-resolved in SQL and
    `_deliver_report` states it in Python - so this drives BOTH real paths
    over the same rows rather than guarding only the clause that drifted.

    `has_unmirrored` is a property of the table and the warning of one row, so
    the comparison is per row on a table holding exactly that row.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    import logging
    from datetime import UTC, datetime, timedelta

    from app import support_config
    from app.services import support_sender
    from src.repositories import issue_reports_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    admin = _auth(seeded_app_both["admin_token"])
    repo = issue_reports_repo()

    def warned(issue_id: str) -> bool:
        """Whether the sender's log surface calls this report waiting.

        Reads the real path, environment and all: the point is to compare
        what the two SURFACES do, not what two copies of a predicate return.
        """
        support_config._warned.clear()
        with caplog.at_level(logging.WARNING):
            caplog.clear()
            support_sender.deliver_report(issue_id)
            return any(
                r.levelno >= logging.WARNING and "outbound mirroring is OFF" in r.getMessage() for r in caplog.records
            )

    import os

    os.environ.pop("AGNES_SUPPORT_INTAKE_URL", None)
    os.environ.pop("AGNES_SUPPORT_INTAKE_SECRET", None)
    try:
        row = c.post("/api/issues", json={"title": "Waiting"}, headers=tok).json()

        # 1. Pending, no cutover chosen: both say waiting.
        os.environ.pop("AGNES_SUPPORT_CUTOVER_AT", None)
        assert repo.has_unmirrored(cutover_at=support_config.cutover_at()) is True
        assert warned(row["id"]) is True

        # 2. Pending, but older than a configured cutover: both say no.
        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        os.environ["AGNES_SUPPORT_CUTOVER_AT"] = future
        assert repo.has_unmirrored(cutover_at=support_config.cutover_at()) is False
        assert warned(row["id"]) is False

        # 3. Pending and after the cutover: both say waiting again.
        past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        os.environ["AGNES_SUPPORT_CUTOVER_AT"] = past
        assert repo.has_unmirrored(cutover_at=support_config.cutover_at()) is True
        assert warned(row["id"]) is True

        # 4-6. Each row state `_deliver_report` refuses to send takes the row
        # out of BOTH answers. Same cutover throughout, so only the state moves.
        repo.mark_external_filed(row["id"], external_key="SUP-1")
        assert repo.has_unmirrored(cutover_at=support_config.cutover_at()) is False
        assert warned(row["id"]) is False

        errored = c.post("/api/issues", json={"title": "Refused"}, headers=tok).json()
        repo.mark_external_error(errored["id"], error="rejected")
        assert repo.has_unmirrored(cutover_at=support_config.cutover_at()) is False
        assert warned(errored["id"]) is False

        closed = c.post("/api/issues", json={"title": "Closed here"}, headers=tok).json()
        assert repo.has_unmirrored(cutover_at=support_config.cutover_at()) is True
        c.post(f"/api/admin/issues/{closed['id']}/resolve", json={}, headers=admin)
        assert repo.has_unmirrored(cutover_at=support_config.cutover_at()) is False
        assert warned(closed["id"]) is False
    finally:
        os.environ.pop("AGNES_SUPPORT_CUTOVER_AT", None)
        support_config._warned.clear()


def test_any_external_category_sees_a_stored_one(state_backend, seeded_app_both):
    """The retired-tracker case, on a real row.

    `_support_tracker_categorizes` falls back to this when the push secret is
    gone, so that turning the tracker off does not hide the classifications it
    already wrote.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from datetime import UTC, datetime

    from src.repositories import issue_reports_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    repo = issue_reports_repo()
    row = c.post("/api/issues", json={"title": "Tables render raw"}, headers=tok).json()

    assert repo.any_external_category() is False, "a freshly filed report carries no category"

    # Filed on the tracker but not yet triaged: it HAS a key and still has no
    # category. The two columns are separate facts, and a check that confused
    # them would show the Category column for an instance that has never had
    # a single classification.
    repo.mark_external_filed(row["id"], external_key="SUP-123")
    assert repo.any_external_category() is False, "a filed-but-untriaged report is not a category"

    repo.apply_external_change(
        row["id"],
        status="open",
        external_category="Technical issues",
        external_updated_at=datetime.now(UTC),
        comments=[],
        external_key="SUP-123",
    )
    assert repo.any_external_category() is True


def test_a_tracker_key_is_not_a_way_past_the_owner_boundary(state_backend, seeded_app_both):
    """A third way to name a report must not be a way to READ one.

    `get` resolves the tracker key alongside the number and the `iss_` id, and
    it resolves only — `_owned_or_admin` runs on whatever row comes back. So a
    tracker key reaches exactly what an `iss_` id for the same report reaches:
    404 for the analyst, the report for an admin.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from src.repositories import issue_reports_repo

    repo = issue_reports_repo()
    c = seeded_app_both["client"]
    theirs = repo.create(
        title="theirs",
        body=None,
        kind="bug",
        created_by="other-user",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    assert repo.mark_external_filed(theirs["id"], external_key="TEAG-500")

    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    assert c.get("/api/issues/TEAG-500", headers=analyst).status_code == 404
    assert c.get(f"/api/issues/{theirs['id']}", headers=analyst).status_code == 404
    assert c.get("/api/issues/TEAG-500", headers=admin).status_code == 200, "an admin sees it by key too"


def test_the_refusal_reads_the_same_whichever_ref_form_missed(state_backend, seeded_app_both):
    """The 404 is written so a link is never a way to find out whether a
    report exists. A third lookup path must not leak that distinction — not
    through the wording, not through the error shape, not through the status.

    Four refusals here: someone else's report by id and by tracker key, and a
    ref of each form that matches nothing at all. Only the echoed ref differs,
    and it is the caller's own input.
    """
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from src.repositories import issue_reports_repo

    repo = issue_reports_repo()
    c = seeded_app_both["client"]
    theirs = repo.create(
        title="theirs",
        body=None,
        kind="bug",
        created_by="other-user",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    assert repo.mark_external_filed(theirs["id"], external_key="TEAG-501")
    tok = _auth(seeded_app_both["analyst_token"])

    def refusal(ref: str) -> dict:
        r = c.get(f"/api/issues/{ref}", headers=tok)
        assert r.status_code == 404, r.text
        body = r.json()
        # The ref is the caller's own input; everything else must be identical.
        return {**body["detail"], "message": body["detail"]["message"].replace(ref, "<ref>")}

    hidden_by_key = refusal("TEAG-501")
    hidden_by_id = refusal(theirs["id"])
    absent_key = refusal("TEAG-999")
    absent_id = refusal("iss_nope")
    assert hidden_by_key == hidden_by_id == absent_key == absent_id


# The drawer renders `page_url` as an anchor an admin clicks in their own
# session, and the field is client-supplied on every write path that reaches
# it (#2643). The render path refuses an unsafe destination; these pin that
# no row carries one in the first place, which is what also protects the
# webhook mirror and the support forwarder, neither of which is that renderer.
#
# One loop rather than a parametrize: `seeded_app_both` is function-scoped and
# builds the whole app, so ten destinations would be ten app builds per
# backend to exercise one pure function. The destination is in every assertion
# message, so a failure still names which spelling got through.
def test_a_page_url_the_drawer_could_not_link_never_reaches_the_row(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    for destination in UNSAFE_DESTINATIONS:
        r = c.post("/api/issues", json={"title": "x", "page_url": destination}, headers=tok)
        assert r.status_code == 400, f"{destination!r}: {r.text}"
        assert r.json()["detail"]["error"] == "invalid_page_url", destination
    # Refused, not stored-and-hidden: none of them was written.
    assert c.get("/api/issues/mine", headers=tok).json()["count"] == 0


def test_the_page_urls_a_real_client_sends_are_still_accepted(state_backend, seeded_app_both):
    """The web dialog sends an absolute URL, `agnes issue report --url` and
    the MCP tool usually send a path. Both have to keep working, or the check
    has taken the context away instead of the scheme."""
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    for destination in (
        "/chat?session=abc",
        "https://agnes.example.com/admin/tables",
        "http://localhost:8000/me/issues",
        "mailto:support@example.com",
        "?tab=queue",
    ):
        r = c.post("/api/issues", json={"title": "x", "page_url": destination}, headers=tok)
        assert r.status_code == 201, f"{destination!r}: {r.text}"
        assert r.json()["page_url"] == destination


def _chat_with_file(email: str, rel_path: str, data: bytes) -> str:
    from app.chat.types import Surface
    from app.chat.workdir import session_dir_for
    from src.repositories import chat_session_repo

    repo = chat_session_repo()
    chat = repo.create_session(user_email=email, surface=Surface.WEB)
    repo.set_sandbox_ref(chat.id, sandbox_id="agnes-chatsbx-issue-test", runner_pid=0)
    target = session_dir_for(email, chat.id) / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return chat.id


def _chat_token(user_id: str, email: str, chat_id: str) -> dict:
    from app.auth.jwt import create_access_token

    return _auth(create_access_token(user_id, email, extra_claims={"scope": "chat", "chat_session_id": chat_id}))


def _jpeg() -> bytes:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (40, 20), (200, 30, 30)).save(out, format="JPEG")
    return out.getvalue()


def test_a_file_from_the_reporters_chat_becomes_the_screenshot_and_a_comment_upload(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c = seeded_app_both["client"]
    chat_id = _chat_with_file("analyst@test.com", "outputs/shot.jpg", _jpeg())
    tok = _chat_token("analyst1", "analyst@test.com", chat_id)

    r = c.post("/api/issues", json={"title": "chart is empty", "screenshot_file": "outputs/shot.jpg"}, headers=tok)
    assert r.status_code == 201, r.text
    row = r.json()
    assert row["screenshot_path"] == f"issues/{row['id']}/screenshot.png"
    shot = c.get(f"/api/issues/{row['id']}/screenshot", headers=tok)
    assert shot.status_code == 200 and shot.content.startswith(b"\x89PNG\r\n\x1a\n")

    comment = c.post(
        f"/api/issues/{row['id']}/comments",
        json={"body": "", "attachment_file": "outputs/shot.jpg"},
        headers=tok,
    )
    assert comment.status_code == 201, comment.text
    [upload] = comment.json()["uploads"]
    assert (upload["filename"], upload["media_type"]) == ("shot.jpg", "image/jpeg")
    assert c.get(f"/api/issues/{row['id']}/uploads/{upload['id']}", headers=tok).content == _jpeg()


def test_a_chat_file_is_refused_outside_the_callers_own_conversation(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    c = seeded_app_both["client"]
    admins_chat = _chat_with_file("admin@test.com", "uploads/secret.png", PNG)
    body = {"title": "x", "screenshot_file": "uploads/secret.png"}

    outside = c.post("/api/issues", json=body, headers=_auth(seeded_app_both["analyst_token"]))
    assert outside.status_code == 400 and outside.json()["detail"]["error"] == "not_in_a_chat"

    foreign = c.post("/api/issues", json=body, headers=_chat_token("analyst1", "analyst@test.com", admins_chat))
    assert foreign.status_code == 404 and foreign.json()["detail"]["error"] == "chat_file_not_found"

    escape = {"title": "x", "screenshot_file": "../../secret.png"}
    own_chat = _chat_with_file("analyst@test.com", "outputs/a.png", PNG)
    traversal = c.post("/api/issues", json=escape, headers=_chat_token("analyst1", "analyst@test.com", own_chat))
    assert traversal.status_code == 400 and traversal.json()["detail"]["error"] == "invalid_chat_file"

    magic_only = {"title": "x", "screenshot_file": "outputs/a.png"}
    forged = c.post("/api/issues", json=magic_only, headers=_chat_token("analyst1", "analyst@test.com", own_chat))
    assert forged.status_code == 400 and forged.json()["detail"]["error"] == "screenshot_not_image"

    assert c.get("/api/issues/mine", headers=_auth(seeded_app_both["analyst_token"])).json()["count"] == 0


def test_search_narrows_mine_and_the_queue_never_widens_them(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from src.repositories import issue_reports_repo
    from src.session_analysis.failure_issues import SOURCE_SURFACE

    c = seeded_app_both["client"]
    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    own = c.post(
        "/api/issues", json={"title": "Přehled tabulek padá", "body": "graf od Nguyễn"}, headers=analyst
    ).json()
    c.post("/api/issues", json={"title": "Unrelated", "body": "nothing"}, headers=analyst)

    def report(title: str, surface: str) -> dict:
        return issue_reports_repo().create(
            title=title,
            body=None,
            kind="bug",
            created_by="other-user",
            created_by_email="other@example.com",
            source_surface=surface,
            page_url=None,
            context=None,
        )

    theirs = report("Přehled jiný", "web")
    withheld = report("Přehled skrytý", SOURCE_SURFACE)

    def ids(path: str, headers: dict, q: str) -> set[str]:
        r = c.get(path, headers=headers, params={"q": q, "status": "all"})
        assert r.status_code == 200, r.text
        return {row["id"] for row in r.json()["data"]}

    assert ids("/api/issues/mine", analyst, "prehled TABULEK") == {own["id"]}
    assert ids("/api/issues/mine", analyst, "graf NGUYEN") == {own["id"]}
    assert ids("/api/issues/mine", analyst, f"#{own['number']}") == {own["id"]}
    assert ids("/api/issues/mine", analyst, "jiny") == set()
    assert ids("/api/issues/mine", analyst, f"#{theirs['number']}") == set()
    assert ids("/api/admin/issues", admin, "přehled other@example") == {theirs["id"], withheld["id"]}
    monkeypatch.setattr("app.api.issues._reads_session_analysis_issues", lambda _user: False)
    assert ids("/api/admin/issues", admin, "prehled") == {own["id"], theirs["id"]}
    assert c.get("/api/admin/issues", headers=analyst, params={"q": "prehled"}).status_code == 403


def _rating_env(monkeypatch, seeded_app_both):
    from app.api import me_session_ratings
    from src.repositories import session_classification_repo
    from src.session_sensitivity.policy import SensitivityConfig

    monkeypatch.setattr(me_session_ratings, "get_session_sensitivity_config", lambda: SensitivityConfig())
    repo = session_classification_repo()

    def rate(thread_id, user_id, source="analyst", decision="restrict"):
        repo.save_rating(
            source,
            thread_id,
            user_id=user_id,
            provider="builtin",
            status="ok",
            error=None,
            categories={"mnpi": {"score": 81.5, "decision": "yes"}},
            extras={},
            versions={"model": "m"},
            checked=[],
            checked_chars=0,
            decision=decision,
            last_event_at=None,
            chunks=[],
        )

    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"]), rate


def test_a_wrong_rating_is_filed_as_an_issue_without_scores(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    from src.repositories import session_classification_repo

    c, tok, rate = _rating_env(monkeypatch, seeded_app_both)
    rate("t-own", "analyst1")

    r = c.post("/api/me/sessions/ratings/analyst/t-own/report", json={"reason": "No secrets here."}, headers=tok)
    assert r.status_code == 201, r.text
    assert r.json()["thread_id"] == "t-own"
    issue = c.get(f"/api/issues/{r.json()['number']}", headers=tok).json()
    assert issue["title"] == "Wrong session rating: analyst/t-own"
    assert issue["kind"] == "wrong_answer"
    assert issue["page_url"].endswith("/admin/session-analysis?view=sensitivity")
    rating = issue["context_json"]["session_rating"]
    assert rating["decision"] == "restrict" and rating["rated_at"] and "categories" not in rating
    assert "categories" not in issue["context_json"]

    rate("t-held", "analyst1", decision="normal")
    assert session_classification_repo().set_owner_restricted("analyst", "t-held", "analyst1", True)
    r = c.post("/api/me/sessions/ratings/analyst/t-held/report", json={"reason": "x"}, headers=tok)
    issue = c.get(f"/api/issues/{r.json()['number']}", headers=tok).json()
    assert issue["context_json"]["session_rating"]["decision"] == "restrict"


def test_a_rating_of_another_user_or_a_made_up_thread_gives_the_same_404(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok, rate = _rating_env(monkeypatch, seeded_app_both)
    rate("t-other", "someone-else")

    for thread in ("t-other", "t-made-up"):
        r = c.post(f"/api/me/sessions/ratings/analyst/{thread}/report", json={"reason": "x"}, headers=tok)
        assert r.status_code == 404 and r.json()["detail"]["error"] == "rating_not_found"
    assert c.get("/api/issues/mine", headers=tok).json()["count"] == 0


def test_an_unrated_row_an_empty_reason_and_an_unknown_source_are_refused(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok, rate = _rating_env(monkeypatch, seeded_app_both)
    from sqlalchemy import text

    from src.repositories import session_classification_repo

    rate("t-unrated", "analyst1")
    with session_classification_repo()._engine.begin() as conn:
        conn.execute(text("update session_classification set rated_at = null where thread_id = 't-unrated'"))

    url = "/api/me/sessions/ratings/analyst/t-unrated/report"
    assert c.post(url, json={"reason": "x"}, headers=tok).json()["detail"]["error"] == "rating_not_found"
    rate("t-own", "analyst1")
    assert c.post("/api/me/sessions/ratings/analyst/t-own/report", json={"reason": ""}, headers=tok).status_code == 422
    assert c.post("/api/me/sessions/ratings/other/t-own/report", json={"reason": "x"}, headers=tok).status_code == 422


def test_a_person_reads_the_earlier_ratings_of_their_own_sessions_only(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok, rate = _rating_env(monkeypatch, seeded_app_both)
    url = "/api/me/sessions/ratings/history"
    for _ in range(2):
        rate("t-own", "analyst1")
        rate("t-other", "someone-else")
    rate("t-once", "analyst1")

    body = c.get(url, headers=tok).json()
    assert ([r["thread_id"] for r in body["rows"]], body["next_cursor"]) == (["t-own"], None)
    assert {"id", "source", "thread_id", "decision", "categories"} <= set(body["rows"][0])
    assert len(c.get(url, params={"source": "analyst", "thread_id": "t-own"}, headers=tok).json()["rows"]) == 1
    assert c.get(url, params={"source": "analyst", "thread_id": "t-once"}, headers=tok).json()["rows"] == []
    assert c.get(url, params={"thread_id": "t-own"}, headers=tok).status_code == 422

    rate("t-own", "analyst1")
    first = c.get(url, params={"limit": 1}, headers=tok).json()
    assert len(first["rows"]) == 1 and first["next_cursor"]
    rest = c.get(url, params={"limit": 1, "cursor": first["next_cursor"]}, headers=tok).json()
    assert len(rest["rows"]) == 1 and rest["next_cursor"] is None
    assert rest["rows"][0]["id"] != first["rows"][0]["id"]
    bad = c.get(url, params={"cursor": "junk!"}, headers=tok)
    assert bad.status_code == 400 and bad.json()["detail"]["error"] == "invalid_cursor"


def test_the_earlier_ratings_of_another_user_or_a_made_up_thread_give_the_same_404(
    state_backend, seeded_app_both, monkeypatch
):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok, rate = _rating_env(monkeypatch, seeded_app_both)
    rate("t-other", "someone-else")
    rate("t-other", "someone-else")

    for thread in ("t-other", "t-made-up"):
        r = c.get("/api/me/sessions/ratings/history", params={"source": "analyst", "thread_id": thread}, headers=tok)
        assert r.status_code == 404 and r.json()["detail"]["error"] == "rating_not_found"


def test_a_new_owner_does_not_read_earlier_ratings_made_for_the_previous_owner(
    state_backend, seeded_app_both, monkeypatch
):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok, rate = _rating_env(monkeypatch, seeded_app_both)
    rate("t", "someone-else")
    rate("t", "analyst1")

    assert c.get("/api/me/sessions/ratings/history", headers=tok).json()["rows"] == []


def test_own_ratings_search_matches_the_thread_id_on_the_server(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")
    c, tok, rate = _rating_env(monkeypatch, seeded_app_both)
    for thread in ("abc", "xyz", "a_c"):
        rate(thread, "analyst1")
    rate("abc-theirs", "someone-else")

    def found(q):
        body = c.get("/api/me/sessions/ratings", params={"q": q}, headers=tok).json()
        return body["total"], sorted(row["thread_id"] for row in body["rows"])

    assert found("AB") == (1, ["abc"])
    assert found("_") == (1, ["a_c"])
    assert found("%") == (0, [])


def test_list_filters_order_and_counts_follow_the_same_reports_as_the_list(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from datetime import UTC, datetime

    import sqlalchemy as sa

    from src.repositories import issue_reports_repo
    from src.session_analysis.failure_issues import SOURCE_SURFACE

    c = seeded_app_both["client"]
    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    repo = issue_reports_repo()

    def report(title: str, by: str, surface: str = "web") -> str:
        return repo.create(
            title=title,
            body=None,
            kind="bug",
            created_by=by,
            created_by_email=f"{by}@example.com",
            source_surface=surface,
            page_url=None,
            context=None,
        )["id"]

    old = c.post("/api/issues", json={"title": "old own"}, headers=analyst).json()["id"]
    billing = c.post("/api/issues", json={"title": "billing own"}, headers=analyst).json()["id"]
    parked = report("parked other", "other-user")
    done = report("done other", "other-user")
    withheld = report("withheld other", "other-user", SOURCE_SURFACE)
    for issue_id in (billing, withheld):
        repo.apply_external_change(
            issue_id,
            status="open",
            external_category="Billing",
            external_updated_at=datetime.now(UTC),
            comments=[],
            external_key=f"SUP-{issue_id[-4:]}",
        )
    assert repo.mark_external_error(parked, error="rejected")
    c.post(f"/api/admin/issues/{done}/resolve", json={}, headers=admin)
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET created_at = now() - interval '40 days' WHERE id IN (:a, :b)"),
            {"a": old, "b": withheld},
        )
        conn.execute(
            sa.text("UPDATE issue_reports SET last_activity_at = now() + interval '1 day' WHERE id = :a"), {"a": old}
        )
    monkeypatch.setattr("app.api.issues._reads_session_analysis_issues", lambda _user: False)
    monkeypatch.setattr("app.web.route_helpers.support_tracker_categorizes", lambda: True)

    def ids(path: str, headers: dict, **params) -> list[str]:
        r = c.get(path, headers=headers, params=params)
        assert r.status_code == 200, r.text
        return [row["id"] for row in r.json()["data"]]

    def facets(path: str, headers: dict, **params) -> dict[str, dict[str, int]]:
        r = c.get(path, headers=headers, params={**params, "facets": "true"})
        assert r.status_code == 200, r.text
        return {key: {v["value"]: v["count"] for v in values} for key, values in r.json()["facets"].items()}

    queue = "/api/admin/issues"
    assert set(ids(queue, admin, status="all", category="Billing")) == {billing}
    assert set(ids(queue, admin, status="all", parked="true")) == {parked}
    assert set(ids(queue, admin, status="all", reporter="other-user")) == {parked, done}
    assert set(ids(queue, admin, status="all", created="30d", reporter="other-user")) == {parked, done}
    assert ids(queue, admin, status="all", order="created")[-1] == old
    assert ids(queue, admin, status="all")[0] == old

    counted = facets(queue, admin, status="active")
    assert counted["status"] == {"open": 3, "awaiting_customer": 0, "resolved": 1}
    assert counted["category"] == {"Billing": 1, "~none": 2}
    assert set(ids(queue, admin, category="~none")) == set(ids(queue, admin)) - {billing}
    assert counted["parked"] == {"parked": 1}
    assert counted["created"] == {"7d": 2, "30d": 2, "90d": 3, "365d": 3}
    assert counted["reporter"]["other-user"] == 1
    assert "team" not in counted
    labels = {
        v["value"]: v["label"]
        for v in c.get(queue, headers=admin, params={"facets": "true"}).json()["facets"]["reporter"]
    }
    assert labels["other-user"] == "other-user@example.com"
    monkeypatch.setattr("src.repositories.issue_reports_pg._REPORTER_FACET_LIMIT", 1)
    assert len(facets(queue, admin, status="active", reporter="other-user")["reporter"]) == 2
    narrowed = facets(queue, admin, status="all", category="Billing")
    assert narrowed["category"] == {"Billing": 1, "~none": 3} and narrowed["status"] == {
        "open": 1,
        "awaiting_customer": 0,
        "resolved": 0,
    }
    assert c.get(queue, headers=admin).json()["facets"] is None
    assert c.get(queue, headers=admin, params={"facets": "true", "offset": 1}).json()["facets"] is None

    mine = facets("/api/issues/mine", analyst, status="active")
    assert set(mine) == {"status", "category", "created"}
    assert mine["status"] == {"open": 2, "awaiting_customer": 0, "resolved": 0} and mine["category"] == {
        "Billing": 1,
        "~none": 1,
    }
    assert set(ids("/api/issues/mine", analyst, reporter="other-user")) == set()

    assert ids(queue, admin, team="data") == ids(queue, admin)
    assert c.get(queue, headers=admin, params={"created": "2d"}).status_code == 422
    assert c.get(queue, headers=admin, params={"order": "title"}).status_code == 422
