from __future__ import annotations
from pathlib import Path

TEMPLATE = Path("app/web/templates/admin_server_config.html").read_text(encoding="utf-8")


def _section() -> str:
    start = TEMPLATE.index('id="group-sources-section"')
    return TEMPLATE[start : TEMPLATE.index("</section>", start)]


def test_panel_has_every_action():
    section = _section()
    for button_id in (
        "gs-okta-save",
        "gs-okta-new-key",
        "gs-okta-copy-request",
        "gs-okta-test",
        "gs-okta-enable",
        "gs-okta-disable",
    ):
        assert f'id="{button_id}"' in section


CONSTANT_ONLY_INTERPOLATIONS = {
    "badge",
    "health",
    "conflicts",
    "leftover",
    "perUser",
    "notEligible",
    "rows",
    "items",
    "listing",
    'g.mirrored ? "badge--success" : "badge--warn"',
    'g.mirrored ? "mirrored" : "skipped"',
}


def _function_body(name: str) -> str:
    start = TEMPLATE.index(f"function {name}(")
    return TEMPLATE[start : TEMPLATE.index("\n  }\n", start)]


def _interpolations(body: str) -> list[str]:
    found = []
    index = 0
    while (start := body.find("${", index)) != -1:
        depth = 1
        position = start + 2
        while depth:
            char = body[position]
            depth += char == "{"
            depth -= char == "}"
            position += 1
        found.append(body[start + 2 : position - 1].strip())
        index = position
    return found


def test_values_from_the_server_are_escaped_before_reaching_innerhtml():
    for name in ("gsOktaRender", "gsOktaRenderTest", "gsOktaRenderConflicts"):
        expressions = _interpolations(_function_body(name))
        assert expressions, name
        for expression in expressions:
            assert expression.startswith("escHtml(") or expression in CONSTANT_ONLY_INTERPOLATIONS, (name, expression)


def test_every_action_checks_the_response_before_parsing_and_reports_failure():
    for name in (
        "gsOktaSave",
        "gsOktaNewKey",
        "gsOktaTest",
        "gsOktaEnable",
        "gsOktaDisable",
        "gsOktaUnlink",
        "gsOktaLoad",
        "gsOktaConflicts",
    ):
        body = _function_body(name)
        assert "gsOktaFailed(" in body, name
        assert ".json()" not in body, name
    helper = _function_body("gsOktaCall")
    assert helper.count("try {") == 2
    assert "network: true" in helper


def test_copy_request_reports_a_failed_clipboard_write():
    body = _function_body("gsOktaCopyRequest")
    assert "catch" in body
    assert "could not be copied" in body


def test_unsupported_backend_state_is_not_shown_as_loading():
    body = _function_body("gsOktaLoad")
    assert 'classList.remove("cfg-loading")' in body.split("Postgres app-state backend")[0]


def test_turn_off_stays_available_while_okta_memberships_remain():
    body = _function_body("gsOktaRender")
    assert 'getElementById("gs-okta-disable").disabled = !(status.enabled || status.okta_memberships > 0)' in body
    assert "memberships from Okta remain; Turn off removes them" in body
    assert "status.not_eligible_users" in body


def test_conflicts_without_a_binding_are_listed_without_unlink():
    body = _function_body("gsOktaRenderConflicts")
    assert "b.external_id" in body
    assert "escHtml(b.last_outcome" in body
    assert "result.body.per_user_problems" in _function_body("gsOktaLoad")
