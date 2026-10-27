from __future__ import annotations

import html
import json
import re
from typing import Any

from src.workflows import contracts as contract_registry

REPEATABLE_CONTRACTS = frozenset({"artifact.update"})
NO_ESCALATION_CONTRACTS = frozenset({"email.send"})
BRANCH_MARK = "~"
MAX_REASON_CHARS = 2000
MAX_FEEDBACK_PAYLOAD_CHARS = 8000
CODE_UNAVAILABLE = "approver_unavailable"
CODE_ESCALATED = "escalated"
CODE_NO_PERSON = "escalated_without_person"
NON_REPEATING_CODES = frozenset({CODE_UNAVAILABLE, CODE_NO_PERSON})
PLACEHOLDER = "(see the untrusted feedback block)"

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def rework_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("workflow_rework_loops"))


def is_repeatable(contract_name: str) -> bool:
    contract = contract_registry.get_contract(contract_name)
    return contract is not None and contract.retry == "keyed" and contract_name in REPEATABLE_CONTRACTS


def iteration_branch(branch: str, block: str, iteration: int) -> str:
    return f"{branch}{block}{BRANCH_MARK}{iteration}/"


def in_rework_branch(branch: str | None) -> bool:
    return bool(branch) and BRANCH_MARK in str(branch)


def clean_reason(value: Any) -> str:
    text = _CONTROL.sub("", str(value or "")).strip()
    return text[:MAX_REASON_CHARS]


def escape_markup(text: str) -> str:
    return html.escape(text, quote=False)


def feedback_variable(feedback: dict[str, Any] | None, iteration: int, max_repeats: int) -> dict[str, Any]:
    if not feedback:
        return {"iteration": iteration, "max_repeats": max_repeats, "feedback": None}
    return {
        "iteration": iteration,
        "max_repeats": max_repeats,
        "feedback": {
            "step": feedback.get("step"),
            "reason": escape_markup(clean_reason(feedback.get("reason"))),
            "payload": feedback.get("payload"),
        },
    }


def masked_variable(variable: dict[str, Any]) -> dict[str, Any]:
    if not variable.get("feedback"):
        return variable
    return {**variable, "feedback": {"step": PLACEHOLDER, "reason": PLACEHOLDER, "payload": PLACEHOLDER}}


def feedback_block(variable: dict[str, Any] | None) -> str | None:
    feedback = (variable or {}).get("feedback")
    if not feedback:
        return None
    body = json.dumps(feedback, sort_keys=True, ensure_ascii=True, default=str)
    return body.replace("<", "\\u003c").replace(">", "\\u003e")


def bounded_payload(payload: Any) -> Any:
    from src.repositories.workflow_engine_pg import canonical, digest_of

    try:
        text = canonical(payload)
    except (TypeError, ValueError):
        return {"unavailable": True}
    if len(text) <= MAX_FEEDBACK_PAYLOAD_CHARS:
        return payload
    return {"truncated": True, "digest": digest_of(payload)}


def rework_blocks(definition: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    from src.workflows.validator import iter_steps

    return [(name, body) for name, body in iter_steps(definition.get("do") or []) if "rework" in body]


def steps_in_rework(definition: dict[str, Any]) -> set[str]:
    from src.workflows.validator import iter_steps

    inside: set[str] = set()
    for _name, body in rework_blocks(definition):
        for step, _inner in iter_steps(body["rework"].get("do") or []):
            inside.add(step)
    return inside
