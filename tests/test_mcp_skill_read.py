from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from pathlib import Path

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from tests.test_mcp_passthrough_live_registration import live_agnes  # noqa: F401

ROUTE = "/api/v2/marketplace/skill"
SWITCH = "mcp_skill_read"


def _set_switch(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == SWITCH else real(name))


def _skill_text(name: str, body: str, description: str = "Does a thing.") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body}"


def _write_skill(data_dir: Path, marketplace_id: str, plugin: str, skill: str, text: str, *, root: bool = False):
    base = data_dir / "marketplaces" / marketplace_id
    plugin_root = base if root else base / "plugins" / plugin
    skill_md = plugin_root / "skills" / skill / "SKILL.md"
    skill_md.parent.mkdir(parents=True, exist_ok=True)
    skill_md.write_text(text, encoding="utf-8")
    return skill_md


def _marketplace(data_dir: Path, marketplace_id: str, plugins: dict[str, dict[str, str]], *, root: bool = False):
    from src.repositories import marketplace_plugins_repo, marketplace_registry_repo

    marketplace_registry_repo().register(
        id=marketplace_id, name=marketplace_id, url=f"https://example.test/{marketplace_id}.git"
    )
    entries = []
    for plugin, skills in plugins.items():
        entry = {"name": plugin, "version": "1.0", "description": "fixture"}
        if root:
            entry["source"] = "./"
        entries.append(entry)
        for skill, text in skills.items():
            _write_skill(data_dir, marketplace_id, plugin, skill, text, root=root)
    marketplace_plugins_repo().replace_for_marketplace(marketplace_id, entries)


def _grant(user_id: str, marketplace_id: str, plugin: str) -> str:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"skill-read-{uuid.uuid4().hex[:8]}", description=None)
    user_group_members_repo().add_member(user_id, group["id"], source="admin")
    return resource_grants_repo().create(group["id"], "marketplace_plugin", f"{marketplace_id}/{plugin}")


def _get(client, token, **params):
    return client.get(ROUTE, params=params, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def env(seeded_app, monkeypatch):
    _set_switch(monkeypatch, True)
    app = seeded_app["client"].app
    real_async_client = httpx.AsyncClient

    def _asgi_async_client(*args, **kwargs):
        return real_async_client(transport=httpx.ASGITransport(app=app), base_url="http://t")

    monkeypatch.setattr(httpx, "AsyncClient", _asgi_async_client)

    import app.api.mcp_http as mcp_mod

    def call_tool(token: str, **kwargs):
        reset = mcp_mod._current_token.set(token)
        try:
            return asyncio.run(mcp_mod.skill_read(**kwargs))
        finally:
            mcp_mod._current_token.reset(reset)

    return {**seeded_app, "data_dir": seeded_app["env"]["data_dir"], "call_tool": call_tool}


def test_granted_skill_returns_its_full_body_and_content_hash(env):
    body = "# Publisher\n\nStep one.\n"
    _marketplace(env["data_dir"], "mk", {"pub": {"artifact-publisher": _skill_text("Publishing", body)}})
    _grant("analyst1", "mk", "pub")

    r = _get(env["client"], env["analyst_token"], name="artifact-publisher")

    assert r.status_code == 200, r.text
    got = r.json()
    assert got["marketplace_id"] == "mk"
    assert got["plugin_name"] == "pub"
    assert got["skill_name"] == "artifact-publisher"
    assert got["name"] == "Publishing"
    assert got["body"] == body
    assert got["content_hash"] == hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert got["total_chars"] == len(body)


@pytest.mark.parametrize("case", ["ungranted", "nonexistent", "admin_disabled"])
def test_unreadable_skill_is_the_same_not_found(env, case):
    from src.repositories import marketplace_plugins_repo

    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "text")}})
    if case != "ungranted":
        _grant("analyst1", "mk", "pub")
    if case == "admin_disabled":
        marketplace_plugins_repo().set_admin_disabled("mk", "pub", True)
    name = "missing" if case == "nonexistent" else "guide"

    r = _get(env["client"], env["analyst_token"], name=name)
    baseline = _get(env["client"], env["analyst_token"], name="never-existed")

    assert r.status_code == 404, r.text
    assert r.json() == baseline.json()


