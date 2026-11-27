from __future__ import annotations

import asyncio

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from tests.test_mcp_skill_read import _grant, _marketplace, _set_switch, _skill_text

PLUGINS = 30
PER_PLUGIN = 10
TARGET = {"marketplace_id": "mk", "plugin_name": "zz-bot-onboarding", "skill_name": "setup"}


def _filler(i: int) -> str:
    return f"Step {i}: " + "do the routine thing carefully. " * 15


def _three_hundred_skills(data_dir) -> None:
    plugins = {
        f"plugin-{p:02d}": {
            f"skill-{p:02d}-{s}": _skill_text(f"Skill {p}.{s}", _filler(s), f"Routine helper number {p}.{s}.")
            for s in range(PER_PLUGIN)
        }
        for p in range(PLUGINS - 1)
    }
    tail = {f"skill-tail-{s}": _skill_text(f"Tail {s}", _filler(s), "Routine helper.") for s in range(PER_PLUGIN - 1)}
    tail["setup"] = _skill_text("Setup", "# Setup\n\nConnect the bot to its workspace.\n", "Configure a bot.")
    plugins[TARGET["plugin_name"]] = tail
    _marketplace(data_dir, "mk", plugins)


def _grant_all(user_id: str) -> None:
    from src.repositories import marketplace_plugins_repo

    for row in marketplace_plugins_repo().list_all():
        _grant(user_id, row["marketplace_id"], row["name"])


@pytest.fixture
def env(seeded_app, monkeypatch):
    app = seeded_app["client"].app
    real_async_client = httpx.AsyncClient

    def _asgi_async_client(*args, **kwargs):
        return real_async_client(transport=httpx.ASGITransport(app=app), base_url="http://t")

    monkeypatch.setattr(httpx, "AsyncClient", _asgi_async_client)
    import app.api.mcp_http as mcp_mod

    def call(tool: str, **kwargs):
        reset = mcp_mod._current_token.set(seeded_app["analyst_token"])
        try:
            return asyncio.run(getattr(mcp_mod, tool)(**kwargs))
        finally:
            mcp_mod._current_token.reset(reset)

    _three_hundred_skills(seeded_app["env"]["data_dir"])
    _grant_all("analyst1")
    return call


def _key(entry: dict) -> tuple[str, str, str]:
    return entry["marketplace_id"], entry["plugin_name"], entry["skill_name"]


def _all_pages(call, **kwargs) -> list[dict]:
    from src.mcp_tooling import search_max_chars, wire_size

    pages = [call("skills", **kwargs)]
    while pages[-1]["has_more"]:
        pages.append(call("skills", cursor=pages[-1]["next_cursor"], **kwargs))
    assert all(wire_size(p) <= search_max_chars() for p in pages)
    return pages


@pytest.mark.parametrize("query", ["setup", "configure"])
def test_a_tail_skill_among_300_is_found_by_keyword_and_read_in_two_calls(env, monkeypatch, query):
    _set_switch(monkeypatch, True)

    found = env("skills", query=query)
    hit = found["skills"][0]
    read = env("skill_read", skill_name=hit["skill_name"], plugin_name=hit["plugin_name"], marketplace_id="mk")

    assert _key(hit) == tuple(TARGET.values())
    assert "body" not in hit
    assert "skill_read" in found["next_step"]
    assert read["text"].startswith("# Setup")


@pytest.mark.parametrize("skill_read_on", [True, False])
def test_paging_without_query_reaches_every_one_of_300_skills_exactly_once(env, monkeypatch, skill_read_on):
    _set_switch(monkeypatch, skill_read_on)

    pages = _all_pages(env)
    listed = [_key(e) for p in pages for e in p["skills"]]

    assert len(pages) > 1
    assert len(listed) == len(set(listed)) == PLUGINS * PER_PLUGIN == pages[0]["total"]
    assert {p["total"] for p in pages} == {PLUGINS * PER_PLUGIN}
    assert tuple(TARGET.values()) in listed
    assert all(("body" in e) is not skill_read_on for p in pages for e in p["skills"])
    assert not any(e.get("truncated") for p in pages for e in p["skills"])


def test_without_skill_read_a_keyword_finds_the_skill_with_its_body(env, monkeypatch):
    _set_switch(monkeypatch, False)

    found = env("skills", query="bot onboarding setup")

    assert [_key(e) for e in found["skills"]] == [tuple(TARGET.values())]
    assert found["skills"][0]["body"].startswith("# Setup")
    assert found["has_more"] is False


def test_a_cursor_from_another_query_is_refused(env, monkeypatch):
    _set_switch(monkeypatch, True)
    first = env("skills")

    assert env("skills", query="routine", cursor=first["next_cursor"])["error"] == "invalid_cursor"


def test_a_page_after_a_plugin_left_continues_without_skipping_a_skill():
    from app.api.mcp.skill_index import skills_index

    def skill(p: int, s: int) -> dict:
        return {"marketplace_id": "mk", "plugin_name": f"p{p}", "skill_name": f"s{s}", "description": "d" * 300}

    every = [skill(p, s) for p in range(4) for s in range(10)]
    first = skills_index(every, skill_read_on=True, budget=6000)
    seen = {e["plugin_name"] for e in first["skills"]}
    rest = [s for s in every if s["plugin_name"] not in seen or s["plugin_name"] == "p3"]
    tail = [first]
    while tail[-1]["has_more"]:
        tail.append(skills_index(rest, skill_read_on=True, budget=6000, cursor=tail[-1]["next_cursor"]))

    listed = [(e["plugin_name"], e["skill_name"]) for p in tail for e in p["skills"]]
    unseen = [(s["plugin_name"], s["skill_name"]) for s in rest]
    assert first["has_more"] and "p0" in seen
    assert [k for k in unseen if k not in listed] == []
    assert len(listed) == len(set(listed))


def test_a_continuation_whose_match_mode_changed_asks_for_a_restart():
    from app.api.mcp.skill_index import skills_index

    tax = [
        {"marketplace_id": "mk", "plugin_name": "tax", "skill_name": f"filing-{i}", "description": "d" * 300}
        for i in range(20)
    ]
    other = [{"marketplace_id": "mk", "plugin_name": "misc", "skill_name": "tax-notes", "description": "notes"}]
    first = skills_index(tax + other, query="tax filing", skill_read_on=True, budget=3000)

    assert first["match"] == "every_word" and first["has_more"]
    assert (
        skills_index(other, query="tax filing", cursor=first["next_cursor"], skill_read_on=True, budget=3000)["error"]
        == "results_changed"
    )
