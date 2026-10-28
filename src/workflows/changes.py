from __future__ import annotations

import copy
from typing import Any

_MISSING = object()


def _names(items: Any) -> list[str]:
    return [name for item in items if isinstance(item, dict) for name in item]


def _project(body: Any) -> Any:
    if not isinstance(body, dict):
        return copy.deepcopy(body)
    out = copy.deepcopy(body)
    if isinstance(body.get("do"), list):
        out["do"] = _names(body["do"])
    if isinstance(body.get("switch"), list):
        cases = []
        for case in body["switch"]:
            if isinstance(case, dict):
                case = dict(copy.deepcopy(case))
                for key in ("do", "default"):
                    if isinstance(case.get(key), list):
                        case[key] = _names(case[key])
            cases.append(case)
        out["switch"] = cases
    if isinstance(body.get("fork"), dict):
        out["fork"] = list(body["fork"])
    for key in ("for", "rework"):
        block = body.get(key)
        if isinstance(block, dict) and isinstance(block.get("do"), list):
            out[key]["do"] = _names(block["do"])
    return out


def _walk_list(items: Any, found: dict[str, Any]) -> None:
    for item in items or []:
        if not isinstance(item, dict):
            continue
        for name, body in item.items():
            _walk_body(name, body, found)


def _walk_body(name: str, body: Any, found: dict[str, Any]) -> None:
    found[name] = _project(body)
    if not isinstance(body, dict):
        return
    _walk_list(body.get("do") if isinstance(body.get("do"), list) else None, found)
    for case in body.get("switch") or []:
        if isinstance(case, dict):
            for key in ("do", "default"):
                if isinstance(case.get(key), list):
                    _walk_list(case[key], found)
    if isinstance(body.get("fork"), dict):
        for branch_name, branch in body["fork"].items():
            _walk_body(branch_name, branch, found)
    for key in ("for", "rework"):
        block = body.get(key)
        if isinstance(block, dict) and isinstance(block.get("do"), list):
            _walk_list(block["do"], found)


def _steps(definition: dict[str, Any] | None) -> dict[str, Any]:
    found: dict[str, Any] = {}
    if definition:
        _walk_list(definition.get("do"), found)
    return found


def step_changes(old_def: dict[str, Any] | None, new_def: dict[str, Any]) -> dict[str, Any]:
    new_steps = _steps(new_def)
    if old_def is None:
        return {"steps": [{"name": n, "change": "added"} for n in new_steps], "other": []}
    old_steps = _steps(old_def)
    steps: list[dict[str, str]] = []
    for name, projected in new_steps.items():
        if name not in old_steps:
            steps.append({"name": name, "change": "added"})
        elif old_steps[name] != projected:
            steps.append({"name": name, "change": "changed"})
    for name in old_steps:
        if name not in new_steps:
            steps.append({"name": name, "change": "removed"})
    other = [
        key
        for key in sorted((set(old_def) | set(new_def)) - {"do"})
        if old_def.get(key, _MISSING) != new_def.get(key, _MISSING)
    ]
    if _names(old_def.get("do") or []) != _names(new_def.get("do") or []):
        other = sorted([*other, "do"])
    return {"steps": steps, "other": other}


def step_bodies(definition: dict[str, Any] | None) -> dict[str, Any]:
    return _steps(definition)


def top_level_names(definition: dict[str, Any] | None) -> list[str]:
    return _names((definition or {}).get("do") or [])