def test_switch_off_answers_not_found_after_authentication(env, monkeypatch):
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "text")}})
    _grant("analyst1", "mk", "pub")
    _set_switch(monkeypatch, False)

    assert env["client"].get(ROUTE, params={"name": "guide"}).status_code == 401
    assert _get(env["client"], env["analyst_token"], name="guide").status_code == 404
    assert _get(env["client"], env["analyst_token"], name="..").status_code == 404


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads files regardless of their mode")
def test_an_unreadable_duplicate_does_not_block_a_readable_skill(env):
    _marketplace(env["data_dir"], "mk-a", {"pub": {"guide": _skill_text("Guide", "readable body")}})
    _marketplace(env["data_dir"], "mk-b", {"pub": {"guide": _skill_text("Guide", "locked body")}})
    locked = env["data_dir"] / "marketplaces" / "mk-b" / "plugins" / "pub" / "skills" / "guide" / "SKILL.md"
    locked.chmod(0)
    try:
        r = _get(env["client"], env["admin_token"], name="guide")
    finally:
        locked.chmod(0o644)

    assert r.status_code == 200, r.text
    assert r.json()["marketplace_id"] == "mk-a"


def test_ambiguity_lists_only_the_visible_candidates(env):
    for mk in ("mk-a", "mk-b", "mk-hidden"):
        _marketplace(env["data_dir"], mk, {"pub": {"guide": _skill_text("Guide", f"from {mk}")}})
    _grant("analyst1", "mk-a", "pub")
    _grant("analyst1", "mk-b", "pub")

    r = _get(env["client"], env["analyst_token"], name="guide")

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "ambiguous"
    assert {(c["marketplace_id"], c["plugin_name"]) for c in detail["candidates"]} == {
        ("mk-a", "pub"),
        ("mk-b", "pub"),
    }
    assert detail["omitted"] == 0
    narrowed = _get(env["client"], env["analyst_token"], name="guide", marketplace="mk-b")
    assert narrowed.status_code == 200
    assert narrowed.json()["body"] == "from mk-b"
    tool = env["call_tool"](env["analyst_token"], skill_name="guide")
    assert tool["error"] == "ambiguous"
    assert len(tool["candidates"]) == 2


def test_a_hidden_duplicate_does_not_make_a_visible_skill_ambiguous(env):
    _marketplace(env["data_dir"], "mk-a", {"pub": {"guide": _skill_text("Guide", "visible")}})
    _marketplace(env["data_dir"], "mk-hidden", {"pub": {"guide": _skill_text("Guide", "hidden")}})
    _grant("analyst1", "mk-a", "pub")

    r = _get(env["client"], env["analyst_token"], name="guide")

    assert r.status_code == 200, r.text
    assert r.json()["body"] == "visible"


def test_root_source_plugin_skill_is_readable(env):
    _marketplace(env["data_dir"], "single", {"solo": {"guide": _skill_text("Guide", "at the root")}}, root=True)
    _grant("analyst1", "single", "solo")

    r = _get(env["client"], env["analyst_token"], name="guide", plugin="solo")

    assert r.status_code == 200, r.text
    assert r.json()["body"] == "at the root"


def test_an_agent_token_does_not_widen_to_its_owners_grants(env):
    from app.auth.access import mint_agent_session_jwt
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "owner only")}})
    _grant("analyst1", "mk", "pub")
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="analyst1",
        name="Skill Reader",
        slug=f"skill-reader-{uuid.uuid4().hex[:8]}",
        plugins_mode="selected",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    session = chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB, agent_id=agent_id)

    assert _get(env["client"], env["analyst_token"], name="guide").status_code == 200
    assert _get(env["client"], mint_agent_session_jwt(session.id), name="guide").status_code == 404


@pytest.mark.parametrize(
    ("param", "value"),
    [
        ("name", ""),
        ("name", "."),
        ("name", ".."),
        ("name", "a/b"),
        ("name", "a\\b"),
        ("name", "/etc"),
        ("name", "a\x00b"),
        ("plugin", ""),
        ("plugin", ".."),
        ("marketplace", "../mk"),
    ],
)
def test_names_that_are_not_one_path_segment_are_rejected(env, param, value):
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "text")}})
    _grant("analyst1", "mk", "pub")
    params = {"name": "guide", param: value}

    assert _get(env["client"], env["admin_token"], **params).status_code == 422


def _read_all(env, token, budget_check=None, **ident):
    parts = []
    result = env["call_tool"](token, **ident)
    while True:
        assert "error" not in result, result
        parts.append(result)
        if budget_check:
            budget_check(result)
        if result["next_offset"] is None:
            return parts
        result = env["call_tool"](
            token,
            skill_name=result["skill_name"],
            plugin_name=result["plugin_name"],
            marketplace_id=result["marketplace_id"],
            offset=result["next_offset"],
            expected_content_hash=result["content_hash"],
        )


