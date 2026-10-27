from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows.actions.common import Destination
from src.workflows.actions.errors import ActionBlocked
from src.workflows.engine.executors import StepContext
from src.workflows.validator import ValidationContext, validate_definition


def _side(entry: Mapping[str, Any]) -> tuple[Any, Any]:
    return entry.get("kind"), entry.get("binding") if entry.get("binding") is not None else entry.get("value")


def pair_key(pair: Mapping[str, Any]) -> tuple[Any, Any, Any, Any]:
    raw_source = pair.get("source")
    raw_destination = pair.get("destination")
    source: Mapping[str, Any] = raw_source if isinstance(raw_source, Mapping) else {}
    destination: Mapping[str, Any] = raw_destination if isinstance(raw_destination, Mapping) else {}
    return (*_side(source), *_side(destination))


def acknowledged_keys(acknowledgements: Any) -> set[tuple[Any, Any, Any, Any]]:
    keys: set[tuple[Any, Any, Any, Any]] = set()
    for item in acknowledgements if isinstance(acknowledgements, list) else []:
        if not isinstance(item, Mapping):
            continue
        nested = item.get("pair")
        candidate = nested if isinstance(nested, Mapping) else item
        if "source" in candidate and "destination" in candidate:
            keys.add(pair_key(candidate))
    return keys


def pinned_definition(ctx: StepContext) -> tuple[dict[str, Any], list[Any]]:
    from src.repositories import workflow_activations_repo, workflows_repo

    activation = workflow_activations_repo().get(ctx.activation_id)
    if activation is None:
        raise ActionBlocked("the run's activation no longer exists", code="activation_inactive")
    version = workflows_repo().get_version_by_digest(ctx.artifact_id, activation["definition_digest"])
    if version is None or not isinstance(version.get("definition"), dict):
        raise ActionBlocked("the activated version cannot be read", code="activation_inactive")
    return version["definition"], list(activation.get("acknowledgements") or [])


def enforce(ctx: StepContext, contract: contract_registry.ActionContract, destinations: list[Destination]) -> None:
    if contract.effect != "write" or contract.audience_kind is None:
        return
    definition, acknowledgements = pinned_definition(ctx)
    result = validate_definition(
        definition, ValidationContext(owner_user_id=ctx.owner_user_id, artifact_id=ctx.artifact_id)
    )
    if not result.valid:
        raise ActionBlocked("the activated definition no longer passes validation", code="disclosure_unverifiable")
    targets = {(contract.audience_kind, d.binding if d.binding is not None else d.value) for d in destinations}
    acknowledged = acknowledged_keys(acknowledgements)
    for pair in result.disclosure.get("blocked", []):
        destination = pair.get("destination") or {}
        if _side(destination) in targets:
            raise ActionBlocked(
                "this destination would show data from a source that has no supported disclosure rule",
                code="disclosure_blocked",
            )
    for pair in result.disclosure.get("acknowledgements_required", []):
        destination = pair.get("destination") or {}
        if _side(destination) in targets and pair_key(pair) not in acknowledged:
            raise ActionBlocked(
                "the owner has not acknowledged that this destination may see data from the source it reads",
                code="disclosure_not_acknowledged",
            )
