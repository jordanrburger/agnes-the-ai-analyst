from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from tests.remote import _corpus_agnes_content as content
from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._mcp import open_session
from tests.remote._seed import CLEANUP_OK_STATUSES, SeedError
from tests.remote.test_cli import AgnesCli

pytestmark = pytest.mark.remote

ISSUES = "/api/issues"
SCREENSHOT = content.agnes_entry("issue_screenshot")
ATTACHMENT = content.agnes_entry("issue_attachment")
UPLOAD_HEADERS = {"Content-Type": "application/octet-stream"}
ISSUE_SWITCH = "issue_reports"


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def _bytes(entry: dict) -> bytes:
    return content.corpus_path(entry["path"]).read_bytes()


def _resolve_action(admin: RemoteClient, issue_id: str) -> Callable[[], None]:
    def run() -> None:
        response = admin.post(
            f"/api/admin/issues/{issue_id}/resolve", json={"resolution_note": "RC regression cleanup"}
        )
        if response.status_code not in (*CLEANUP_OK_STATUSES, 409):
            raise SeedError(brief(response))

    return run


def _track(seeder, admin: RemoteClient, issue_id: str, label: str) -> None:
    seeder.register_cleanup(
        f"{label} ({issue_id}) resolved; issue reports cannot be deleted", _resolve_action(admin, issue_id)
    )


@pytest.fixture(scope="module")
def issues_available(admin, analyst_a) -> dict:
    probe = analyst_a.get(f"{ISSUES}/mine")
    if probe.status_code == 501:
        pytest.skip(f"issue reports need the Postgres app-state backend; {brief(probe)}")
    assert probe.status_code == 200, f"issues: GET /api/issues/mine must answer; {brief(probe)}"
    flags = _body(admin.get("/api/admin/server-config")).get("feature_flags") or []
    switch = next((f for f in flags if isinstance(f, dict) and f.get("name") == ISSUE_SWITCH), {})
    return {"effective": switch.get("effective"), "source": switch.get("source")}


def _report(client: RemoteClient, remote_config, suffix: str, *, expect_screenshot: bool) -> dict:
    response = client.post(
        ISSUES,
        json={
            "title": f"{remote_config.prefix}{suffix}",
            "body": "RC regression corpus report: the Northwind commerce dashboard failed to refresh.",
            "kind": "bug",
            "page_url": "/chat",
            "context": {"corpus_token": "AGNX-8101", "run": remote_config.run_id, "table": "orders"},
            "expect_screenshot": expect_screenshot,
        },
    )
    assert response.status_code == 201, f"issues: POST /api/issues must file the report; {brief(response)}"
    return _body(response)


@pytest.fixture(scope="module")
def filed(issues_available, analyst_a, admin, seeder, remote_config) -> dict:
    row = _report(analyst_a, remote_config, "issue-corpus", expect_screenshot=True)
    _track(seeder, admin, row["id"], "issue report")
    return row


def test_report_keeps_context(filed, analyst_a, issues_available):
    detail = analyst_a.get(f"{ISSUES}/{filed['id']}")
    assert detail.status_code == 200, f"issues: the reporter must read the report; {brief(detail)}"
    context = _body(detail).get("context_json") or {}
    assert context.get("corpus_token") == "AGNX-8101" and context.get("table") == "orders", (
        f"issues: the client context must be stored (switch {ISSUE_SWITCH} effective={issues_available['effective']})"
    )
    assert _body(detail).get("kind") == "bug" and _body(detail).get("page_url") == "/chat", (
        "issues: kind and page_url must read back"
    )


def test_screenshot_upload_and_read_back(filed, analyst_a, admin):
    shot = _bytes(SCREENSHOT)
    put = analyst_a.put(f"{ISSUES}/{filed['id']}/screenshot", content=shot, headers={"Content-Type": "image/png"})
    assert put.status_code == 204, f"issues: the reporter must attach the PNG screenshot; {brief(put)}"
    for who, client in (("reporter", analyst_a), ("admin", admin)):
        got = client.get(f"{ISSUES}/{filed['id']}/screenshot")
        assert got.status_code == 200, f"issues: the {who} must read the screenshot; {brief(got)}"
        assert content.sha256(got.content) == SCREENSHOT["sha256"], f"issues: the screenshot bytes changed for {who}"