def test_the_tool_pages_a_large_body_into_parts_that_concatenate_exactly(env, monkeypatch):
    from src.mcp_tooling import wire_size

    budget = 1500
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(budget))
    long_line = "x" * 3000
    body = "".join(f'Řádek {i}: "quoted" \\ back\tslash — ✓\n' for i in range(120)) + long_line + "\nend"
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", body, "d" * 900)}})
    _grant("analyst1", "mk", "pub")

    def fits(part):
        assert wire_size(part) <= budget

    parts = _read_all(env, env["analyst_token"], fits, skill_name="guide")

    assert len(parts) > 3
    assert "".join(p["text"] for p in parts) == body
    assert all(p["content_hash"] == parts[0]["content_hash"] for p in parts)
    assert all(p["total_chars"] == len(body) for p in parts)
    assert any(not p["text"].endswith("\n") and p["next_offset"] is not None for p in parts)


def test_a_continuation_without_the_content_hash_is_refused(env):
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "abc")}})
    _grant("analyst1", "mk", "pub")

    result = env["call_tool"](env["analyst_token"], skill_name="guide", offset=1)

    assert result["error"] == "content_hash_required"
    assert "text" not in result


def test_content_changed_between_parts_is_refused(env, monkeypatch):
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "1200")
    body = "line\n" * 600
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", body)}})
    _grant("analyst1", "mk", "pub")
    first = env["call_tool"](env["analyst_token"], skill_name="guide")
    _write_skill(env["data_dir"], "mk", "pub", "guide", _skill_text("Guide", "edited\n" * 600))

    result = env["call_tool"](
        env["analyst_token"],
        skill_name="guide",
        plugin_name="pub",
        marketplace_id="mk",
        offset=first["next_offset"],
        expected_content_hash=first["content_hash"],
    )

    assert result["error"] == "content_changed"
    assert "text" not in result


def test_a_grant_revoked_between_parts_refuses_the_next_part(env, monkeypatch):
    from src.repositories import resource_grants_repo

    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "1200")
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "line\n" * 600)}})
    grant_id = _grant("analyst1", "mk", "pub")
    first = env["call_tool"](env["analyst_token"], skill_name="guide")
    resource_grants_repo().delete(grant_id)

    result = env["call_tool"](
        env["analyst_token"],
        skill_name="guide",
        offset=first["next_offset"],
        expected_content_hash=first["content_hash"],
    )

    assert result["error"] == "skill_not_found"
    assert "text" not in result


def test_the_switch_turned_off_between_parts_refuses_the_next_part(env, monkeypatch):
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "1200")
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "line\n" * 600)}})
    _grant("analyst1", "mk", "pub")
    first = env["call_tool"](env["analyst_token"], skill_name="guide")
    _set_switch(monkeypatch, False)

    result = env["call_tool"](
        env["analyst_token"],
        skill_name="guide",
        offset=first["next_offset"],
        expected_content_hash=first["content_hash"],
    )

    assert result["error"] == "skill_not_found"
    assert "text" not in result


def test_offsets_outside_the_body_are_refused_and_the_end_is_an_empty_last_part(env):
    body = "short body"
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", body)}})
    _grant("analyst1", "mk", "pub")
    content_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    call = env["call_tool"]

    assert call(env["analyst_token"], skill_name="guide", offset=-1)["error"] == "offset_out_of_range"
    beyond = call(env["analyst_token"], skill_name="guide", offset=len(body) + 1, expected_content_hash=content_hash)
    assert beyond["error"] == "offset_out_of_range"
    end = call(env["analyst_token"], skill_name="guide", offset=len(body), expected_content_hash=content_hash)
    assert end["text"] == ""
    assert end["next_offset"] is None


def test_a_budget_too_small_for_one_character_names_the_setting(env, monkeypatch):
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "60")
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "body")}})
    _grant("analyst1", "mk", "pub")

    result = env["call_tool"](env["analyst_token"], skill_name="guide")

    assert result["error"] == "budget_too_small"
    assert "AGNES_MCP_SEARCH_MAX_CHARS" in result["message"]


