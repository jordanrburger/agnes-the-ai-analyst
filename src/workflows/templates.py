from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from src.workflows import contracts as contract_registry
from src.workflows import definition_view as view

TEMPLATE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
REWORK_TITLE = "Rework loops: send back and rewrite"
DEPARTMENTS = (
    "Finance",
    "Sales",
    "Customer support",
    "Customer success",
    "Marketing",
    "Engineering",
    "People",
    "IT",
)


def templates_dir() -> Path:
    from src.marketplace import _BUILTIN_CONTENT_DIR

    return _BUILTIN_CONTENT_DIR / "plugins" / "workflow-designer" / "skills" / "workflow-designer" / "templates"


@dataclass(frozen=True)
class Template:
    id: str
    title: str
    department: str
    summary: str
    definition: dict[str, Any]

    def actions(self) -> list[str]:
        names: list[str] = []
        for _, body in view.iter_steps(self.definition.get("do") or []):
            name = body.get("call") if isinstance(body, dict) else None
            if isinstance(name, str) and name not in names:
                names.append(name)
        return names

    def public(self) -> dict[str, Any]:
        actions = self.actions()
        missing = [_title(name) for name in actions if contract_registry.get_contract(name) is None]
        if not _rework_on(self.definition):
            missing.append(REWORK_TITLE)
        return {
            "id": self.id,
            "title": self.title,
            "department": self.department,
            "summary": self.summary,
            "actions": [_title(name) for name in actions],
            "missing": missing,
            "available": not missing,
        }

    def detail(self) -> dict[str, Any]:
        return self.public() | {
            "definition": self.definition,
            "yaml": yaml.safe_dump(self.definition, sort_keys=False, allow_unicode=True, width=120),
        }


def _title(name: str) -> str:
    contract = contract_registry.REGISTRY.get(name)
    return contract.title if contract is not None else name


def _rework_on(definition: dict[str, Any]) -> bool:
    from src.workflows.rework import rework_enabled

    steps = view.iter_steps(definition.get("do") or [])
    return rework_enabled() or not any(isinstance(body, dict) and "rework" in body for _, body in steps)


def _department_rank(department: str) -> int:
    return DEPARTMENTS.index(department) if department in DEPARTMENTS else len(DEPARTMENTS)


@lru_cache(maxsize=1)
def load_templates() -> tuple[Template, ...]:
    found: list[Template] = []
    for path in sorted(templates_dir().glob("*.yaml")):
        if not TEMPLATE_ID.match(path.stem):
            continue
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        meta = document["template"]
        found.append(
            Template(
                id=path.stem,
                title=str(meta["title"]),
                department=str(meta["department"]),
                summary=str(meta["summary"]),
                definition=dict(document["definition"]),
            )
        )
    return tuple(sorted(found, key=lambda t: (_department_rank(t.department), t.title)))


def list_templates(department: str | None = None) -> list[dict[str, Any]]:
    wanted = (department or "").strip().casefold()
    return [t.public() for t in load_templates() if not wanted or t.department.casefold() == wanted]


def departments_of(rows: list[dict[str, Any]]) -> list[str]:
    return sorted({row["department"] for row in rows}, key=lambda name: (_department_rank(name), name))


def get_template(template_id: str) -> dict[str, Any] | None:
    if not TEMPLATE_ID.match(template_id or ""):
        return None
    for template in load_templates():
        if template.id == template_id:
            return template.detail()
    return None
