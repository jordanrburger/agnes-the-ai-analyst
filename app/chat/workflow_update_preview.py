from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_ENTRIES = 40
SNIPPET_CHARS = 150
MAX_ERRORS = 5
_NO_ACCESS = "you cannot edit this workflow"
_NOT_FOUND = "it names a workflow that does not exist"

_SETTING_LABELS = {
    "workflow": "Name changed",
    "goal": "Goal changed",
    "description": "Description changed",
    "trigger": "Trigger changed",
    "budget": "Budget changed",
    "watch": "Failure limit changed",
    "consents": "Consents changed",
    "tests": "Tests changed",
}
_RUNS_AS_KEYS = ("agent", "profile", "sandbox")
_APPROVAL_NONE = "none"


@dataclass
class UpdatePreview:
    entries: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    omitted: int = 0
    compared: bool = False
    denied: bool = False

    def add(self, label: str, value: str) -> None:
        self.entries.append((label, value))


def _snip(value: Any, limit: int = SNIPPET_CHARS) -> str:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            text = str(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _approval_words(value: Any) -> str:
    if value is None:
        return "not set"
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " and ".join(str(v) for v in value) or _APPROVAL_NONE
    return _snip(value)


def _action_words(name: Any) -> str:
    from src.workflows import contracts

    if not isinstance(name, str) or not name:
        return "an unnamed action"
    contract = contracts.get_contract(name)
    if contract is None:
        return f"{name} (not in the current action list)"
    return f"{contract.title} ({name})"


def _what(body: Any) -> str:
    if not isinstance(body, dict):
        return "a step"
    action = body.get("call") or body.get("action")
    if action:
        from src.workflows import contracts

        contract = contracts.get_contract(str(action))
        effect = "writes" if contract is not None and contract.effect == "write" else "reads"
        text = f"{effect}: {_action_words(action)}"
        if "approval" in body:
            text += f"; approval: {_approval_words(body.get('approval'))}"
        return text
    if "agent" in body:
        return f"an agent step ({_snip(body['agent'], 60)})"
    if "human" in body:
        return "a task for a person"
    if "workflow" in body:
        return f"a nested workflow ({_snip(body['workflow'], 60)})"
    if "by" in body:
        return "a duplicate filter"
    for key, words in (
        ("switch", "a branch on conditions"),
        ("fork", "parallel branches"),
        ("for", "a loop"),
        ("rework", "a rework block"),
        ("do", "a sequence of steps"),
    ):
        if key in body:
            return words
    return "a step"


def _trigger_words(trigger: Any) -> str:
    if trigger in (None, "manual") or trigger == {"manual": True}:
        return "started by hand"
    if isinstance(trigger, dict):
        if "schedule" in trigger:
            return f"on a schedule ({_snip(trigger['schedule'], 60)})"
        if "webhook" in trigger:
            return "by a signed call from another system"
        if "event" in trigger and isinstance(trigger["event"], dict):
            event = trigger["event"]
            return f"when a Jira issue is created in {_snip(event.get('project'), 40)}"
        if "form" in trigger:
            return "when someone submits a form"
    return _snip(trigger)


def _setting_words(key: str, value: Any) -> str:
    if value is None:
        return "not set"
    if key == "trigger":
        return _trigger_words(value)
    return _snip(value)


def _binding_words(entry: Any) -> str:
    if not isinstance(entry, dict):
        return _snip(entry)
    parts = [f"{kind} {_snip(value, 80)}" for kind, value in entry.items() if kind != "owner"]
    text = ", ".join(parts)
    if entry.get("owner"):
        text += f" (runs as {_snip(entry['owner'], 80)})"
    return text or "(empty)"


def _names(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return _snip(value)


def _input_changes(old: Any, new: Any) -> list[str]:
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}
    out: list[str] = []
    for key in sorted(set(old) | set(new)):
        if key not in old:
            out.append(f"input {key} added: {_snip(new[key])}")
        elif key not in new:
            out.append(f"input {key} removed (was {_snip(old[key])})")
        elif old[key] != new[key]:
            out.append(f"input {key}: {_snip(old[key])} -> {_snip(new[key])}")
    return out


def _step_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in sorted(set(old) | set(new)):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        if key == "input":
            out.extend(_input_changes(before, after))
        elif key == "approval":
            out.append(f"approval: {_approval_words(before)} -> {_approval_words(after)}")
        elif key in ("call", "action"):
            out.append(f"action: {_action_words(before)} -> {_action_words(after)}")
        elif key in _RUNS_AS_KEYS:
            out.append(f"{key}: {_snip(before)} -> {_snip(after)}")
        elif key == "do":
            out.append(f"steps inside: {_names(before)} -> {_names(after)}")
        elif key in ("switch", "fork", "for", "rework"):
            out.append(f"{key} (control flow): {_snip(before)} -> {_snip(after)}")
        else:
            out.append(f"{key} changed: {_snip(before)} -> {_snip(after)}")
    return out


def _pair_text(definition: dict[str, Any], pair: dict[str, Any]) -> str:
    from src.workflows import definition_view

    def side(item: dict[str, Any]) -> str:
        value = item.get("value")
        binding = item.get("binding")
        if binding:
            found = definition_view.binding_entry(definition, f"$bindings.{binding}")
            value = found[1] if found else f"${binding}"
        return f"{item.get('kind')} {value if value is not None else '(unspecified)'}"

    return f"{side(pair['destination'])} may see {side(pair['source'])}"


def _pairs(definition: dict[str, Any], disclosure: dict[str, Any] | None) -> list[str]:
    out: list[str] = []
    for pair in (disclosure or {}).get("acknowledgements_required") or []:
        try:
            text = _pair_text(definition, pair)
        except Exception:
            logger.debug("workflow update preview: pair wording failed", exc_info=True)
            continue
        if text not in out:
            out.append(text)
    return out


def _describe_steps_all(preview: UpdatePreview, steps: dict[str, Any]) -> None:
    for name, body in steps.items():
        preview.add("Step", f"{name}: {_what(body)}")


def _describe_settings_all(preview: UpdatePreview, definition: dict[str, Any]) -> None:
    for key, label in _SETTING_LABELS.items():
        if key in ("workflow", "goal", "description", "tests") or key not in definition:
            continue
        preview.add(label.replace(" changed", ""), _setting_words(key, definition[key]))
    for name, entry in (definition.get("bindings") or {}).items():
        preview.add("Binding", f"{name}: {_binding_words(entry)}")


def _describe_compare(
    preview: UpdatePreview,
    old_def: dict[str, Any],
    new_def: dict[str, Any],
    old_disclosure: dict[str, Any] | None,
    new_disclosure: dict[str, Any] | None,
    disclosure_compared: bool,
) -> None:
    from src.workflows import changes

    old_steps, new_steps = changes.step_bodies(old_def), changes.step_bodies(new_def)
    for name, body in new_steps.items():
        if name not in old_steps:
            preview.add("Step added", f"{name}: {_what(body)}")
    for name, body in old_steps.items():
        if name not in new_steps:
            preview.add("Step removed", f"{name} ({_what(body)})")
    for name, body in new_steps.items():
        if name in old_steps and old_steps[name] != body:
            for part in _step_changes(old_steps[name], body):
                preview.add("Step changed", f"{name}: {part}")
    old_top, new_top = changes.top_level_names(old_def), changes.top_level_names(new_def)
    common_old = [n for n in old_top if n in set(new_top)]
    common_new = [n for n in new_top if n in set(old_top)]
    if common_old != common_new:
        preview.add("Step order changed", f"was {_names(old_top)}; now {_names(new_top)}")
    for key, label in _SETTING_LABELS.items():
        if old_def.get(key) != new_def.get(key) and (key in old_def or key in new_def):
            preview.add(
                label,
                f"{_setting_words(key, old_def.get(key))} -> {_setting_words(key, new_def.get(key))}",
            )
    old_bindings, new_bindings = old_def.get("bindings") or {}, new_def.get("bindings") or {}
    for name in sorted(set(old_bindings) | set(new_bindings)):
        if name not in old_bindings:
            preview.add("Binding added", f"{name}: {_binding_words(new_bindings[name])}")
        elif name not in new_bindings:
            preview.add("Binding removed", f"{name} (was {_binding_words(old_bindings[name])})")
        elif old_bindings[name] != new_bindings[name]:
            preview.add(
                "Binding changed",
                f"{name}: {_binding_words(old_bindings[name])} -> {_binding_words(new_bindings[name])}",
            )
    if not disclosure_compared:
        preview.warnings.append(
            "Who could see what was not compared with the earlier version; check the activation dialog before activating."
        )
        return
    before = _pairs(old_def, old_disclosure)
    after = _pairs(new_def, new_disclosure)
    for text in after:
        if text not in before:
            preview.add("Potential audience added", text)
    for text in before:
        if text not in after:
            preview.add("Potential audience removed", text)


def _finish(preview: UpdatePreview) -> UpdatePreview:
    if len(preview.entries) > MAX_ENTRIES:
        preview.omitted = len(preview.entries) - MAX_ENTRIES
        preview.entries = preview.entries[:MAX_ENTRIES]
    return preview


def _validate(raw: Any, owner_user_id: str, artifact_id: str, actor: dict[str, Any]) -> Any:
    from src.workflows import service as workflows

    return workflows.validate(raw, owner_user_id=owner_user_id, artifact_id=artifact_id, actor=actor)


def build(
    *,
    artifact: dict[str, Any] | None,
    level: str | None,
    actor: dict[str, Any],
    base_version: int | None,
    definition: Any,
    yaml_text: Any,
) -> UpdatePreview:
    from app.artifacts.access import at_least

    preview = UpdatePreview()
    if artifact is None:
        preview.denied = True
        return preview
    if not at_least(level, "manage"):
        preview.denied = True
        preview.refusals.append(_NO_ACCESS)
        return preview
    try:
        return _finish(_build(preview, artifact, actor, base_version, definition, yaml_text))
    except Exception:
        logger.debug("workflow update preview failed", exc_info=True)
        preview.entries.clear()
        preview.refusals.append("the proposed definition could not be read")
        return preview


def _build(
    preview: UpdatePreview,
    artifact: dict[str, Any],
    actor: dict[str, Any],
    base_version: int | None,
    definition: Any,
    yaml_text: Any,
) -> UpdatePreview:
    from src.repositories import workflows_repo
    from src.workflows import changes
    from src.workflows import service as workflows

    artifact_id = str(artifact["id"])
    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        preview.denied = True
        preview.refusals.append(_NOT_FOUND)
        return preview
    preview.notes.append("Saves a draft. Does not activate or run it.")
    try:
        raw = workflows.parse_input(
            definition if isinstance(definition, dict) else None,
            yaml_text if isinstance(yaml_text, str) else None,
        )
    except workflows.BadInput as exc:
        preview.refusals.append(str(exc))
        return preview
    result = _validate(raw, str(workflow["owner_user_id"]), artifact_id, actor)
    if not result.valid or result.normalized is None:
        shown = [f"{issue.path}: {issue.message}" for issue in result.errors[:MAX_ERRORS]]
        more = len(result.errors) - MAX_ERRORS
        preview.refusals.append(
            "the definition has problems - " + "; ".join(shown) + (f"; and {more} more" if more > 0 else "")
        )
        return preview
    latest = workflows_repo().latest_version(artifact_id)
    latest_number = int(latest["version_number"]) if latest else None
    if base_version is not None and latest_number is not None and base_version != latest_number:
        preview.refusals.append(
            f"Version {base_version} is no longer the latest (latest is {latest_number}); this save will be refused"
        )
    base_row = None
    if base_version is not None:
        try:
            base_row = workflows_repo().get_version(artifact_id, base_version)
        except Exception:
            logger.debug("workflow update preview: base version read failed", exc_info=True)
    if base_row is None or not isinstance(base_row.get("definition"), dict):
        preview.warnings.append(
            f"Could not compare with version {base_version if base_version is not None else '?'}; "
            "showing the proposed definition."
        )
        _describe_steps_all(preview, changes.step_bodies(result.normalized))
        _describe_settings_all(preview, result.normalized)
        for text in _pairs(result.normalized, result.disclosure):
            preview.add("Potential audience", text)
        return preview
    old_def = base_row["definition"]
    old_disclosure = None
    disclosure_compared = False
    try:
        old_result = _validate(old_def, str(workflow["owner_user_id"]), artifact_id, actor)
        if old_result.valid:
            old_disclosure = old_result.disclosure
            disclosure_compared = True
    except Exception:
        logger.debug("workflow update preview: base disclosure failed", exc_info=True)
    _describe_compare(preview, old_def, result.normalized, old_disclosure, result.disclosure, disclosure_compared)
    preview.compared = True
    if not preview.entries:
        preview.notes.append("The definition is the same as that version.")
    return preview
