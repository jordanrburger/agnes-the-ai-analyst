from __future__ import annotations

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
    "scim_entra",
    "scim_okta",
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
    return members[nth]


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
    if name in ("scim_entra", "scim_okta"):
        from scripts.dev.directory_mocks.scim_driver import ScimDriver, httpx_transport

        send = mock.scim_sender or httpx_transport(str(params["base_url"]), str(params["token"]))
        return ScimDriver(name.split("_", 1)[1], send, world).run(int(params.get("count", 10)))
    raise ValueError(f"unknown scenario {name}")
