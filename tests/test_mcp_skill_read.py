from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from pathlib import Path

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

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


def test_switch_off_answers_not_found_before_anything_else(env, monkeypatch):
    _marketplace(env["data_dir"], "mk", {"pub": {"guide": _skill_text("Guide", "text")}})
    _grant("analyst1", "mk", "pub")
    _set_switch(monkeypatch, False)

    assert _get(env["client"], env["analyst_token"], name="guide").status_code == 404
    assert _get(env["client"], env["analyst_token"], name="..").status_code == 404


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


@pytest.mark.parametrize("on", [False, True])
def test_the_tool_is_listed_only_while_the_switch_is_on(monkeypatch, on):
    from app.api.mcp.foundation_tools import feature_hidden_tool_names

    _set_switch(monkeypatch, on)

    assert ("skill_read" in feature_hidden_tool_names()) is not on


@pytest.mark.parametrize("on", [False, True])
def test_sse_initialization_carries_the_skill_guidance_only_while_on(monkeypatch, on):
    import app.api.mcp_http as mcp_mod

    _set_switch(monkeypatch, on)

    instructions = mcp_mod.mcp._lowlevel_server.create_initialization_options().instructions

    assert instructions.startswith("Agnes is a self-hosted AI harness")
    assert ("`skill_read`" in instructions) is on


@pytest.mark.parametrize("on", [False, True])
def test_streamable_initialize_carries_the_skill_guidance_only_while_on(seeded_app_fresh, monkeypatch, on):
    _set_switch(monkeypatch, on)
    with seeded_app_fresh["client"] as client:
        r = client.post(
            "/api/mcp/http",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "skill-read-test", "version": "0"},
                },
            },
            headers={
                "Authorization": f"Bearer {_pat()}",
                "Accept": "application/json, text/event-stream",
            },
            follow_redirects=True,
        )
    assert r.status_code == 200, r.text[:300]
    payload = _jsonrpc_result(r.text)
    assert payload["instructions"].startswith("Agnes is a self-hosted AI harness")
    assert ("`skill_read`" in payload["instructions"]) is on


def _pat() -> str:
    from tests.test_mcp_transport_auth_parity import _mint_pat

    return _mint_pat()[0]


def _jsonrpc_result(text: str) -> dict:
    stripped = text.strip()
    if stripped.startswith("{"):
        return json.loads(stripped)["result"]
    data = [line[len("data:") :].strip() for line in stripped.splitlines() if line.startswith("data:")]
    return json.loads(data[-1])["result"]
