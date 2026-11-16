from __future__ import annotations

import pytest

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _file(**overrides) -> dict:
    from src.repositories import issue_reports_repo

    fields = {
        "title": "people report",
        "body": None,
        "kind": "bug",
        "created_by": "other-user",
        "created_by_email": None,
        "source_surface": "web",
        "page_url": None,
        "context": None,
    }
    return issue_reports_repo().create(**{**fields, **overrides})


def _grant_transcript_access(user_id: str) -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="Compliance", description="test", created_by="test")
    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")
    right = ResourceType.TRANSCRIPT_ACCESS.value
    resource_grants_repo().create(group_id=group["id"], resource_type=right, resource_id=right, assigned_by="test")


def test_session_analysis_issues_hidden_without_the_right(state_backend, seeded_app_both, super_admin_on):
    from src.session_analysis.failure_issues import SOURCE_SURFACE, SYSTEM_REPORTER_ID

    client, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    people = _file()
    filed = _file(title="tool_error on x", created_by=SYSTEM_REPORTER_ID, source_surface=SOURCE_SURFACE)

    def queue_ids() -> list[str]:
        body = client.get("/api/admin/issues", headers=admin).json()
        assert body["count"] == len(body["data"])
        return sorted(row["id"] for row in body["data"])

    assert queue_ids() == sorted([people["id"], filed["id"]])
    assert client.get(f"/api/issues/{filed['id']}", headers=admin).status_code == 200

    super_admin_on(["root@example.com"])
    assert queue_ids() == [people["id"]]
    assert client.get(f"/api/issues/{people['id']}", headers=admin).status_code == 200
    for response in (
        client.get(f"/api/issues/{filed['id']}", headers=admin),
        client.get(f"/api/issues/{filed['number']}", headers=admin),
        client.post(f"/api/admin/issues/{filed['id']}/resolve", json={}, headers=admin),
        client.post(f"/api/admin/issues/{filed['id']}/unlink-external", json={"reason": "x"}, headers=admin),
    ):
        assert response.status_code == 404, response.text
        assert response.json()["detail"]["error"] == "issue_not_found"

    _grant_transcript_access("admin1")
    assert queue_ids() == sorted([people["id"], filed["id"]])
    assert client.get(f"/api/issues/{filed['id']}", headers=admin).status_code == 200


def test_queue_total_counts_only_what_the_admin_may_read(state_backend, seeded_app_both, super_admin_on):
    from src.session_analysis.failure_issues import SOURCE_SURFACE, SYSTEM_REPORTER_ID

    client, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    _file()
    _file(title="tool_error on x", created_by=SYSTEM_REPORTER_ID, source_surface=SOURCE_SURFACE)
    _file(title="capability_gap on y", created_by=SYSTEM_REPORTER_ID, source_surface=SOURCE_SURFACE)

    assert client.get("/api/admin/issues?limit=1", headers=admin).json()["truncated"] == {"limit": 1, "total": 3}

    super_admin_on(["root@example.com"])
    body = client.get("/api/admin/issues?limit=1", headers=admin).json()
    assert body["count"] == 1
    assert body["truncated"] is None


def test_a_report_without_conversation_links_is_readable_and_its_links_need_the_right(
    state_backend, seeded_app_both, super_admin_on
):
    from datetime import UTC, datetime

    from src.repositories import session_failure_issues_repo
    from src.session_analysis.failure_issues import SIGNALS_SURFACE, SYSTEM_REPORTER_ID

    client, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    filed = _file(
        title="Recurring platform failure: unpaired_tool_call",
        created_by=SYSTEM_REPORTER_ID,
        source_surface=SIGNALS_SURFACE,
        context={"session_analysis_cluster": "platform:unpaired_tool_call"},
    )
    session_failure_issues_repo().record_conversations(
        filed["id"],
        [{"source": "chat", "thread_id": "chat_abc", "ended_at": datetime(2026, 11, 9, 10, tzinfo=UTC)}],
        now=datetime.now(UTC),
    )

    from src.issue_privacy import withheld_from_sinks

    assert not withheld_from_sinks(filed)
    super_admin_on(["root@example.com"])
    assert withheld_from_sinks(filed)
    detail = client.get(f"/api/issues/{filed['id']}", headers=admin)
    assert detail.status_code == 200, detail.text
    assert detail.json()["session_analysis_conversations"] is None
    assert filed["id"] in [row["id"] for row in client.get("/api/admin/issues", headers=admin).json()["data"]]

    _grant_transcript_access("admin1")
    [conversation] = client.get(f"/api/issues/{filed['id']}", headers=admin).json()["session_analysis_conversations"]
    assert conversation["href"] == "/admin/session-analysis?thread=chat_abc&source=chat"
