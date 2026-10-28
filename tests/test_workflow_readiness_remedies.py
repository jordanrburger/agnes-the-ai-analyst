from __future__ import annotations

import ast
from pathlib import Path

from src.workflows import readiness_fix as fixes
from src.workflows.readiness import Check

ROOT = Path(__file__).resolve().parents[1]
EXPLICIT_FIX = {"disclosure_unacknowledged", "mutating_tool_not_granted", "template_unmapped"}


def _tree(relative: str) -> ast.Module:
    return ast.parse((ROOT / relative).read_text(encoding="utf-8"))


def _literals(node: ast.AST | None, function: ast.AST | None, declared: dict[str, set[str]]) -> set[str] | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        left, right = _literals(node.body, function, declared), _literals(node.orelse, function, declared)
        return None if left is None or right is None else left | right
    text = ast.unparse(node) if node is not None else ""
    if text in declared:
        return declared[text]
    if isinstance(node, ast.Name) and function is not None:
        found: set[str] = set()
        assigned = False
        for item in ast.walk(function):
            if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in item.targets):
                assigned = True
                values = _literals(item.value, function, declared)
                if values is None:
                    return None
                found |= values
        return found if assigned else None
    return None


def emitted_codes(source: str, declared: dict[str, set[str]]) -> list[dict]:
    tree = ast.parse(source)
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    calls = []
    for function in functions or [tree]:
        for node in ast.walk(function):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("red", "unknown")
            ):
                continue
            keyword = next((k.value for k in node.keywords if k.arg == "code"), None)
            first = keyword if keyword is not None else (node.args[0] if node.args else None)
            if first is None:
                continue
            calls.append(
                {
                    "node": node,
                    "expr": ast.unparse(first),
                    "codes": _literals(first, function, declared),
                    "has_fix": any(k.arg == "fix" for k in node.keywords),
                }
            )
    seen: set[int] = set()
    unique = []
    for call in calls:
        if id(call["node"]) not in seen:
            seen.add(id(call["node"]))
            unique.append(call)
    return unique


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


def _declared() -> dict[str, set[str]]:
    return {"result.code": _rights_codes(), "url_problem[0]": _public_url_codes()}


def test_every_failing_readiness_code_has_a_remedy():
    source = (ROOT / "src/workflows/readiness.py").read_text(encoding="utf-8")
    calls = emitted_codes(source, _declared())
    unresolved = sorted({c["expr"] for c in calls if c["codes"] is None})
    assert not unresolved, unresolved
    codes = set().union(*(c["codes"] for c in calls))
    assert not sorted(codes - set(fixes.DEFAULT_REMEDIES) - EXPLICIT_FIX)
    assert not sorted((_rights_codes() | _public_url_codes()) - set(fixes.DEFAULT_REMEDIES))
    without_fix = sorted(c["expr"] for c in calls if c["codes"] & EXPLICIT_FIX and not c["has_fix"])
    assert not without_fix, without_fix


def test_the_guard_catches_a_code_built_in_a_variable():
    source = "def f(run):\n    code = 'new_failure'\n    run.red(code, 'x')\n"
    (call,) = emitted_codes(source, {})
    assert call["codes"] == {"new_failure"}
    assert "new_failure" not in fixes.DEFAULT_REMEDIES
    opaque = "def f(run, thing):\n    run.red(thing.code, 'x')\n"
    assert emitted_codes(opaque, {})[0]["codes"] is None
    keyword = "def f(run):\n    run.red(code='kw_failure', message='x')\n"
    assert emitted_codes(keyword, {})[0]["codes"] == {"kw_failure"}
    needs_fix = "def f(run):\n    run.red('disclosure_unacknowledged', 'x')\n"
    assert not emitted_codes(needs_fix, {})[0]["has_fix"]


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


def test_a_person_who_cannot_open_the_workflow_gets_no_link_they_cannot_use():
    for code in (
        "consent_missing",
        "consent_resources",
        "consent_outputs",
        "agent_loan_missing",
        "sender_consent_missing",
    ):
        fix = fixes.default_fix(code, "wf-1", "Lena Lender")
        assert fix is not None and fix.actor == "owner"
        check = Check(code, "red", "local", "m", fix=fix)
        mine = check.public(owner=True)
        theirs = check.public(owner=False)
        assert mine["fix_link"] == "/workflows/wf-1?tab=settings"
        assert theirs["fix_link"] is None
        assert "Lena Lender has to give consent" in theirs["fix_text"] and "Settings tab" in theirs["fix_text"]


def test_an_unsupported_egress_setting_is_removed_by_the_owner_not_an_admin():
    fix = fixes.default_fix("egress_not_enforced", "wf-1")
    assert fix is not None and fix.actor == "owner" and fix.link == "/workflows/wf-1?designer=1"
    assert "egress_allow" in fix.text
