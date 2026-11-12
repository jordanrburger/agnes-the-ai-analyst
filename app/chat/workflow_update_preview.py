from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_ENTRIES = 40
MAX_TOTAL_CHARS = 12000
SNIPPET_CHARS = 150
CONTEXT_CHARS = 30
MAX_ERRORS = 5
MAX_INPUTS_LISTED = 6
REFUSAL_CHARS = 1200
UNREADABLE_SUMMARY = "Could not build a readable summary; check the raw arguments."
_NO_ACCESS = "you cannot edit this workflow"
_NOT_FOUND = "it names a workflow that does not exist"

RANK_AUDIENCE = 0
RANK_BINDING = 1
RANK_TRIGGER = 2
RANK_ADDED = 3
RANK_APPROVAL = 4
RANK_OTHER = 5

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
_ADDED_SETTING_KEYS = (
    "agent",
    "profile",
    "sandbox",
    "tools",
    "task",
    "output_schema",
    "budget",
    "retry",
    "dedupe_by",
    "checks",
    "digest",
    "source",
    "scope",
    "as",
)
_APPROVAL_NONE = "none"


@dataclass
class UpdatePreview:
    entries: list[tuple[int, str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    omitted: int = 0
    omitted_summary: str = ""
    compared: bool = False
    denied: bool = False

    def add(self, label: str, value: str, rank: int = RANK_OTHER) -> None:
        self.entries.append((rank, label, value))

    def listed(self) -> list[tuple[str, str]]:
        return [(label, value) for _rank, label, value in self.entries]


def _visible(text: str) -> str:
    text = text.replace("\\", "\\\\").replace("·", "\\u00b7")
    text = text.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    return re.sub(r"^ +| +$| {2,}", lambda match: "·" * len(match.group()), text)


def _text(value: Any) -> str:
    if isinstance(value, str):
        return _visible(value)
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(value)


def _snip(value: Any, limit: int = SNIPPET_CHARS) -> str:
    text = _text(value)
    if len(text) <= limit:
        return text
    return f"{text[:limit].rstrip()}… ({len(text) - limit} more characters not shown)"


def _diff_pair(old: Any, new: Any, limit: int = SNIPPET_CHARS) -> tuple[str, str]:
    a, b = _text(old), _text(new)
    if len(a) <= limit and len(b) <= limit:
        return a, b
    prefix = 0
    while prefix < min(len(a), len(b)) and a[prefix] == b[prefix]:
        prefix += 1
    suffix = 0
    while suffix < min(len(a), len(b)) - prefix and a[len(a) - 1 - suffix] == b[len(b) - 1 - suffix]:
        suffix += 1
    start = max(0, prefix - CONTEXT_CHARS)

    def view(text: str) -> str:
        end = min(len(text), len(text) - suffix + CONTEXT_CHARS)
        body = text[start:end]
        lead = "…" if start > 0 else ""
        trail = "…" if end < len(text) else ""
        if len(body) > limit:
            trail = f"… ({len(body) - limit} more characters not shown)"
            body = body[:limit].rstrip()
        return f"{lead}{body}{trail}"

    return view(a), view(b)


def _ends(text: str, limit: int = 300) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half].rstrip()}… ({len(text) - 2 * half} characters not shown) …{text[-half:].lstrip()}"


def _change(old: Any, new: Any) -> str:
    left, right = _diff_pair(old, new)
    return f"{left} -> {right}"


def _approval_words(value: Any) -> str:
    if value is None:
        return "not set"
    if isinstance(value, str):
        return _snip(value, 100)
    if isinstance(value, list):
        return _snip(" and ".join(str(v) for v in value) or _APPROVAL_NONE, 100)
    return _snip(value, 100)


def _action_words(name: Any) -> str:
    from src.workflows import contracts

    if not isinstance(name, str) or not name:
        return "an unnamed action"
    contract = contracts.get_contract(name)
    if contract is None:
        return f"{_snip(name, 60)} (not in the current action list)"
    return f"{contract.title} ({name})"


