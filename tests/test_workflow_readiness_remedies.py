from __future__ import annotations

import ast
import re
import shlex
from pathlib import Path

from src.workflows import readiness_fix as fixes
from src.workflows.readiness import Check

ROOT = Path(__file__).resolve().parents[1]
EXPLICIT_FIX = {"disclosure_unacknowledged", "mutating_tool_not_granted", "template_unmapped"}


def _tree(relative: str) -> ast.Module:
    return ast.parse((ROOT / relative).read_text(encoding="utf-8"))


def _plain_assignments(function: ast.AST, name: str) -> list[ast.Assign] | None:
    plain = [n for n in ast.walk(function) if isinstance(n, ast.Assign) and any(_is_name(t, name) for t in n.targets)]
    stores = [
        n for n in ast.walk(function) if isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Store)
    ]
    direct = sum(1 for n in plain for t in n.targets if _is_name(t, name))
    arguments = getattr(function, "args", None)
    if arguments is not None:
        every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
        if any(a is not None and a.arg == name for a in every):
            return None
    if len(stores) != direct or any(isinstance(n, ast.Delete) for n in ast.walk(function)):
        return None
    return plain


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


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
        assigned = _plain_assignments(function, node.id)
        if not assigned:
            return None
        found: set[str] = set()
        for item in assigned:
            values = _literals(item.value, function, declared)
            if values is None:
                return None
            found |= values
        return found
    return None


def _real_fix(node: ast.Call) -> bool:
    return any(
        k.arg == "fix" and not (isinstance(k.value, ast.Constant) and k.value.value is None) for k in node.keywords
    )


def emitted_codes(source: str, declared: dict[str, set[str]]) -> list[dict]:
    tree = ast.parse(source)
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    unique: dict[int, dict] = {}
    for function in functions or [tree]:
        for node in ast.walk(function):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("red", "unknown")
            ):
                continue
            starred = any(k.arg is None for k in node.keywords)
            keyword = next((k.value for k in node.keywords if k.arg == "code"), None)
            first = keyword if keyword is not None else (node.args[0] if node.args else None)
            if first is None and not starred:
                continue
            unique[id(node)] = {
                "node": node,
                "expr": "**kwargs" if first is None else ast.unparse(first),
                "codes": None if starred or first is None else _literals(first, function, declared),
                "has_fix": _real_fix(node),
            }
    return list(unique.values())


def rights_codes_in(source: str) -> tuple[set[str], list[str]]:
    codes: set[str] = set()
    unresolved: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "RightsResult"):
            continue
        keyword = next((k.value for k in node.keywords if k.arg == "code"), None)
        expr = keyword if keyword is not None else (node.args[1] if len(node.args) > 1 else None)
        if expr is None:
            unresolved.append(ast.unparse(node))
        elif isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            if expr.value != "ok":
                codes.add(expr.value)
        else:
            unresolved.append(ast.unparse(expr))
    return codes, unresolved


def _rights_codes() -> set[str]:
    codes, unresolved = rights_codes_in((ROOT / "src/workflows/rights.py").read_text(encoding="utf-8"))
    assert not unresolved, unresolved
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


def test_the_guard_fails_closed_on_every_way_to_hide_a_code():
    annotated = "def f(run):\n    code: str = 'new_failure'\n    run.red(code, 'x')\n"
    assert emitted_codes(annotated, {})[0]["codes"] is None
    augmented = "def f(run):\n    code = 'a'\n    code += 'b'\n    run.red(code, 'x')\n"
    assert emitted_codes(augmented, {})[0]["codes"] is None
    looped = "def f(run, items):\n    for code in items:\n        run.red(code, 'x')\n"
    assert emitted_codes(looped, {})[0]["codes"] is None
    none_fix = "def f(run):\n    run.red('disclosure_unacknowledged', 'x', fix=None)\n"
    assert not emitted_codes(none_fix, {})[0]["has_fix"]
    spread = "def f(run, kwargs):\n    run.red(**kwargs)\n    run.unknown(**kwargs)\n"
    assert [c["codes"] for c in emitted_codes(spread, {})] == [None, None]
    keyword = "def f():\n    return RightsResult(False, code='sneaky', message='x')\n"
    assert rights_codes_in(keyword) == ({"sneaky"}, [])
    computed = "def f(c):\n    return RightsResult(False, code=c, message='x')\n"
    assert rights_codes_in(computed)[1] == ["c"]


def test_a_paused_workflow_is_resumed_by_the_owner_from_its_page():
    fix = fixes.default_fix("workflow_paused", "wf/1")
    assert fix is not None and fix.actor == "owner" and fix.link == "/workflows/wf%2F1"


def test_a_switch_that_is_off_is_an_admin_matter_with_no_link_for_others():
    fix = fixes.default_fix("email_switched_off", "wf-1")
    assert fix is not None and fix.actor == "admin"
    check = Check("email_switched_off", "red", "local", "m", fix=fix)
    admin = check.public(admin=True)
    other = check.public(admin=False)
    assert admin["fix_link"] == "/admin/server-config" and admin["fix_actor"] == "admin"
    assert other["fix_link"] is None and other["fix_actor"] == "admin"
    assert other["fix_text"] != admin["fix_text"]


def _parses_against_the_cli(command: str) -> None:
    import typer.main

    from cli.commands.workflow_authority import consent_app

    words = shlex.split(command)
    assert words[:4] == ["agnes", "workflow", "consent", "grant"]
    grant = typer.main.get_command(consent_app).commands["grant"]
    grant.make_context("grant", words[4:], resilient_parsing=False)


def test_a_person_who_cannot_open_the_workflow_gets_no_link_they_cannot_use():
    for code in ("consent_missing", "consent_resources", "consent_outputs"):
        fix = fixes.default_fix(code, "wf-1", "Lena Lender", ("slack", ("slack.post_message", "slack.x")))
        assert fix is not None and fix.actor == "owner"
        check = Check(code, "red", "local", "m", fix=fix)
        assert check.public(owner=True)["fix_link"] == "/workflows/wf-1?tab=settings"
        theirs = check.public(owner=False)
        assert theirs["fix_link"] is None and "Lena Lender" in theirs["fix_text"]
        commands = re.findall(r"`([^`]+)`", theirs["fix_text"])
        assert len(commands) == 1
        _parses_against_the_cli(commands[0])
        assert "wf-1" in commands[0] and "slack.post_message" in commands[0]


def test_consents_the_generic_command_cannot_grant_carry_no_command():
    for code in ("sender_consent_missing", "agent_loan_missing"):
        fix = fixes.default_fix(code, "wf-1", "Lena Lender", ("agent:chief", ("approve:notify",)))
        assert fix is not None and fix.actor == "owner" and "Lena Lender" in fix.text and "`" not in fix.text
    for connection in ("agnes-mail", "agent:chief"):
        fix = fixes.default_fix("consent_missing", "wf-1", "Lena Lender", (connection, ("email.send",)))
        assert fix is not None and "`" not in fix.text
    assert "`" not in fixes.default_fix("consent_missing", "wf-1", "Lena Lender").text


def test_an_unsupported_egress_setting_is_removed_by_the_owner_not_an_admin():
    fix = fixes.default_fix("egress_not_enforced", "wf-1")
    assert fix is not None and fix.actor == "owner" and fix.link == "/workflows/wf-1?designer=1"
