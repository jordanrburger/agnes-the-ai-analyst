from __future__ import annotations

import asyncio
import json

import pytest

from src.data_apps import ui_commands
from src.data_apps.views import ViewsError, bind_ui_target, parse_views_file


def _file(ui, tabs=None):
    return json.dumps({"about": "x", "tabs": tabs or [], "ui": ui})


def test_declared_targets_are_parsed_and_listed():
    declaration = parse_views_file(
        _file(
            {
                "targets": [
                    {
                        "name": "open-invoice",
                        "description": "Open one invoice.",
                        "kind": "open",
                        "parameters": [{"name": "invoice_id", "type": "string", "required": True}],
                    },
                    {"name": "go-overdue", "description": "Overdue.", "kind": "navigate", "tab": "overdue"},
                    {"name": "send", "description": "Send.", "kind": "click", "destructive": True},
                ]
            },
            tabs=[{"id": "overdue", "label": "Overdue", "path": "/overdue"}],
        )
    )
    target = declaration.get_ui_target("open-invoice")
    assert target is not None and target.public()["parameters"][0]["required"] is True
    assert declaration.get_ui_target("send").destructive is True
    assert declaration.get_ui_target("go-overdue").tab == "overdue"
    assert bind_ui_target(target, {"invoice_id": "A-1"}) == {"invoice_id": "A-1"}
    with pytest.raises(ViewsError) as missing:
        bind_ui_target(target, {})
    assert missing.value.code == "missing_parameter"
    with pytest.raises(ViewsError) as unknown:
        bind_ui_target(target, {"invoice_id": "A-1", "selector": "#x"})
    assert unknown.value.code == "unknown_parameter"


@pytest.mark.parametrize(
    "ui,code",
    [
        ({"targets": [], "selectors": []}, "ui_invalid"),
        ({"targets": [{"name": "a", "description": "d", "kind": "eval"}]}, "ui_target_kind_invalid"),
        ({"targets": [{"name": "A b", "description": "d", "kind": "open"}]}, "ui_target_name_invalid"),
        ({"targets": [{"name": "a", "description": "d", "kind": "open", "selector": "#x"}]}, "ui_target_invalid"),
        ({"targets": [{"name": "a", "description": "d", "kind": "open", "tab": "nope"}]}, "ui_target_invalid"),
        (
            {"targets": [{"name": "a", "description": "d", "kind": "navigate", "tab": "nope"}]},
            "ui_target_tab_unknown",
        ),
        (
            {"targets": [{"name": "a", "description": "d", "kind": "open"}] * 2},
            "ui_target_name_duplicate",
        ),
        (
            {"targets": [{"name": f"t{i}", "description": "d", "kind": "open"} for i in range(31)]},
            "views_file_too_many_ui_targets",
        ),
    ],
)
def test_invalid_ui_declarations_are_refused(ui, code):
    with pytest.raises(ViewsError) as exc:
        parse_views_file(_file(ui))
    assert exc.value.code == code


def _enqueue(hub, user="u1", slug="app"):
    return hub.enqueue(
        user,
        slug,
        target="t",
        kind="click",
        description="d",
        destructive=False,
        parameters={},
        agent="Agent",
    )


def test_a_command_travels_to_its_person_and_the_answer_comes_back():
    async def scenario():
        hub = ui_commands.UiCommandHub()
        assert not hub.viewer_seen("u1", "app")
        assert await hub.poll("u1", "app", 0) == []
        assert hub.viewer_seen("u1", "app")
        command = _enqueue(hub)
        assert await hub.poll("u2", "app", 0) == []
        waiter = asyncio.create_task(hub.wait_result("u1", "app", command, 5))
        delivered = await hub.poll("u1", "app", 1)
        assert [c["id"] for c in delivered] == [command.id]
        assert not hub.submit_result("u2", "app", command.id, {"ok": True})
        assert hub.submit_result("u1", "app", command.id, {"ok": True, "message": "done"})
        assert (await waiter)["message"] == "done"

    asyncio.run(scenario())


def test_an_unanswered_command_times_out_and_is_dropped():
    async def scenario():
        hub = ui_commands.UiCommandHub()
        command = _enqueue(hub)
        assert await hub.wait_result("u1", "app", command, 0.05) is None
        assert await hub.poll("u1", "app", 0) == []

    asyncio.run(scenario())


def test_the_queue_is_bounded():
    hub = ui_commands.UiCommandHub()
    for _ in range(ui_commands.QUEUE_LIMIT):
        _enqueue(hub)
    with pytest.raises(ui_commands.QueueFull):
        _enqueue(hub)