def _what(body: Any, definition: dict[str, Any] | None = None) -> str:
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
        return f"a task for {_bound_value(definition or {}, body['human'])}"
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
            extra = trigger["webhook"]
            suffix = "" if extra is True else f" ({_snip(extra, 80)})"
            return f"by a signed call from another system{suffix}"
        if isinstance(trigger.get("event"), dict):
            event = trigger["event"]
            return (
                f"when a Jira issue is created in project {_snip(event.get('project'), 40)} "
                f"on {_snip(event.get('site'), 80)}"
            )
        if isinstance(trigger.get("form"), dict):
            form = trigger["form"]
            fields = form.get("fields")
            names = ", ".join(sorted(str(k) for k in fields)) if isinstance(fields, dict) else "none"
            by = form.get("by")
            who = ", ".join(str(v) for v in by) if isinstance(by, list) and by else "nobody listed"
            return f"when someone submits a form with fields {_snip(names, 120)}; may submit: {_snip(who, 120)}"
    return _snip(trigger)


def _form_changes(old: Any, new: Any) -> list[tuple[str, str]]:
    if not (isinstance(old, dict) and isinstance(new, dict)):
        return []
    old_form, new_form = old.get("form"), new.get("form")
    if not (isinstance(old_form, dict) and isinstance(new_form, dict)):
        return []
    out: list[tuple[str, str]] = []
    old_fields = old_form.get("fields") if isinstance(old_form.get("fields"), dict) else {}
    new_fields = new_form.get("fields") if isinstance(new_form.get("fields"), dict) else {}
    for name in sorted(set(old_fields) | set(new_fields)):
        shown = _snip(name, 60)
        if name not in old_fields:
            out.append(("Form field added", f"{shown}: {_snip(new_fields[name])}"))
        elif name not in new_fields:
            out.append(("Form field removed", f"{shown} (was {_snip(old_fields[name])})"))
        elif old_fields[name] != new_fields[name]:
            out.append(("Form field changed", f"{shown}: {_change(old_fields[name], new_fields[name])}"))
    old_by = [str(v) for v in old_form.get("by") or []] if isinstance(old_form.get("by"), list) else []
    new_by = [str(v) for v in new_form.get("by") or []] if isinstance(new_form.get("by"), list) else []
    if old_by != new_by:
        out.append(
            (
                "Form submitters changed",
                _change(", ".join(old_by) or "nobody listed", ", ".join(new_by) or "nobody listed"),
            )
        )
    return out


def _setting_words(key: str, value: Any) -> str:
    if value is None:
        return "not set"
    if key == "trigger":
        return _trigger_words(value)
    return _text(value)


def _setting_change(key: str, old: Any, new: Any) -> str:
    left, right = _setting_words(key, old), _setting_words(key, new)
    if left == right:
        return _change(old, new)
    return _change(left, right)


def _binding_words(entry: Any) -> str:
    if not isinstance(entry, dict):
        return _text(entry)
    parts = [f"{kind} {_text(value)}" for kind, value in entry.items() if kind != "owner"]
    text = ", ".join(parts)
    if entry.get("owner"):
        text += f" (runs as {_text(entry['owner'])})"
    return text or "(empty)"


def _names(value: Any) -> str:
    if isinstance(value, list):
        return _snip(", ".join(str(v) for v in value), 300)
    return _snip(value, 300)


def _bound_value(definition: dict[str, Any], value: Any) -> str:
    from src.workflows import definition_view

    text = _snip(value)
    if isinstance(value, str) and value.startswith("$bindings."):
        found = definition_view.binding_entry(definition, value)
        if found:
            return f"{text} ({found[0]} {_ends(_text(found[1]), 120)})"
    return text


def _input_changes(old: Any, new: Any) -> list[str]:
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}
    out: list[str] = []
    for key in sorted(set(old) | set(new)):
        if key not in old:
            out.append(f"input {_snip(key, 60)} added: {_snip(new[key])}")
        elif key not in new:
            out.append(f"input {_snip(key, 60)} removed (was {_snip(old[key])})")
        elif old[key] != new[key]:
            out.append(f"input {_snip(key, 60)}: {_change(old[key], new[key])}")
    return out


