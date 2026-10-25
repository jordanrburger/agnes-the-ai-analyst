from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.remote._seed import GRANTED_COLLECTION
from tests.remote._ui import (
    ANALYST,
    ANON,
    BLOCKING_IMPACTS,
    KNOWN_AXE,
    PAGES,
    PageAudit,
    UiCredentials,
    UiRunner,
    UiSetupError,
    axe_message,
    create_admin_persona,
    hscroll_message,
    load_axe_source,
    matrix_id,
    page_matrix,
)

pytest.importorskip("playwright.sync_api", reason="the playwright package is not installed; UI suite skipped")

pytestmark = [pytest.mark.remote, pytest.mark.ui]

PAGE_BY_KEY = {key: (path, persona) for key, path, persona in PAGES}
MATRIX = page_matrix()
MATRIX_IDS = [matrix_id(*case) for case in MATRIX]


@pytest.fixture(scope="module")
def ui_runner(remote_config, tmp_path_factory) -> Iterator[UiRunner]:
    try:
        axe_source, axe_unavailable = load_axe_source(tmp_path_factory.mktemp("axe")), None
    except UiSetupError as exc:
        axe_source, axe_unavailable = None, str(exc)
    runner = UiRunner(remote_config, axe_source, axe_unavailable)
    yield runner
    runner.close()


@pytest.fixture(scope="module")
def ui_credentials(personas) -> dict[str, UiCredentials]:
    analyst = personas[ANALYST]
    assert analyst.password, "the seeder must keep the analyst_a password in memory for the UI login"
    return {ANALYST: UiCredentials(email=analyst.email, password=analyst.password)}


@pytest.fixture(scope="module")
def ui_admin_credentials(remote_config, seeder, personas, admin) -> UiCredentials:
    return create_admin_persona(remote_config, seeder, admin)


@pytest.fixture
def audit(request, ui_runner, remote_config, ui_credentials) -> PageAudit:
    browser, width, height, key = request.param
    reason = ui_runner.browser_unavailable(browser)
    if reason:
        pytest.skip(reason)
    path_template, persona = PAGE_BY_KEY[key]
    values: dict[str, str] = {}
    if "{package_slug}" in path_template:
        request.getfixturevalue("seeded_tables")
        values["package_slug"] = f"{remote_config.slug_prefix}{GRANTED_COLLECTION}"
    if "{agent_id}" in path_template:
        values["agent_id"] = request.getfixturevalue("analyst_agent").id
    path = path_template.format(**values)
    state = None
    if persona != ANON:
        creds = ui_credentials.get(persona) or request.getfixturevalue("ui_admin_credentials")
        state = ui_runner.storage_state(browser, persona, creds)
    result = ui_runner.audit(browser, width, height, key, path, state)
    assert result.error is None, f"UI: {key} did not load: {result.error}"
    assert result.status is not None and result.status < 400, f"UI: {key} answered status={result.status}"
    if persona != ANON:
        assert not result.final_path.startswith("/login"), (
            f"UI: {key} as {persona} bounced to {result.final_path}; the session did not hold"
        )
    return result


@pytest.mark.parametrize("audit", MATRIX, ids=MATRIX_IDS, indirect=True)
def test_no_console_errors(audit: PageAudit):
    errors = audit.console_errors + audit.page_errors
    assert not errors, f"UI: {len(errors)} console/page error(s), first: {errors[0]!r}"


@pytest.mark.parametrize("audit", MATRIX, ids=MATRIX_IDS, indirect=True)
def test_no_failed_requests(audit: PageAudit):
    assert not audit.failed_requests, f"UI: {len(audit.failed_requests)} failed request(s): {audit.failed_requests[:5]}"


@pytest.mark.parametrize("audit", MATRIX, ids=MATRIX_IDS, indirect=True)
def test_no_horizontal_scroll(audit: PageAudit, remote_config):
    hscroll = audit.hscroll
    assert hscroll is not None, "UI: horizontal scroll width was not measured"
    assert hscroll <= remote_config.ui_hscroll_tolerance_px, hscroll_message(audit, remote_config.ui_hscroll_offenders)


@pytest.mark.parametrize("audit", MATRIX, ids=MATRIX_IDS, indirect=True)
def test_no_serious_axe_violations(request, audit: PageAudit, ui_runner):
    if audit.axe is None and audit.axe_error is None:
        pytest.skip(f"axe-core unavailable: {ui_runner.axe_unavailable}")
    assert audit.axe_error is None, f"UI: axe-core did not run: {audit.axe_error}"
    key = request.node.callspec.params["audit"][3]
    known = KNOWN_AXE.get(key, {})
    blocking = [v for v in audit.axe or [] if v.get("impact") in BLOCKING_IMPACTS and v.get("id") not in known]
    assert not blocking, axe_message(blocking, audit.unsettled, audit.network_busy)
    notes = [*audit.unsettled, *([audit.network_busy] if audit.network_busy else [])]
    assert not audit.unsettled, f"UI: axe audited a page that did not settle: {', '.join(notes)}"