def test_an_empty_or_final_part_still_fits_the_budget(env, monkeypatch):
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "60")
    _marketplace(
        env["data_dir"],
        "mk",
        {"pub": {"empty": "---\nname: Empty\ndescription: nothing here\n---\n", "guide": _skill_text("G", "abc")}},
    )
    _grant("analyst1", "mk", "pub")
    content_hash = hashlib.sha256(b"abc").hexdigest()

    empty = env["call_tool"](env["analyst_token"], skill_name="empty")
    final = env["call_tool"](env["analyst_token"], skill_name="guide", offset=3, expected_content_hash=content_hash)

    assert empty["error"] == "budget_too_small"
    assert final["error"] == "budget_too_small"


def test_an_ambiguity_answer_drops_candidates_until_it_fits_the_budget(env, monkeypatch):
    from src.mcp_tooling import wire_size

    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "1500")
    _marketplace(env["data_dir"], "mk", {f"plugin-{i:02d}": {"guide": _skill_text("Guide", "x")} for i in range(20)})

    result = env["call_tool"](env["admin_token"], skill_name="guide")

    assert result["error"] == "ambiguous"
    assert wire_size(result) <= 1500
    assert result["omitted"] > 0
    assert len(result["candidates"]) + result["omitted"] == 20


def test_an_ambiguity_answer_with_no_room_for_one_candidate_says_the_budget_is_too_small(env, monkeypatch):
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "200")
    _marketplace(
        env["data_dir"], "mk", {"a": {"guide": _skill_text("Guide", "x")}, "b": {"guide": _skill_text("Guide", "y")}}
    )

    result = env["call_tool"](env["admin_token"], skill_name="guide")

    assert result["error"] == "budget_too_small"
    assert "AGNES_MCP_SEARCH_MAX_CHARS" in result["message"]


def _audit_rows() -> list[dict]:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="marketplace.skill.read", limit=20)
    return [{**r, "params": json.loads(r["params"]) if isinstance(r["params"], str) else r["params"]} for r in rows]


def test_reads_and_refused_reads_are_audited_without_the_body(env):
    _marketplace(env["data_dir"], "mk-a", {"pub": {"guide": _skill_text("Guide", "secret body text")}})
    _marketplace(env["data_dir"], "mk-b", {"pub": {"guide": _skill_text("Guide", "other body")}})
    _grant("analyst1", "mk-a", "pub")

    assert _get(env["client"], env["analyst_token"], name="guide").status_code == 200
    assert _get(env["client"], env["analyst_token"], name="missing", plugin="pub").status_code == 404
    _grant("analyst1", "mk-b", "pub")
    assert _get(env["client"], env["analyst_token"], name="guide").status_code == 409

    rows = _audit_rows()
    outcomes = {r["params"]["outcome"]: r for r in rows if r["user_id"] == "analyst1"}
    assert set(outcomes) == {"read", "not_found", "ambiguous"}
    assert outcomes["read"]["result"] == "success"
    assert outcomes["not_found"]["result"] == "denied"
    assert outcomes["not_found"]["params"]["name"] == "missing"
    assert outcomes["not_found"]["params"]["plugin"] == "pub"
    assert outcomes["ambiguous"]["params"]["candidates"] == 2
    assert all("body text" not in json.dumps(r["params"]) for r in rows)


@pytest.mark.parametrize("kind", ["streamable", "sse"])
@pytest.mark.parametrize("on", [False, True])
def test_a_real_connection_lists_the_tool_and_the_guidance_only_while_on(live_agnes, monkeypatch, kind, on):  # noqa: F811
    base, pat = live_agnes
    _set_switch(monkeypatch, on)

    instructions, names = asyncio.run(_connect(kind, base, pat))

    assert instructions.startswith("Agnes is a self-hosted AI harness")
    assert ("`skill_read`" in instructions) is on
    assert ("skill_read" in names) is on
    assert "skills" in names


async def _connect(kind: str, base: str, pat: str) -> tuple[str, set[str]]:
    import httpx2
    from mcp import ClientSession
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamable_http_client

    headers = {"Authorization": f"Bearer {pat}"}
    if kind == "sse":
        async with (
            sse_client(f"{base}/api/mcp/sse", headers=headers) as (read, write),
            ClientSession(read, write) as session,
        ):
            init = await session.initialize()
            return init.instructions or "", {t.name for t in (await session.list_tools()).tools}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30, read=60)) as http,
        streamable_http_client(f"{base}/api/mcp/http/", http_client=http) as (read, write),
        ClientSession(read, write) as session,
    ):
        init = await session.initialize()
        return init.instructions or "", {t.name for t in (await session.list_tools()).tools}