def test_comment_with_attachment_read_back(filed, analyst_a, admin):
    comment = analyst_a.post(
        f"{ISSUES}/{filed['id']}/comments",
        json={"body": "Refresh log attached, reference AGNX-8102.", "attachment_count": 1},
    )
    assert comment.status_code == 201, f"issues: the reporter must comment; {brief(comment)}"
    comment_id = _body(comment)["id"]
    data = _bytes(ATTACHMENT)
    upload = analyst_a.post(
        f"{ISSUES}/{filed['id']}/comments/{comment_id}/uploads",
        params={"filename": "attachment.txt", "media_type": "text/plain"},
        content=data,
        headers=UPLOAD_HEADERS,
    )
    assert upload.status_code == 201, f"issues: the comment upload must be stored; {brief(upload)}"
    upload_id = _body(upload)["id"]
    for who, client in (("reporter", analyst_a), ("admin", admin)):
        got = client.get(f"{ISSUES}/{filed['id']}/uploads/{upload_id}")
        assert got.status_code == 200, f"issues: the {who} must read the comment upload; {brief(got)}"
        assert content.sha256(got.content) == ATTACHMENT["sha256"], f"issues: the upload bytes changed for {who}"
        found = "AGNX-8102" in got.content.decode("utf-8")
        assert found, "issues: the planted token must survive the upload"
    thread = _body(analyst_a.get(f"{ISSUES}/{filed['id']}")).get("comments") or []
    ours = next((c for c in thread if c.get("id") == comment_id), {})
    assert [u.get("id") for u in ours.get("uploads") or []] == [upload_id], "issues: the thread must list the upload"
    deleted = analyst_a.delete(f"{ISSUES}/{filed['id']}/uploads/{upload_id}")
    assert deleted.status_code in (204, 409), (
        f"issues: an unsent upload must be deletable by its author; {brief(deleted)}"
    )


def test_report_visibility(filed, analyst_a, admin, persona_clients):
    mine = _body(analyst_a.get(f"{ISSUES}/mine"))
    assert filed["id"] in {r.get("id") for r in mine.get("data") or []}, "issues: the reporter must see it in mine"
    queue = admin.get("/api/admin/issues", params={"status": "all", "limit": 200})
    assert queue.status_code == 200, f"issues: the admin queue must answer; {brief(queue)}"
    assert filed["id"] in {r.get("id") for r in _body(queue).get("data") or []}, "issues: the admin queue must list it"
    other = persona_clients["analyst_b"].get(f"{ISSUES}/{filed['id']}")
    assert other.status_code == 404, f"issues: another analyst must not read the report; {brief(other)}"
    other_shot = persona_clients["analyst_b"].get(f"{ISSUES}/{filed['id']}/screenshot")
    assert other_shot.status_code == 404, f"issues: another analyst must not read the screenshot; {brief(other_shot)}"


def test_cli_report_with_screenshot(issues_available, analyst_a, admin, seeder, personas, remote_config, tmp_path):
    cli = AgnesCli(tmp_path / "cli", remote_config.base_url)
    cli.sign_in(personas["analyst_a"].pat)
    shot = tmp_path / "screenshot.png"
    shot.write_bytes(_bytes(SCREENSHOT))
    result = cli.run(
        "issue",
        "report",
        f"{remote_config.prefix}issue-cli",
        "-m",
        "RC regression corpus CLI report.",
        "--screenshot",
        str(shot),
        "--json",
    )
    assert result.code == 0, f"CLI: issue report must succeed; {result.summary()}"
    try:
        row = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"CLI: issue report --json must print JSON; {result.summary()}", pytrace=False)
    _track(seeder, admin, row["id"], "CLI issue report")
    got = analyst_a.get(f"{ISSUES}/{row['id']}/screenshot")
    assert got.status_code == 200, f"CLI: the screenshot must be attached; {brief(got)}"
    assert content.sha256(got.content) == SCREENSHOT["sha256"], "CLI: the screenshot bytes changed"


def test_mcp_report_issue(issues_available, analyst_a, admin, seeder, remote_config):
    session = open_session(analyst_a)
    result = session.call(
        "report_issue",
        {
            "title": f"{remote_config.prefix}issue-mcp",
            "body": "RC regression corpus MCP report.",
            "page_url": "/chat",
            "context": {"corpus_token": "AGNX-8101"},
        },
    )
    assert not result.is_error and isinstance(result.payload, dict), "MCP: report_issue must file the report"
    issue_id = str(result.payload.get("id"))
    _track(seeder, admin, issue_id, "MCP issue report")
    detail = analyst_a.get(f"{ISSUES}/{issue_id}")
    assert detail.status_code == 200, f"MCP: the report must be readable over REST; {brief(detail)}"
    assert (_body(detail).get("context_json") or {}).get("corpus_token") == "AGNX-8101", "MCP: the context must be kept"


def test_comment_uploads_have_cli_and_mcp_equivalents(issues_available, analyst_a, remote_config, tmp_path):
    cli = AgnesCli(tmp_path / "cli", remote_config.base_url)
    help_text = cli.run("issue", "--help").output.lower()
    names = open_session(analyst_a).tool_names()
    mcp_upload = [n for n in names if n.startswith("issue") and ("upload" in n or "attach" in n)]
    cli_upload = "upload" in help_text or "attach" in help_text
    assert cli_upload and mcp_upload, (
        "N07: POST /api/issues/{id}/comments/{cid}/uploads needs a CLI and an MCP equivalent; "
        f"cli={cli_upload} mcp={mcp_upload}"
    )
