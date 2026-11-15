from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from scripts.dev.directory_mocks.common import VENDORS

if TYPE_CHECKING:
    from scripts.dev.directory_mocks.state import Mock
    from scripts.dev.directory_mocks.world import Person

NAMES = (
    "paging",
    "delta",
    "delta_expired",
    "replay",
    "rate_limit",
    "terminate",
    "suspend",
    "email_change",
    "alias_manager",
    "unit_rename",
    "manager_change",
    "bad_permission",
    "token_expired",
    "duplicate_email",
    "rehire",
    "leave",
    "future_hire",
    "org_units_off",
    "scim_entra",
    "scim_okta",
    "pe_webhook_events",
    "pe_webhook_burst",
    "pe_webhook_duplicate",
    "pe_webhook_retry",
    "pe_webhook_bad_signature",
    "pe_webhook_stale",
    "pe_webhook_rotation",
    "pe_webhook_missed",
    "pe_webhook_effective",
    "pe_webhook_private_url",
)

TERMINATE_MODES = ("disable", "soft_delete", "hard_delete")


def _vendors(vendor: str | None) -> tuple[str, ...]:
    return (vendor,) if vendor else VENDORS


def _target(mock: Mock, params: dict, nth: int = 0) -> Person:
    ref = params.get("person")
    if ref:
        found = mock.world.find(str(ref))
        if found is None:
            raise ValueError(f"unknown person {ref}")
        return found
    members = [p for p in mock.world.members("platform") if not p.title.endswith("Lead")]
    return members[nth % len(members)]


def apply(mock: Mock, name: str, vendor: str | None, params: dict) -> dict[str, Any]:
    world = mock.world
    vendors = _vendors(vendor)
    if name == "paging":
        size = int(params.get("page_size", 7))
        for v in vendors:
            mock.flags[v]["page_size"] = size
        return {"page_size": size, "vendors": list(vendors)}
    if name == "delta":
        person = _target(mock, params)
        world.set_title(person, str(params.get("title", "Principal Specialist, Platform")))
        return {"person": person.key, "title": person.title}
    if name == "delta_expired":
        for v in vendors:
            mock.flags[v]["delta_expired"] = int(params.get("count", 1))
        return {"vendors": list(vendors)}
    if name == "replay":
        mock.flags["entra"]["replay"] = 1
        mock.flags["okta"]["late_after_seq"] = world.seq
        return {"vendors": ["entra", "okta"]}
    if name == "rate_limit":
        for v in vendors:
            mock.flags[v]["rate_limit"] = {
                "remaining": int(params.get("count", 1)),
                "retry_after": int(params.get("retry_after", 1)),
                "variant": str(params.get("variant", "default")),
            }
        return {"vendors": list(vendors)}
    if name == "terminate":
        person = _target(mock, params, 1)
        if params.get("date"):
            date = world.today() if params["date"] == "today" else str(params["date"])
            world.hr_terminate(person, date)
            return {"person": person.key, "termination_date": date}
        mode = str(params.get("mode", "disable"))
        if mode not in TERMINATE_MODES:
            raise ValueError(f"mode must be one of {TERMINATE_MODES}")
        {"disable": world.disable, "soft_delete": world.soft_delete, "hard_delete": world.hard_delete}[mode](person)
        return {"person": person.key, "mode": mode}
    if name == "suspend":
        person = _target(mock, params, 2)
        world.suspend(person)
        return {"person": person.key}
    if name == "email_change":
        person = _target(mock, params, 3)
        old = world.change_email(person)
        return {"person": person.key, "old": old, "new": person.email}
    if name == "alias_manager":
        mock.flags["google"]["manager_by_alias"] = True
        person = _target(mock, params, 0)
        manager = world.manager_of(person)
        if manager is not None and manager.alias_email not in manager.aliases:
            world.touch(person)
        return {"person": person.key, "manager": manager.alias_email if manager else None}
    if name == "unit_rename":
        unit_id = str(params.get("unit", "platform"))
        new_name = str(params.get("name", "Platform Engineering"))
        world.rename_unit(unit_id, new_name)
        return {"unit": unit_id, "name": new_name}
    if name == "manager_change":
        person = _target(mock, params)
        manager = (
            world.find(str(params["manager"]))
            if params.get("manager")
            else world.manager_of(world.members("applications")[0])
        )
        if manager is None:
            raise ValueError("unknown manager")
        world.move_manager(person, manager)
        return {"person": person.key, "manager": manager.key}
    if name == "bad_permission":
        for v in vendors:
            mock.flags[v]["bad_permission"] = {"stage": str(params.get("stage", "api"))}
        return {"vendors": list(vendors)}
    if name == "token_expired":
        for v in vendors:
            mock.flags[v]["token_expired"] = int(params.get("count", 1))
        return {"vendors": list(vendors)}
    if name == "duplicate_email":
        person = _target(mock, params, 4)
        other = world.find(str(params["other"])) if params.get("other") else _target(mock, {}, 0)
        world.duplicate_email(person, other)
        return {"person": person.key, "email": other.email}
    if name in HR_NAMES:
        return _hr(mock, name, vendor, params)
    if name.startswith("pe_webhook_"):
        return _pe(mock, name, params)
    raise ValueError(f"unknown scenario {name}")


