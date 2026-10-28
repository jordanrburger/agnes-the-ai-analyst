from __future__ import annotations

import ast
from pathlib import Path

from src.workflows import readiness_fix as fixes
from src.workflows.readiness import Check

ROOT = Path(__file__).resolve().parents[1]
EXPLICIT_FIX = {"disclosure_unacknowledged", "mutating_tool_not_granted"}
DYNAMIC_CODE_ARGS = {"code", "result.code", "url_problem[0]"}


def _tree(relative: str) -> ast.Module:
    return ast.parse((ROOT / relative).read_text(encoding="utf-8"))


def _emitted_codes() -> tuple[set[str], set[str]]:
    literal: set[str] = set()
    dynamic: set[str] = set()
    for node in ast.walk(_tree("src/workflows/readiness.py")):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("red", "unknown")
            and node.args
        ):
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                literal.add(first.value)
            else:
                dynamic.add(ast.unparse(first))
    return literal, dynamic


def _rights_codes() -> set[str]:
    codes: set[str] = set()
    for node in ast.walk(_tree("src/workflows/rights.py")):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "RightsResult" and len(node.args) > 1:
            second = node.args[1]
            if isinstance(second, ast.Constant) and isinstance(second.value, str) and second.value != "ok":
                codes.add(second.value)
    return codes


def _public_url_codes() -> set[str]:
    codes: set[str] = set()
    for node in ast.walk(_tree("src/voice/outbound.py")):
        if isinstance(node, ast.FunctionDef) and node.name == "public_url_problem":
            codes |= {
                n.value
                for n in ast.walk(node)
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("phone_public_url")
            }
    return codes


def test_every_failing_readiness_code_has_a_remedy():
    literal, dynamic = _emitted_codes()
    assert dynamic <= DYNAMIC_CODE_ARGS, dynamic - DYNAMIC_CODE_ARGS
    missing = sorted(literal - set(fixes.DEFAULT_REMEDIES) - EXPLICIT_FIX)
    assert not missing, missing
    assert not sorted((_rights_codes() | _public_url_codes()) - set(fixes.DEFAULT_REMEDIES))


def test_a_paused_workflow_is_resumed_by_the_owner_from_its_page():
    fix = fixes.default_fix("workflow_paused", "wf/1")
    assert fix is not None and fix.actor == "owner" and fix.link == "/workflows/wf%2F1"


def test_a_switch_that_is_off_is_an_admin_matter_with_no_link_for_others():
    fix = fixes.default_fix("email_switched_off", "wf-1")
    assert fix is not None and fix.actor == "admin"
    check = Check("email_switched_off", "red", "local", "m", fix=fix)
    admin = check.public(admin=True)
    other = check.public(admin=False)
    assert admin["fix_link"] == "/admin/server-config" and admin["fix_text"] == "Turn on sending email from workflows"
    assert other["fix_link"] is None and other["fix_text"] == "Ask an admin to turn on sending email from workflows"


def test_a_missing_consent_names_the_person_who_must_give_it():
    fix = fixes.default_fix("consent_missing", "wf-1", "Lena Lender")
    assert fix is not None and fix.actor == "person:Lena Lender" and fix.link == "/workflows/wf-1?tab=settings"
    assert "Lena Lender" in fix.text
    assert fixes.default_fix("consent_missing", "wf-1").actor == "owner"