def _step_changes(
    old: dict[str, Any],
    new: dict[str, Any],
    old_def: dict[str, Any] | None = None,
    new_def: dict[str, Any] | None = None,
) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for key in sorted(set(old) | set(new)):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        if key == "input":
            out.extend((RANK_OTHER, part) for part in _input_changes(before, after))
        elif key == "approval":
            out.append((RANK_APPROVAL, f"approval: {_approval_words(before)} -> {_approval_words(after)}"))
        elif key in ("call", "action"):
            out.append((RANK_APPROVAL, f"action: {_action_words(before)} -> {_action_words(after)}"))
        elif key == "human":
            moved = _change(_bound_value(old_def or {}, before), _bound_value(new_def or {}, after))
            out.append((RANK_APPROVAL, f"task goes to: {moved}"))
        elif key in _RUNS_AS_KEYS:
            out.append((RANK_APPROVAL, f"{key}: {_change(before, after)}"))
        elif key == "do":
            out.append((RANK_OTHER, f"steps inside: {_names(before)} -> {_names(after)}"))
        elif key in ("switch", "fork", "for", "rework"):
            out.append((RANK_OTHER, f"{key} (control flow): {_change(before, after)}"))
        else:
            out.append((RANK_OTHER, f"{key} changed: {_change(before, after)}"))
    return out


def _positions(definition: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}

    def walk(items: Any, container: str) -> None:
        previous: str | None = None
        for item in items or []:
            if not isinstance(item, dict):
                continue
            for name, body in item.items():
                out[name] = f"after step {previous}" if previous else f"first step{container}"
                previous = name
                if isinstance(body, dict):
                    descend(body, name)

    def descend(body: dict[str, Any], name: str) -> None:
        if isinstance(body.get("do"), list):
            walk(body["do"], f" inside {name}")
        for case in body.get("switch") or []:
            if isinstance(case, dict):
                for key in ("do", "default"):
                    if isinstance(case.get(key), list):
                        walk(case[key], f" in a branch of {name}")
        if isinstance(body.get("fork"), dict):
            for branch, inner in body["fork"].items():
                out[branch] = f"parallel branch of {name}"
                if isinstance(inner, dict):
                    descend(inner, branch)
        for key in ("for", "rework"):
            block = body.get(key)
            if isinstance(block, dict) and isinstance(block.get("do"), list):
                walk(block["do"], f" inside {name}")

    walk(definition.get("do"), "")
    return out