HR_NAMES = (
    "rehire",
    "leave",
    "future_hire",
    "org_units_off",
    "scim_entra",
    "scim_okta",
)


def _hr(mock: Mock, name: str, vendor: str | None, params: dict) -> dict[str, Any]:
    world = mock.world
    if name == "rehire":
        person = _target(mock, params, 5)
        before = person.wid
        world.rehire(person)
        return {"person": person.key, "employee_id": person.employee_id, "old_wid": before, "new_wid": person.wid}
    if name == "leave":
        person = _target(mock, params, 6)
        world.set_leave(person, bool(params.get("on", True)))
        return {"person": person.key, "on_leave": person.leave}
    if name == "future_hire":
        if params.get("start"):
            person = world.hr_find(str(params["start"]))
            if person is None:
                raise ValueError("unknown future hire")
            world.start_future_hire(person)
            return {"person": person.key, "hire_date": person.hire_date}
        person = world.add_future_hire(int(params.get("days", 30)))
        return {"person": person.key, "employee_id": person.employee_id, "hire_date": person.hire_date}
    if name == "org_units_off":
        mock.flags["personio"]["org_units_off"] = bool(params.get("on", True))
        return {"personio": "org-units answer 412"}
    from scripts.dev.directory_mocks.scim_driver import ScimDriver, httpx_transport

    flavour = name.split("_", 1)[1]
    send = mock.scim_sender or httpx_transport(str(params["base_url"]), str(params["token"]))
    return ScimDriver(flavour, send, world).run(int(params.get("count", 10)))


def _pe(mock: Mock, name: str, params: dict) -> dict[str, Any]:
    world = mock.world
    hooks = mock.webhooks
    person = _target(mock, params, 7)
    if name == "pe_webhook_events":
        sent = sum(
            hooks.emit(event, person)
            for event in ("person.created", "person.updated", "employment.updated", "person.deleted")
        )
        return {"person": person.key, "deliveries": sent}
    if name == "pe_webhook_burst":
        return {
            "person": person.key,
            "deliveries": hooks.emit("person.updated", person, repeat=int(params.get("count", 30))),
        }
    if name == "pe_webhook_duplicate":
        return {"person": person.key, "deliveries": hooks.emit("person.updated", person, twice_with_new_timestamp=True)}
    if name == "pe_webhook_retry":
        total = 0
        for index in range(int(params.get("count", 10))):
            target = list(world.people.values())[index + 1]
            total += hooks.emit("person.updated", target)
        return {"deliveries": total}
    if name == "pe_webhook_bad_signature":
        return {"person": person.key, "deliveries": hooks.emit("person.updated", person, secret="0" * 64)}
    if name == "pe_webhook_stale":
        stale = hooks._timestamp(hooks._now() - timedelta(minutes=int(params.get("minutes", 6))))
        return {"person": person.key, "deliveries": hooks.emit("person.updated", person, timestamp=stale)}
    if name == "pe_webhook_rotation":
        rotated = 0
        for subscription in hooks.subscriptions.values():
            subscription["previous"].append({**subscription["active"], "expires": hooks._now() + timedelta(days=7)})
            subscription["active"] = hooks._new_secret()
            rotated += 1
        return {"rotated": rotated, "deliveries": hooks.emit("person.updated", person)}
    if name == "pe_webhook_missed":
        hooks.suppressed = True
        try:
            world.set_title(person, str(params.get("title", "Staff Specialist, Platform")))
        finally:
            hooks.suppressed = False
        return {"person": person.key, "title": person.title}
    if name == "pe_webhook_effective":
        today = world.today()
        sent = 0
        for worker in world.hr_workers():
            if worker.hire_date == today:
                sent += hooks.emit("employment.started", worker)
            if worker.hr_end_date == today:
                sent += hooks.emit("employment.terminated", worker)
        return {"deliveries": sent, "date": today}
    mock.flags["personio"]["private_urls"] = bool(params.get("on", True))
    return {"personio": "registration answers 422 for every host"}
