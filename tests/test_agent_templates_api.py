from __future__ import annotations

import io
import zipfile

_DESC = (
    "Writes release notes from a changelog diff, grouping entries by audience "
    "impact and dropping internal-only churn. Use when cutting a release."
)
_BODY = (
    "You are a release-notes writer.\n\n## How you work\n"
    "- Read the changelog diff and group entries by who they affect.\n"
    "- Drop internal churn: refactors, test-only changes, dependency bumps.\n"
    "- Lead with the behaviour a reader would notice, not the commit title.\n"
    "- Keep each entry to one sentence unless the change needs a caveat.\n\n"
    "## What you never do\n- Invent a version number or a date; ask if either is missing."
)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _publish(app, token: str, name: str, access: str) -> str:
    md = f"---\nname: {name}\ndescription: {_DESC}\n---\n\n{_BODY}\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{name}.md", md)
    r = app["client"].post(
        "/api/store/entities",
        files={"file": ("t.zip", buf.getvalue(), "application/zip")},
        data={"type": "agent", "description": _DESC, "access": access},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_agent(app, token: str, **extra) -> dict:
    r = app["client"].post(
        "/api/v1/agents",
        json={"name": "Release Notes", "description": _DESC, "instructions": _BODY, "role": "Writer", **extra},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_list_has_team_mine_and_builtin(seeded_app):
    from src.repositories import store_entities_repo

    mine = _publish(seeded_app, seeded_app["analyst_token"], "my-private-tpl", "private")
    theirs = _publish(seeded_app, seeded_app["admin_token"], "admin-shared-tpl", "everyone")
    store_entities_repo().set_visibility(theirs, "approved")

    r = seeded_app["client"].get("/api/v1/agent-templates", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    sections = {s["key"]: s["templates"] for s in r.json()["sections"]}

    assert [t["id"] for t in sections["mine"]] == [mine]
    assert sections["mine"][0]["access"] == "private"
    assert [t["id"] for t in sections["team"]] == [theirs]
    assert sections["team"][0]["access"] == "everyone"
    builtins = {t["id"]: t for t in sections["builtin"]}
    assert len(builtins) == 12
    assert {"builtin:account-brief", "builtin:month-end-close-check", "builtin:weekly-kpi-digest"} <= set(builtins)
    assert sections["builtin"][0]["name"] == "Account brief"
    assert builtins["builtin:weekly-kpi-digest"]["schedule_text"] == "Every Monday at 07:00 UTC"
    assert builtins["builtin:weekly-kpi-digest"]["category"] == "Leadership"
    assert builtins["builtin:account-brief"]["schedule_text"] is None
    assert {t["category"] for t in builtins.values()} <= set(r.json()["categories"])
    assert r.json()["share_approval_required"] is False


def test_save_agent_as_private_template(seeded_app):
    token = seeded_app["analyst_token"]
    agent = _make_agent(seeded_app, token, tone="friendly")

    r = seeded_app["client"].post(
        f"/api/v1/agents/{agent['id']}/template", json={"name": "Release Notes Template"}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    item = r.json()
    assert item["name"] == "Release Notes Template"
    assert item["access"] == "private"

    from app.api.store import _entity_dir

    text = next((_entity_dir(item["id"]) / "plugin" / "agents").glob("*.md")).read_text()
    assert "release-notes writer" in text
    assert "role: Writer" in text and "tone: friendly" in text
    assert "knowledge" not in text and "connections" not in text


def test_save_template_refused_for_non_owner(seeded_app):
    agent = _make_agent(seeded_app, seeded_app["analyst_token"])
    r = seeded_app["client"].post(
        f"/api/v1/agents/{agent['id']}/template", json={}, headers=_auth(seeded_app["viewer_token"])
    )
    assert r.status_code == 404


def test_builder_prefills_from_builtin(seeded_app):
    token = seeded_app["analyst_token"]
    r = seeded_app["client"].post(
        "/api/v1/agents",
        json={"name": "Digest", "template_entity_id": "builtin:weekly-kpi-digest"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert "headline metric" in r.json()["instructions"]
    assert r.json()["role"] == "Weekly metrics briefing"

    unnamed = seeded_app["client"].post(
        "/api/v1/agents",
        json={"name": "", "template_entity_id": "builtin:weekly-kpi-digest"},
        headers=_auth(token),
    )
    assert unnamed.status_code == 201, unnamed.text
    assert unnamed.json()["name"] == "Weekly KPI digest"
    assert unnamed.json()["slug"].startswith("weekly-kpi-digest")

    missing = seeded_app["client"].post(
        "/api/v1/agents",
        json={"name": "Nope", "template_entity_id": "builtin:nope"},
        headers=_auth(token),
    )
    assert missing.status_code == 404


def _save(app, token: str, agent_id: str, **body) -> dict:
    r = app["client"].post(f"/api/v1/agents/{agent_id}/template", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _mine(app, token: str) -> list[dict]:
    r = app["client"].get("/api/v1/agent-templates", headers=_auth(token))
    assert r.status_code == 200, r.text
    return next(s["templates"] for s in r.json()["sections"] if s["key"] == "mine")


def test_saved_template_remembers_its_agent(seeded_app):
    token = seeded_app["analyst_token"]
    agent = _make_agent(seeded_app, token)
    item = _save(seeded_app, token, agent["id"])
    assert item["source_agent_id"] == agent["id"]
    assert item["source_agent_name"] == "Release Notes"
    listed = next(t for t in _mine(seeded_app, token) if t["id"] == item["id"])
    assert listed["source_agent_id"] == agent["id"]


def test_edit_template_name_and_description(seeded_app):
    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    new_desc = _DESC + " Also covers hotfix notes."
    r = seeded_app["client"].patch(
        f"/api/v1/agent-templates/{item['id']}",
        json={"name": "  Release notes v2 ", "description": new_desc},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Release notes v2"
    assert r.json()["description"] == new_desc
    listed = next(t for t in _mine(seeded_app, token) if t["id"] == item["id"])
    assert listed["name"] == "Release notes v2"


def test_edit_template_validates_fields(seeded_app):
    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    url = f"/api/v1/agent-templates/{item['id']}"
    short = seeded_app["client"].patch(url, json={"description": "Too short"}, headers=_auth(token))
    assert short.status_code == 400
    assert short.json()["detail"]["code"] == "template_description_too_short"
    assert isinstance(short.json()["detail"]["min"], int)
    long = seeded_app["client"].patch(url, json={"description": "x" * 501}, headers=_auth(token))
    assert long.json()["detail"]["code"] == "template_description_too_long"
    blank = seeded_app["client"].patch(url, json={"name": "   "}, headers=_auth(token))
    assert blank.json()["detail"]["code"] == "template_name_required"
    too_long = seeded_app["client"].patch(url, json={"name": "n" * 101}, headers=_auth(token))
    assert too_long.json()["detail"]["code"] == "template_name_too_long"


def test_template_writes_are_owner_only(seeded_app):
    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    for other in (seeded_app["viewer_token"], seeded_app["admin_token"]):
        client = seeded_app["client"]
        url = f"/api/v1/agent-templates/{item['id']}"
        assert client.patch(url, json={"name": "Mine now"}, headers=_auth(other)).status_code == 404
        assert client.post(f"{url}/update-from-agent", headers=_auth(other)).status_code == 404
        assert client.delete(url, headers=_auth(other)).status_code == 404
    assert (
        seeded_app["client"]
        .patch("/api/v1/agent-templates/builtin:weekly-kpi-digest", json={"name": "X"}, headers=_auth(token))
        .status_code
        == 404
    )


def test_update_from_agent_copies_current_behaviour(seeded_app):
    from app.api.store import _entity_dir

    token = seeded_app["analyst_token"]
    agent = _make_agent(seeded_app, token, tone="friendly")
    item = _save(seeded_app, token, agent["id"])
    new_body = _BODY + "\n- Mention breaking changes first."
    r = seeded_app["client"].put(
        f"/api/v1/agents/{agent['id']}",
        json={"instructions": new_body, "role": "Release writer", "tone": "formal", "greeting": "Hi, paste the diff."},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text

    r = seeded_app["client"].post(f"/api/v1/agent-templates/{item['id']}/update-from-agent", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pending_review"] is False
    text = next((_entity_dir(item["id"]) / "plugin" / "agents").glob("*.md")).read_text()
    assert "Mention breaking changes first." in text
    assert "role: Release writer" in text and "tone: formal" in text and "Hi, paste the diff." in text
    assert f"source_agent: {agent['id']}" in text

    made = seeded_app["client"].post(
        "/api/v1/agents", json={"name": "", "template_entity_id": item["id"]}, headers=_auth(token)
    )
    assert made.status_code == 201, made.text
    assert "Mention breaking changes first." in made.json()["instructions"]


def test_update_from_agent_refused_when_agent_is_gone(seeded_app):
    token = seeded_app["analyst_token"]
    agent = _make_agent(seeded_app, token)
    item = _save(seeded_app, token, agent["id"])
    assert seeded_app["client"].delete(f"/api/v1/agents/{agent['id']}", headers=_auth(token)).status_code == 204

    listed = next(t for t in _mine(seeded_app, token) if t["id"] == item["id"])
    assert listed["source_agent_id"] is None
    r = seeded_app["client"].post(f"/api/v1/agent-templates/{item['id']}/update-from-agent", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "source_agent_missing"


def test_delete_template_archives_and_keeps_agents(seeded_app):
    from src.repositories import store_entities_repo

    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    made = seeded_app["client"].post(
        "/api/v1/agents", json={"name": "From template", "template_entity_id": item["id"]}, headers=_auth(token)
    )
    assert made.status_code == 201, made.text

    r = seeded_app["client"].delete(f"/api/v1/agent-templates/{item['id']}", headers=_auth(token))
    assert r.status_code == 204, r.text
    assert store_entities_repo().get(item["id"])["visibility_status"] == "archived"
    assert item["id"] not in {t["id"] for t in _mine(seeded_app, token)}
    again = seeded_app["client"].delete(f"/api/v1/agent-templates/{item['id']}", headers=_auth(token))
    assert again.status_code == 404
    still = seeded_app["client"].get(f"/api/v1/agents/{made.json()['id']}", headers=_auth(token))
    assert still.status_code == 200
    assert "release-notes writer" in still.json()["instructions"]


def test_creating_an_agent_from_a_template_counts_a_use(seeded_app):
    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    assert item["used_count"] == 0
    for n in range(2):
        r = seeded_app["client"].post(
            "/api/v1/agents", json={"name": f"Copy {n}", "template_entity_id": item["id"]}, headers=_auth(token)
        )
        assert r.status_code == 201, r.text
    listed = next(t for t in _mine(seeded_app, token) if t["id"] == item["id"])
    assert listed["used_count"] == 2

    builtin = seeded_app["client"].post(
        "/api/v1/agents",
        json={"name": "Digest", "template_entity_id": "builtin:weekly-kpi-digest"},
        headers=_auth(token),
    )
    assert builtin.status_code == 201


def test_builtin_detail_carries_instructions_and_schedule(seeded_app):
    r = seeded_app["client"].get(
        "/api/v1/agent-templates/builtin:weekly-kpi-digest", headers=_auth(seeded_app["viewer_token"])
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["section"] == "builtin"
    assert "headline metric" in body["instructions"]
    assert body["greeting"] and body["tone"] == "concise"
    assert body["suggested_schedule"] == {
        "cadence": "cron 0 7 * * 1",
        "text": "Every Monday at 07:00 UTC",
        "prompt": "Write this week's KPI digest for the last full week.",
    }
    missing = seeded_app["client"].get("/api/v1/agent-templates/builtin:nope", headers=_auth(seeded_app["viewer_token"]))
    assert missing.status_code == 404


def test_template_detail_is_readable_by_owner_and_admin_only_while_private(seeded_app):
    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token, tone="friendly")["id"])
    url = f"/api/v1/agent-templates/{item['id']}"
    own = seeded_app["client"].get(url, headers=_auth(token))
    assert own.status_code == 200, own.text
    assert own.json()["section"] == "mine"
    assert own.json()["source_agent_state"] == "linked"
    assert "release-notes writer" in own.json()["instructions"]
    assert seeded_app["client"].get(url, headers=_auth(seeded_app["viewer_token"])).status_code == 404
    admin = seeded_app["client"].get(url, headers=_auth(seeded_app["admin_token"]))
    assert admin.status_code == 200
    assert admin.json()["section"] == "team"
    assert admin.json()["source_agent_state"] is None


def test_edit_template_instructions_greeting_schedule_and_data(seeded_app):
    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    url = f"/api/v1/agent-templates/{item['id']}"
    new_body = _BODY + "\n- Always end with a one-line summary."
    r = seeded_app["client"].patch(
        url,
        json={
            "instructions": new_body,
            "greeting": "Paste the changelog diff.",
            "tone": "friendly",
            "category": "general",
            "suggested_schedule": "cron 0 7 * * 1",
            "suggested_schedule_prompt": "Write notes for last week's merges.",
            "suggested_data": ["Release log", "release log", " "],
        },
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["category"] == "General"
    assert r.json()["schedule_text"] == "Mondays at 07:00 UTC"
    detail = seeded_app["client"].get(url, headers=_auth(token)).json()
    assert detail["instructions"].endswith("Always end with a one-line summary.")
    assert detail["greeting"] == "Paste the changelog diff."
    assert detail["suggested_schedule"]["prompt"] == "Write notes for last week's merges."
    assert detail["suggested_data_names"] == ["Release log"]
    assert detail["suggested_data"] == []
    assert detail["source_agent_state"] == "linked"

    cleared = seeded_app["client"].patch(url, json={"suggested_schedule": "", "category": ""}, headers=_auth(token))
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["schedule_text"] is None and cleared.json()["category"] is None


def test_edit_template_refuses_bad_content(seeded_app):
    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    url = f"/api/v1/agent-templates/{item['id']}"
    for body, code in (
        ({"instructions": "short"}, "template_instructions_too_short"),
        ({"category": "Astrology"}, "template_category_unknown"),
        ({"suggested_schedule": "whenever"}, "template_schedule_invalid"),
        ({"greeting": "x" * 501}, "template_greeting_too_long"),
    ):
        r = seeded_app["client"].patch(url, json=body, headers=_auth(token))
        assert r.status_code == 400, (body, r.text)
        assert r.json()["detail"]["code"] == code


def test_template_suggested_data_attaches_existing_packages(seeded_app):
    from src.repositories import data_packages_repo

    token = seeded_app["admin_token"]
    pkg = data_packages_repo().create(
        name="Release log", slug="release-log", description="d", icon=None, color=None, created_by="admin"
    )
    pkg_id = pkg["id"] if isinstance(pkg, dict) else pkg
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    url = f"/api/v1/agent-templates/{item['id']}"
    r = seeded_app["client"].patch(url, json={"suggested_data": ["release log", "Missing pack"]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    detail = seeded_app["client"].get(url, headers=_auth(token)).json()
    assert detail["suggested_data"] == [{"name": "Release log", "package_id": pkg_id}]
    made = seeded_app["client"].post(
        "/api/v1/agents", json={"name": "", "template_entity_id": item["id"]}, headers=_auth(token)
    )
    assert made.status_code == 201, made.text
    assert made.json()["knowledge"] == [pkg_id]


def test_update_from_agent_keeps_schedule_and_category(seeded_app):
    token = seeded_app["analyst_token"]
    agent = _make_agent(seeded_app, token)
    item = _save(seeded_app, token, agent["id"])
    url = f"/api/v1/agent-templates/{item['id']}"
    seeded_app["client"].patch(url, json={"category": "Sales", "suggested_schedule": "daily 07:00"}, headers=_auth(token))
    r = seeded_app["client"].post(f"{url}/update-from-agent", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["category"] == "Sales"
    assert r.json()["schedule_text"] == "Every day at 07:00 UTC"


def test_template_saved_without_agent_link_says_why(seeded_app):
    mine = _publish(seeded_app, seeded_app["analyst_token"], "old-tpl", "private")
    r = seeded_app["client"].get(f"/api/v1/agent-templates/{mine}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["source_agent_state"] == "never_linked"


def test_update_from_agent_links_a_template_saved_without_one(seeded_app):
    from app.api.store import _entity_dir

    token = seeded_app["analyst_token"]
    mine = _publish(seeded_app, token, "old-linkless-tpl", "private")
    agent = _make_agent(seeded_app, token, tone="formal")
    url = f"/api/v1/agent-templates/{mine}"

    r = seeded_app["client"].post(f"{url}/update-from-agent", json={"agent_id": agent["id"]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["source_agent_id"] == agent["id"]
    text = next((_entity_dir(mine) / "plugin" / "agents").glob("*.md")).read_text()
    assert f"source_agent: {agent['id']}" in text and "tone: formal" in text
    detail = seeded_app["client"].get(url, headers=_auth(token)).json()
    assert detail["source_agent_state"] == "linked"
    assert seeded_app["client"].post(f"{url}/update-from-agent", headers=_auth(token)).status_code == 200


def test_update_from_agent_refuses_an_agent_you_do_not_own(seeded_app):
    token = seeded_app["analyst_token"]
    mine = _publish(seeded_app, token, "old-linkless-tpl-2", "private")
    theirs = _make_agent(seeded_app, seeded_app["admin_token"])
    r = seeded_app["client"].post(
        f"/api/v1/agent-templates/{mine}/update-from-agent", json={"agent_id": theirs["id"]}, headers=_auth(token)
    )
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "agent_not_found"
    r = seeded_app["client"].post(
        f"/api/v1/agent-templates/{mine}/update-from-agent", json={"agent_id": "nope"}, headers=_auth(token)
    )
    assert r.status_code == 404


def test_store_approved_template_reads_as_shared_with_everyone_and_can_be_made_private(seeded_app):
    from src.repositories import store_entities_repo

    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    store_entities_repo().set_visibility(item["id"], "approved")
    listed = next(t for t in _mine(seeded_app, token) if t["id"] == item["id"])
    assert listed["access"] == "everyone" and listed["shared_with"] == ["Everyone"]
    state = seeded_app["client"].get(f"/api/sharing/store_entity/{item['id']}", headers=_auth(token))
    assert state.status_code == 200, state.text
    assert state.json()["group_ids"] == ["everyone"]
    assert state.json()["visibility"] == "workspace"

    off = seeded_app["client"].put(f"/api/sharing/store_entity/{item['id']}", json={"group_ids": []}, headers=_auth(token))
    assert off.status_code == 200, off.text
    assert off.json()["visibility"] == "private"
    assert store_entities_repo().get(item["id"])["visibility_status"] == "hidden"
    assert next(t for t in _mine(seeded_app, token) if t["id"] == item["id"])["access"] == "private"


def test_a_shared_template_reaches_its_group_only_after_review(seeded_app):
    from src.repositories import (
        resource_grants_repo,
        store_submissions_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    token = seeded_app["analyst_token"]
    item = _save(seeded_app, token, _make_agent(seeded_app, token)["id"])
    group = user_groups_repo().create(name="tpl-review-readers", description="test", created_by="admin1")
    user_group_members_repo().add_member("viewer1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(group["id"], "store_entity", item["id"], assigned_by="admin1")
    submissions = store_submissions_repo()

    def submit(status: str) -> None:
        submissions.create(
            submitter_id="analyst1",
            submitter_email=None,
            type="agent",
            name=item["name"],
            version="v1",
            status=status,
            entity_id=item["id"],
        )

    url = f"/api/v1/agent-templates/{item['id']}"
    viewer = _auth(seeded_app["viewer_token"])
    submit("pending_llm")
    assert seeded_app["client"].get(url, headers=viewer).status_code == 404
    submit("blocked_llm")
    assert seeded_app["client"].get(url, headers=viewer).status_code == 404
    submit("approved")
    assert seeded_app["client"].get(url, headers=viewer).status_code == 200


def test_a_template_everyone_can_use_lists_no_group_still_waiting():
    from app.api.agent_templates import ShareView
    from src.grant_scopes import EVERYONE_TARGET_ID

    view = ShareView.__new__(ShareView)
    view.owner_view = True
    view.grants = {}
    view.pending = {"t1": {"g_fin", "g_ops"}, "t2": {"g_fin"}}
    view.declined = {"t1": {"g_hr"}}
    view.names = {"g_fin": "Finance", "g_ops": "Sales Ops", "g_hr": "HR"}
    everyone = view.fields({"id": "t1", "visibility_status": "approved"})
    assert everyone == {"access": "everyone", "shared_with": ["Everyone"], "waiting_for": [], "declined_for": []}
    view.grants = {"t2": {EVERYONE_TARGET_ID}}
    assert view.fields({"id": "t2", "visibility_status": "hidden"})["waiting_for"] == []
    private = view.fields({"id": "t3", "visibility_status": "hidden"})
    assert private["access"] == "private"
    view.pending["t3"] = {"g_fin"}
    assert view.fields({"id": "t3", "visibility_status": "hidden"})["waiting_for"] == ["Finance"]


def test_review_flagged_template_is_reported_and_owner_cannot_delete(seeded_app):
    from src.repositories import store_submissions_repo

    token = seeded_app["analyst_token"]
    agent = _make_agent(seeded_app, token)
    item = _save(seeded_app, token, agent["id"])
    client = seeded_app["client"]

    def own():
        sections = client.get("/api/v1/agent-templates", headers=_auth(token)).json()["sections"]
        mine = next(s for s in sections if s["key"] == "mine")["templates"]
        return next(t for t in mine if t["id"] == item["id"])

    assert own()["review_blocked"] is False
    store_submissions_repo().create(
        submitter_id="analyst1",
        submitter_email=None,
        type="agent",
        name="x",
        version="v2",
        status="blocked_llm",
        entity_id=item["id"],
    )
    assert own()["review_blocked"] is True
    assert own()["pending_review"] is False
    r = client.delete(f"/api/v1/agent-templates/{item['id']}", headers=_auth(token))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "quarantined_owner_cannot_delete"
