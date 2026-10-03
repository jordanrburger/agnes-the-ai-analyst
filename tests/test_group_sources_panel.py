from __future__ import annotations

import re
from pathlib import Path

TEMPLATE = Path("app/web/templates/admin_server_config.html").read_text(encoding="utf-8")


def _section() -> str:
    start = TEMPLATE.index('id="group-sources-section"')
    return TEMPLATE[start : TEMPLATE.index("</section>", start)]


def test_panel_has_the_three_fields_and_no_secret_field():
    section = _section()
    for field_id in ("gs-okta-domain", "gs-okta-client-id", "gs-okta-prefix"):
        assert f'id="{field_id}"' in section
    assert 'type="password"' not in section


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


def test_panel_is_reachable_from_the_page_navigation():
    assert re.search(r'id:\s*"group-sources-section",\s*title:\s*"Group sources"', TEMPLATE)


def test_script_calls_the_admin_api_and_nothing_else_for_this_panel():
    assert 'const GS_OKTA_API = "/api/admin/group-sources/okta"' in TEMPLATE
    for path in ('"/config"', '"/key"', '"/test"', '"/enable"', '"/disable"', '"/bindings'):
        assert f"GS_OKTA_API + {path}" in TEMPLATE


def test_conflicts_can_be_unlinked_after_confirmation():
    assert 'id="gs-okta-conflicts"' in _section()
    assert 'GS_OKTA_API + "/bindings/" + encodeURIComponent(userId)' in TEMPLATE
    body = TEMPLATE[TEMPLATE.index("async function gsOktaUnlink") :]
    assert "await confirmModal(" in body[: body.index("\n  }\n")]


def test_disable_asks_for_confirmation():
    body = TEMPLATE[TEMPLATE.index("async function gsOktaDisable") :]
    body = body[: body.index("\n  }\n") + 4]
    assert "await confirmModal(" in body


def test_values_from_the_server_are_escaped_before_reaching_innerhtml():
    start = TEMPLATE.index("function gsOktaRender")
    block = TEMPLATE[start : TEMPLATE.index("async function gsOktaLoad")]
    for line in block.splitlines():
        if "innerHTML" in line and "${" in line:
            assert "escHtml(" in line, line


def test_panel_uses_design_tokens_only():
    section = _section()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", section)
    assert "var(--primary)" not in section
