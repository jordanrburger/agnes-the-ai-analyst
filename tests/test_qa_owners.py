from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
OWNERS = ROOT / ".github" / "qa-owners.yml"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(data: dict) -> dict:
    on = data.get(True, data.get("on"))
    return on if isinstance(on, dict) else {}


def _owners() -> dict[str, dict]:
    return _load(OWNERS)["workflows"]


def _required() -> set[str]:
    loaded = {p.name: _load(p) for p in sorted(WORKFLOWS.glob("*.yml"))}
    file_by_name = {data.get("name", Path(file).stem): file for file, data in loaded.items()}
    required = set()
    for file, data in loaded.items():
        on = _triggers(data)
        if "schedule" in on:
            required.add(file)
        for watched in (on.get("workflow_run") or {}).get("workflows", []):
            if watched in file_by_name:
                required.add(file_by_name[watched])
    return required


def test_every_scheduled_or_watched_workflow_has_an_owner():
    missing = sorted(_required() - set(_owners()))
    assert not missing, (
        f"add {missing} to .github/qa-owners.yml with an owner (GitHub login) and critical: false; "
        "every workflow with an on.schedule trigger, or named by a workflow_run trigger, needs one"
    )


def test_qa_owners_names_only_existing_workflows():
    existing = {p.name for p in WORKFLOWS.glob("*.yml")}
    stale = sorted(set(_owners()) - existing)
    assert not stale, f"remove {stale} from .github/qa-owners.yml: no such file in .github/workflows/"


def test_qa_owners_entries_have_an_owner_and_a_critical_flag():
    bad = sorted(
        file
        for file, entry in _owners().items()
        if not (
            isinstance(entry, dict)
            and set(entry) == {"owner", "critical"}
            and isinstance(entry["owner"], str)
            and entry["owner"].strip()
            and isinstance(entry["critical"], bool)
        )
    )
    assert not bad, f"{bad} must be {{owner: <github login>, critical: true|false}}"