def test_server_instructions_fall_back_to_the_static_text_when_the_switch_cannot_be_read(monkeypatch):
    from app import switches
    from app.api.mcp.foundation_tools import SERVER_INSTRUCTIONS, server_instructions

    def broken(name):
        raise RuntimeError("config unreadable")

    monkeypatch.setattr(switches, "switch_value", broken)

    assert server_instructions() == SERVER_INSTRUCTIONS


def test_native_skill_status_requires_stack_and_only_admin_gets_approval_key(env):
    from src.repositories import user_curated_subscriptions_repo

    market = "native-status"
    _marketplace(env["data_dir"], market, {"docs": {"company-documents": _skill_text("company-documents", "Read.")}})
    _grant("analyst1", market, "docs")
    client = env["client"]
    path = "/api/v2/marketplace/native-skill"
    params = {"marketplace": market, "plugin": "docs", "name": "company-documents"}

    def status(token):
        response = client.get(path, params=params, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        return response.json()

    assert client.get(path, params=params).status_code == 401
    assert status(env["analyst_token"]) == {"state": "not_added", "version": None, "approval_key": None}
    admin = status(env["admin_token"])
    assert admin["state"] == "unpublished"
    assert admin["approval_key"].startswith("native-status/docs/company-documents@")
    user_curated_subscriptions_repo().subscribe("analyst1", market, "docs")
    assert status(env["analyst_token"])["state"] == "unpublished"
    overlay = env["data_dir"] / "state" / "instance.yaml"
    overlay.parent.mkdir(exist_ok=True)
    overlay.write_text(json.dumps({"mcp": {"native_skill_approvals": [admin["approval_key"]]}}))
    assert status(env["analyst_token"]) == {"state": "available", "version": admin["version"], "approval_key": None}


def test_native_skill_approval_for_group_shared_store_skill(env):
    from app.api.mcp.native_skill_catalog import resolve_native_skills
    from app.utils import get_store_dir
    from src.repositories import (
        resource_grants_repo,
        store_entities_repo,
        store_submissions_repo,
        user_group_members_repo,
        user_groups_repo,
        user_store_installs_repo,
    )

    entity_id = uuid.uuid4().hex
    name = "group-documents"
    store_entities_repo().create(
        id=entity_id,
        owner_user_id="viewer1",
        owner_username="viewer",
        type="skill",
        name=name,
        description="Find group documents.",
        category=None,
        version="v1",
        file_size=100,
        visibility_status="hidden",
        synthetic_name=name,
    )
    skill_path = get_store_dir() / entity_id / "plugin" / "skills" / name / "SKILL.md"
    skill_path.parent.mkdir(parents=True)
    skill_path.write_text(_skill_text(name, "Find the document and cite it."), encoding="utf-8")
    submissions = store_submissions_repo()
    reviewed_id = submissions.create(
        submitter_id="viewer1",
        submitter_email="viewer@test.com",
        type="skill",
        name=name,
        version="v1",
        status="approved",
        entity_id=entity_id,
    )
    store_entities_repo().update_history_submission_id(entity_id, 1, reviewed_id)
    client = env["client"]
    params = {"marketplace": "store", "plugin": entity_id}

    def status(token):
        response = client.get(
            "/api/v2/marketplace/native-skill",
            params=params,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        return response.json()

    assert status(env["admin_token"])["approval_key"] is None
    group = user_groups_repo().create(name="Documents approval group", description=None)
    user_group_members_repo().add_member("analyst1", group["id"], source="admin")
    resource_grants_repo().create(group["id"], "store_entity", entity_id)
    user_store_installs_repo().install("analyst1", entity_id)
    admin = status(env["admin_token"])
    assert admin["state"] == "unpublished"
    assert admin["approval_key"].startswith(f"store/{entity_id}/{name}@")

    overlay = env["data_dir"] / "state" / "instance.yaml"
    overlay.parent.mkdir(exist_ok=True)
    overlay.write_text(json.dumps({"mcp": {"native_skill_approvals": [admin["approval_key"]]}}))
    _, available = resolve_native_skills(env["analyst_token"])
    assert [skill.approval_key for skill in available] == [admin["approval_key"]]
    assert resolve_native_skills(env["admin_token"])[1] == ()

    submissions.create(
        submitter_id="viewer1",
        submitter_email="viewer@test.com",
        type="skill",
        name=name,
        version="v1",
        status="blocked_llm",
        entity_id=entity_id,
    )
    assert status(env["admin_token"])["approval_key"] is None
    assert resolve_native_skills(env["analyst_token"])[1] == ()