def _control_flow_lines(name: str, body: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for index, case in enumerate(body.get("switch") or [], start=1):
        if not isinstance(case, dict):
            continue
        if "when" in case:
            lines.append(f"{name} case {index}: when {_snip(case['when'])} runs {_names(case.get('do') or [])}")
        if "default" in case:
            default = case["default"]
            lines.append(f"{name} default: {'ends the run' if default == 'end' else _names(default)}")
    fork = body.get("fork")
    if isinstance(fork, (dict, list)):
        lines.append(f"{name} branches: {_names(list(fork))}")
    for key in ("for", "rework"):
        block = body.get(key)
        if isinstance(block, dict):
            limits = {k: v for k, v in block.items() if k != "do"}
            lines.append(f"{name} {key}: {_snip(limits)} runs {_names(block.get('do') or [])}")
    return lines


def _describe_added(
    preview: UpdatePreview, definition: dict[str, Any], name: str, body: Any, positions: dict[str, str], label: str
) -> None:
    where = positions.get(name)
    suffix = f" ({where})" if where else ""
    preview.add(label, f"{name}: {_what(body, definition)}{suffix}", RANK_ADDED)
    if not isinstance(body, dict):
        return
    inputs = body.get("input")
    if isinstance(inputs, dict):
        keys = sorted(inputs)
        for key in keys[:MAX_INPUTS_LISTED]:
            preview.add(
                f"{label} input", f"{name} {_snip(key, 60)}: {_bound_value(definition, inputs[key])}", RANK_ADDED
            )
        if len(keys) > MAX_INPUTS_LISTED:
            preview.add(f"{label} input", f"{name}: and {len(keys) - MAX_INPUTS_LISTED} more inputs", RANK_ADDED)
    for line in _control_flow_lines(name, body):
        preview.add(f"{label} setting", line, RANK_APPROVAL)
    keys = list(_ADDED_SETTING_KEYS)
    if not (body.get("call") or body.get("action")) and "approval" in body:
        keys.append("approval")
    for key in keys:
        if key in body:
            preview.add(f"{label} setting", f"{name} {key}: {_snip(body[key])}", RANK_APPROVAL)


def _pair_text(definition: dict[str, Any], pair: dict[str, Any]) -> str:
    from src.workflows import definition_view

    def side(item: dict[str, Any]) -> str:
        value = item.get("value")
        binding = item.get("binding")
        if binding:
            found = definition_view.binding_entry(definition, f"$bindings.{binding}")
            value = found[1] if found else f"${binding}"
        return f"{item.get('kind')} {_text(value) if value is not None else '(unspecified)'}"

    return f"{side(pair['destination'])} may see {side(pair['source'])}"


def _pairs(definition: dict[str, Any], disclosure: dict[str, Any] | None, key: str) -> list[str]:
    out: list[str] = []
    for pair in (disclosure or {}).get(key) or []:
        try:
            text = _pair_text(definition, pair)
        except Exception:
            logger.debug("workflow update preview: pair wording failed", exc_info=True)
            continue
        if text not in out:
            out.append(text)
    return out


def _describe_steps_all(preview: UpdatePreview, definition: dict[str, Any]) -> None:
    from src.workflows import changes

    positions = _positions(definition)
    for name, body in changes.step_bodies(definition).items():
        _describe_added(preview, definition, name, body, positions, "Step")


def _describe_settings_all(preview: UpdatePreview, definition: dict[str, Any]) -> None:
    for key, label in _SETTING_LABELS.items():
        if key == "workflow" or key not in definition:
            continue
        rank = RANK_TRIGGER if key == "trigger" else RANK_OTHER
        value = definition[key]
        if key == "tests" and isinstance(value, list):
            names = [str(t.get("name")) for t in value if isinstance(t, dict)]
            words = f"{len(value)} tests: {_names(names)}"
        else:
            words = _setting_words(key, value)
        preview.add(label.replace(" changed", ""), words, rank)
    for name, entry in (definition.get("bindings") or {}).items():
        preview.add("Binding", f"{_snip(name, 60)}: {_ends(_binding_words(entry))}", RANK_BINDING)


def _describe_audience(
    preview: UpdatePreview,
    old_def: dict[str, Any] | None,
    new_def: dict[str, Any],
    old_disclosure: dict[str, Any] | None,
    new_disclosure: dict[str, Any] | None,
) -> None:
    for key, added, removed, suffix in (
        ("acknowledgements_required", "Potential audience added", "Potential audience removed", ""),
        (
            "blocked",
            "Blocking audience added",
            "Blocking audience removed",
            "; this blocks activation",
        ),
    ):
        after = _pairs(new_def, new_disclosure, key)
        if old_def is None:
            label = "Potential audience" if not suffix else "Blocking audience"
            for text in after:
                preview.add(label, _ends(text) + suffix, RANK_AUDIENCE)
            continue
        before = _pairs(old_def, old_disclosure, key)
        for text in after:
            if text not in before:
                preview.add(added, _ends(text) + suffix, RANK_AUDIENCE)
        for text in before:
            if text not in after:
                preview.add(removed, _ends(text), RANK_AUDIENCE)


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
    positions = _positions(new_def)
    for name, body in new_steps.items():
        if name not in old_steps:
            _describe_added(preview, new_def, name, body, positions, "Step added")
    for name, body in old_steps.items():
        if name not in new_steps:
            preview.add("Step removed", f"{name} ({_what(body, old_def)})")
    for name, body in new_steps.items():
        if name in old_steps and old_steps[name] != body:
            for rank, part in _step_changes(old_steps[name], body, old_def, new_def):
                preview.add("Step changed", f"{name}: {part}", rank)
    old_top, new_top = changes.top_level_names(old_def), changes.top_level_names(new_def)
    common_old = [n for n in old_top if n in set(new_top)]
    common_new = [n for n in new_top if n in set(old_top)]
    if common_old != common_new:
        preview.add("Step order changed", f"was {_names(old_top)}; now {_names(new_top)}", RANK_APPROVAL)
    for key, label in _SETTING_LABELS.items():
        if old_def.get(key) != new_def.get(key):
            rank = RANK_TRIGGER if key == "trigger" else RANK_OTHER
            if key == "trigger":
                form = _form_changes(old_def.get(key), new_def.get(key))
                if form:
                    for form_label, form_value in form:
                        preview.add(form_label, form_value, rank)
                    continue
            preview.add(label, _setting_change(key, old_def.get(key), new_def.get(key)), rank)
    old_bindings, new_bindings = old_def.get("bindings") or {}, new_def.get("bindings") or {}
    for name in sorted(set(old_bindings) | set(new_bindings)):
        shown = _snip(name, 60)
        if name not in old_bindings:
            preview.add("Binding added", f"{shown}: {_ends(_binding_words(new_bindings[name]))}", RANK_BINDING)
        elif name not in new_bindings:
            preview.add("Binding removed", f"{shown} (was {_ends(_binding_words(old_bindings[name]))})", RANK_BINDING)
        elif old_bindings[name] != new_bindings[name]:
            preview.add(
                "Binding changed",
                f"{shown}: {_change(_binding_words(old_bindings[name]), _binding_words(new_bindings[name]))}",
                RANK_BINDING,
            )
    if not disclosure_compared:
        preview.warnings.append(
            "Who could see what was not compared with the earlier version; check the activation dialog before activating."
        )
        return
    _describe_audience(preview, old_def, new_def, old_disclosure, new_disclosure)


def _finish(preview: UpdatePreview) -> UpdatePreview:
    ordered = sorted(preview.entries, key=lambda entry: entry[0])
    kept: list[tuple[int, str, str]] = []
    total = 0
    dropped: list[str] = []
    for entry in ordered:
        size = len(entry[1]) + len(entry[2])
        if len(kept) >= MAX_ENTRIES or total + size > MAX_TOTAL_CHARS:
            dropped.append(entry[1])
            continue
        kept.append(entry)
        total += size
    preview.entries = kept
    preview.omitted = len(dropped)
    if dropped:
        preview.omitted_summary = ", ".join(f"{count} x {label}" for label, count in Counter(dropped).most_common())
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
        preview.refusals.clear()
        preview.warnings.append(UNREADABLE_SUMMARY)
        return preview


def _error_text(issue: Any) -> str:
    return f"{_snip(issue.path, 80)}: {_snip(issue.message, 160)}"


def _build(
    preview: UpdatePreview,
    artifact: dict[str, Any],
    actor: dict[str, Any],
    base_version: int | None,
    definition: Any,
    yaml_text: Any,
) -> UpdatePreview:
    from src.repositories import workflows_repo
    from src.workflows import service as workflows

    artifact_id = str(artifact["id"])
    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        preview.denied = True
        preview.refusals.append(_NOT_FOUND)
        return preview
    preview.notes.append("Saves a new version. Does not activate or run it.")
    try:
        raw = workflows.parse_input(
            definition if isinstance(definition, dict) else None,
            yaml_text if isinstance(yaml_text, str) else None,
        )
    except workflows.BadInput as exc:
        preview.refusals.append(_snip(str(exc), 300))
        return preview
    result = _validate(raw, str(workflow["owner_user_id"]), artifact_id, actor)
    if not result.valid or result.normalized is None:
        shown = [_error_text(issue) for issue in result.errors[:MAX_ERRORS]]
        more = len(result.errors) - MAX_ERRORS
        text = "the definition has problems - " + "; ".join(shown) + (f"; and {more} more" if more > 0 else "")
        preview.refusals.append(_snip(text, REFUSAL_CHARS))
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
        _describe_steps_all(preview, result.normalized)
        _describe_settings_all(preview, result.normalized)
        _describe_audience(preview, None, result.normalized, None, result.disclosure)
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
