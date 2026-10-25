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


def _comment(issue: dict) -> dict:
    from src.repositories import issue_reports_repo

    return issue_reports_repo().add_comment(
        issue["id"], author_id=issue["created_by"], author_email=None, author_kind="reporter", body="a comment"
    )


def _grant_transcript_access(user_id: str) -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="Compliance", description="test", created_by="test")
    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")
    right = ResourceType.TRANSCRIPT_ACCESS.value
    resource_grants_repo().create(group_id=group["id"], resource_type=right, resource_id=right, assigned_by="test")


@pytest.fixture
def filed(state_backend, seeded_app_both):
    from connectors.internal.registry import ensure_internal_package_seeded, ensure_internal_tables_registered
    from src.session_analysis.failure_issues import SOURCE_SURFACE, SYSTEM_REPORTER_ID

    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
    people = _file()
    automatic = _file(title="tool_error on x", created_by=SYSTEM_REPORTER_ID, source_surface=SOURCE_SURFACE)
    return {
        "app": seeded_app_both,
        "people": people,
        "automatic": automatic,
        "people_comment": _comment(people),
        "automatic_comment": _comment(automatic),
    }


def _ids(filed: dict, sql: str) -> list[str]:
    app = filed["app"]
    response = app["client"].post("/api/query", json={"sql": sql}, headers=_auth(app["admin_token"]))
    assert response.status_code == 200, response.text
    return sorted(row[0] for row in response.json()["rows"])


def _sampled_ids(filed: dict) -> list[str]:
    app = filed["app"]
    response = app["client"].get("/api/v2/sample/agnes_issues?n=100", headers=_auth(app["admin_token"]))
    assert response.status_code == 200, response.text
    return sorted(row["id"] for row in response.json()["rows"])


def test_issues_filed_by_session_analysis_are_hidden_in_sql_without_the_right(filed, super_admin_on):
    both = sorted([filed["people"]["id"], filed["automatic"]["id"]])
    assert _ids(filed, "SELECT id FROM agnes_issues") == both
    assert _sampled_ids(filed) == both

    super_admin_on(["root@example.com"])
    assert _ids(filed, "SELECT id FROM agnes_issues") == [filed["people"]["id"]]
    assert _sampled_ids(filed) == [filed["people"]["id"]]

    _grant_transcript_access("admin1")
    assert _ids(filed, "SELECT id FROM agnes_issues") == both
    assert _sampled_ids(filed) == both


def test_comments_on_those_issues_are_hidden_in_sql_without_the_right(filed, super_admin_on):
    both = sorted([filed["people_comment"]["id"], filed["automatic_comment"]["id"]])
    assert _ids(filed, "SELECT id FROM agnes_issue_comments") == both

    super_admin_on(["root@example.com"])
    assert _ids(filed, "SELECT id FROM agnes_issue_comments") == [filed["people_comment"]["id"]]

    _grant_transcript_access("admin1")
    assert _ids(filed, "SELECT id FROM agnes_issue_comments") == both


def test_a_join_of_the_two_tables_hides_the_same_rows(filed, super_admin_on):
    sql = "SELECT c.id FROM agnes_issue_comments c JOIN agnes_issues i ON i.id = c.issue_id"
    super_admin_on(["root@example.com"])
    assert _ids(filed, sql) == [filed["people_comment"]["id"]]
