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


def test_a_closed_view_stops_counting_as_present_at_once():
    async def scenario():
        hub = ui_commands.UiCommandHub()
        poll = asyncio.create_task(hub.poll("u1", "app", 5))
        while not hub.viewer_seen("u1", "app"):
            await asyncio.sleep(0)
        assert hub.viewer_seen("u1", "app")
        poll.cancel()
        with pytest.raises(asyncio.CancelledError):
            await poll
        assert not hub.viewer_seen("u1", "app")

    asyncio.run(scenario())


def test_declared_values_are_enforced_and_read_only_is_declared():
    from src.data_apps.views import bind_action

    declaration = parse_views_file(
        json.dumps(
            {
                "about": "x",
                "identity_headers": {"x-user-email": "{email}"},
                "actions": [
                    {
                        "name": "list-invoices",
                        "description": "List.",
                        "path": "/api/invoices",
                        "read_only": True,
                        "parameters": [{"name": "status", "type": "string", "oneOf": ["open", "paid"]}],
                    },
                    {"name": "pay", "description": "Pay.", "path": "/api/pay"},
                ],
                "ui": {
                    "targets": [
                        {
                            "name": "filter",
                            "description": "Filter.",
                            "kind": "fill",
                            "parameters": [{"name": "status", "type": "string", "enum": ["open", "paid"]}],
                        }
                    ]
                },
            }
        )
    )
    action = declaration.get_action("list-invoices")
    assert action.read_only is True and declaration.get_action("pay").read_only is False
    assert action.public()["parameters"][0]["oneOf"] == ["open", "paid"]
    assert bind_action(action, {"status": "paid"})[1] == {"status": "paid"}
    with pytest.raises(ViewsError) as bad:
        bind_action(action, {"status": "void"})
    assert bad.value.code == "invalid_parameter"
    assert bad.value.detail["parameter"] == "status" and "paid" in bad.value.detail["expected"]
    with pytest.raises(ViewsError) as bad_ui:
        bind_ui_target(declaration.get_ui_target("filter"), {"status": "void"})
    assert bad_ui.value.code == "invalid_parameter"


def test_closing_one_tab_keeps_the_other_tab_present_and_polling():
    async def scenario():
        hub = ui_commands.UiCommandHub()
        first = asyncio.create_task(hub.poll("u1", "app", 5))
        second = asyncio.create_task(hub.poll("u1", "app", 0.2))
        while len(getattr(hub._slots.get(("u1", "app")), "pollers", ())) < 2:
            await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert hub.viewer_seen("u1", "app")
        assert await second == []

    asyncio.run(scenario())
