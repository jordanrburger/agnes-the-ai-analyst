from __future__ import annotations

from types import SimpleNamespace


def _sessions(monkeypatch, tool_search: bool):
    from app import switches

    profiles = {"chat_designer": "workflow-designer", "chat_plain": None}
    repo = SimpleNamespace(get_session=lambda chat_id: SimpleNamespace(profile=profiles.get(chat_id)))
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: repo)
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: tool_search if name == "chat_tool_search" else real(name, *a, **k),
    )


def test_a_workflow_designer_session_gets_its_workflow_tools_without_a_tool_search(monkeypatch):
    from app.chat import tool_search

    _sessions(monkeypatch, tool_search=True)
    designer = tool_search.always_loaded_tool_names("chat_designer")
    plain = tool_search.always_loaded_tool_names("chat_plain")

    assert {"workflow_show", "workflow_edit_preview", "workflow_dsl", "query"} <= designer
    assert {"collections_list", "collection_get", "artifact_settings"} <= designer
    assert "workflow_edit_preview" not in plain and "query" in plain
    assert plain == tool_search.always_loaded_tool_names(None)


def test_with_the_switch_off_only_the_designer_keeps_its_tools_loaded(monkeypatch):
    import asyncio

    from app.api import mcp_streamable

    _sessions(monkeypatch, tool_search=False)
    monkeypatch.setattr(mcp_streamable, "_transport_label", lambda: "native")

    async def listing(_ctx):
        return {"tools": [{"name": "workflow_edit_preview"}, {"name": "query"}]}

    def listed(session_id):
        monkeypatch.setattr(mcp_streamable, "_current_chat_session_id", lambda: session_id)
        return asyncio.run(mcp_streamable._mark_always_loaded_tools(SimpleNamespace(method="tools/list"), listing))

    designer = listed("chat_designer")["tools"]
    assert designer[0]["_meta"] == {"anthropic/alwaysLoad": True}
    assert "_meta" not in designer[1]
    assert all("_meta" not in tool for tool in listed("chat_plain")["tools"])
