from __future__ import annotations

import ast
from pathlib import Path

import pytest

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


@pytest.mark.parametrize(
    ("code", "link"),
    [
        ("workflow_paused", "/workflows/wf%2F1"),
        ("egress_not_enforced", "/workflows/wf%2F1?designer=1"),
    ],
)
def test_the_owner_fixes_it_from_the_workflow_or_its_designer(code, link):
    fix = fixes.default_fix(code, "wf/1")
    assert fix is not None and fix.actor == "owner" and fix.link == link


def test_a_switch_that_is_off_is_an_admin_matter_with_no_link_for_others():
    fix = fixes.default_fix("email_switched_off", "wf-1")
    assert fix is not None and fix.actor == "admin"
    check = Check("email_switched_off", "red", "local", "m", fix=fix)
    admin = check.public(admin=True)
    other = check.public(admin=False)
    assert admin["fix_link"] == "/admin/server-config" and admin["fix_actor"] == "admin"
    assert other["fix_link"] is None and other["fix_actor"] == "admin"
    assert other["fix_text"] != admin["fix_text"]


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
        assert check.public(owner=True)["fix_link"] == "/workflows/wf-1?tab=settings"
        theirs = check.public(owner=False)
        assert theirs["fix_link"] is None and "Lena Lender" in theirs["fix_text"]


def test_each_kind_of_consent_names_its_own_action():
    lend = fixes.default_fix("consent_missing", "wf-1", "Lena Lender")
    agent = fixes.default_fix("agent_loan_missing", "wf-1", "Lena Lender")
    sender = fixes.default_fix("sender_consent_missing", "wf-1", "Lena Lender")
    assert lend and agent and sender
    assert "withdrawn" in lend.text and "Settings tab" in lend.text
    assert "agent" in agent.text and "agnes workflow consent grant" in agent.text and "Settings tab" not in agent.text
    assert "agnes-mail" in sender.text and "Settings tab" not in sender.text
    assert "--operation email.send" in sender.text and "--operation run:<step>" in agent.text


def _shown(code, **viewer):
    fix = fixes.default_fix(code, "wf-1")
    assert fix is not None
    return Check(code, "red", "local", "m", fix=fix).public(**viewer)


@pytest.mark.parametrize(
    ("viewer", "link", "asks_owner"),
    [
        ({"owner": True, "manage": True}, "/workflows/wf-1?designer=1", False),
        ({"manage": False}, None, True),
        ({"admin": True, "manage": False, "settings": False}, None, True),
    ],
)
@pytest.mark.parametrize("code", ["budget_cap_missing", "template_unmapped", "agent_other_owner"])
def test_a_designer_fix_has_no_link_for_someone_who_cannot_manage_the_workflow(code, viewer, link, asks_owner):
    fix = fixes.default_fix(code, "wf-1")
    assert fix is not None
    shown = _shown(code, **viewer)
    assert shown["fix_link"] == link
    assert (shown["fix_text"] in (fix.manage_ask_text, fix.admin_manage_ask_text)) is asks_owner


@pytest.mark.parametrize(
    ("viewer", "link", "ask"),
    [
        ({"admin": True, "settings": True}, "/admin/server-config", None),
        ({"admin": True, "settings": False}, None, fixes.ask_super_admin),
        ({"admin": False}, None, fixes.ask_admin),
        ({"admin": False, "settings": False}, None, fixes.ask_super_admin),
    ],
)
def test_an_instance_setting_is_only_offered_to_someone_allowed_to_write_it(viewer, link, ask):
    action = fixes.DEFAULT_REMEDIES["email_switched_off"].text
    shown = _shown("email_switched_off", **viewer)
    assert shown["fix_link"] == link
    assert shown["fix_text"] == (ask(action) if ask else action[:1].upper() + action[1:])


@pytest.mark.parametrize(
    ("code", "named"),
    [
        ("mail_not_configured", "SMTP_HOST"),
        ("mail_insecure", "SMTP_USE_TLS=true"),
        ("network_not_enforced", "chat.docker_egress_mode to none in"),
    ],
)
@pytest.mark.parametrize("viewer", [{"admin": True, "settings": True}, {"admin": True, "settings": False}, {}])
def test_a_setting_only_the_operator_can_change_names_it_and_has_no_link(code, named, viewer):
    shown = _shown(code, **viewer)
    assert shown["fix_actor"] == "operator" and shown["fix_link"] is None
    assert named in shown["fix_text"]


@pytest.mark.parametrize(
    ("source", "destination", "expected"),
    [
        (
            ("agnes_table", "demo_customers"),
            ("linear_issue", "TEAG-889"),
            (
                "Data from the table demo_customers may be shared in the Linear issue TEAG-889. "
                "Anyone who can see that issue could read the shared data."
            ),
        ),
        (
            ("collection", "docs"),
            ("slack_channel", "#alerts"),
            (
                "Data from the collection docs may be shared in the Slack channel #alerts. "
                "Anyone who can read that channel could see the shared data."
            ),
        ),
        (
            ("linear_project", "TEAG"),
            ("jira_project", "OPS"),
            (
                "Data from the Linear project TEAG may be shared in the Jira project OPS. "
                "Anyone who can see that project could read the shared data."
            ),
        ),
        (
            ("web", "https://example.com"),
            ("artifact", "art-1"),
            (
                "Content from the web page https://example.com may be shared in the artifact art-1. "
                "Anyone who can open that artifact could read the shared data."
            ),
        ),
        (
            ("email_reply", "a@example.com"),
            ("email", "b@example.com"),
            (
                "Email replies from a@example.com may be shared by email to b@example.com. "
                "That recipient would receive the shared data."
            ),
        ),
        (
            ("agnes_table", None),
            ("phone", "+420123456789"),
            (
                "Data from the table (unspecified) may be shared by text message to +420123456789. "
                "Whoever uses that phone number would receive the shared data."
            ),
        ),
        (
            ("mystery", "x"),
            ("linear_issue", None),
            "linear_issue (unspecified) may see mystery x",
        ),
        (
            ("agnes_table", "t"),
            ("mystery", "y"),
            "mystery y may see agnes_table t",
        ),
    ],
)
def test_a_disclosure_pair_is_described_in_plain_words_per_kind(source, destination, expected):
    from src.workflows.readiness import _describe_pair, pair_id

    pair = {
        "source": {"kind": source[0], "value": source[1]},
        "destination": {"kind": destination[0], "value": destination[1]},
    }
    assert _describe_pair(pair) == expected
    assert pair_id(pair).startswith("pair_")
