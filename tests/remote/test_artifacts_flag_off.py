from __future__ import annotations

import pytest

from tests.remote._artifacts import (
    ARTIFACT_API_PATHS,
    ARTIFACT_APPROVAL_PREFIX,
    ARTIFACT_APPROVAL_PROBE,
    ARTIFACT_MENU_PROBE,
    ARTIFACT_PLUGIN,
    ARTIFACT_TOOL_PREFIXES,
    artifact_plugins,
    put_tool_approvals,
    tool_approvals,
)
from tests.remote._client import brief, error_code
from tests.remote._mcp import open_session

pytestmark = pytest.mark.remote

REFUSED_APPROVAL_STATUSES = (400, 422)


@pytest.fixture(scope="module", autouse=True)
def artifacts_flag_is_off(artifacts_on):
    if artifacts_on:
        pytest.skip("artifacts feature flag is ON on this instance; test_artifacts_flag_on.py covers it")


def test_mcp_tools_list_hides_artifact_tools(analyst_a):
    names = open_session(analyst_a).tool_names()
    leaked = sorted(n for n in names if n.startswith(ARTIFACT_TOOL_PREFIXES))
    assert not leaked, (
        "C8-002: with artifacts off, tools/list must hide the artifact/design-system tool families "
        f"(like graph/data_apps); {len(leaked)} of {len(names)} advertised, e.g. {leaked[:5]}"
    )


def test_my_stack_has_no_artifact_publisher(analyst_a):
    hits = artifact_plugins(analyst_a, "C8-001")
    assert not hits, f"C8-001: with artifacts off, the {ARTIFACT_PLUGIN} plugin must not be in the stack; {hits}"


@pytest.mark.parametrize("path", ARTIFACT_API_PATHS, ids=ARTIFACT_API_PATHS)
def test_artifact_api_answers_disabled(analyst_a, path):
    response = analyst_a.get(path)
    code = error_code(response)
    assert response.status_code == 404 and code == "artifacts_disabled", (
        "C8-003: with artifacts off, every artifact route must answer 404 artifacts_disabled "
        f"(not 503 storage_unavailable); {brief(response)}"
    )


def test_artifact_watches_page_redirects(analyst_a):
    response = analyst_a.get("/me/artifact-watches")
    assert response.is_redirect, (
        "C8-004: with artifacts off, /me/artifact-watches must redirect like the other /artifacts* pages, "
        f"not render the backend error; {brief(response)}"
    )


def test_chat_menu_hides_artifact_entry(analyst_a):
    response = analyst_a.get("/chat")
    if response.is_redirect:
        pytest.skip(f"chat is not available to the persona; {brief(response)}")
    assert response.status_code == 200, f"C4-005: /chat must render; {brief(response)}"
    probe = analyst_a.get(ARTIFACT_MENU_PROBE)
    assert not probe.is_success, (
        f"C4-005: with artifacts off, the probe behind the composer's Artifact entry must fail; {brief(probe)}"
    )


def test_tool_approvals_offer_no_artifact_tools(analyst_a_session, analyst_agent):
    _, available = tool_approvals(analyst_a_session, analyst_agent.id)
    offered = sorted(k for k in available if k.startswith(ARTIFACT_APPROVAL_PREFIX))
    assert not offered, (
        "C2-F4: with artifacts off, unattended approvals must not offer artifact tools; "
        f"{len(offered)} offered, e.g. {offered[:5]}"
    )


def test_tool_approvals_refuse_artifact_tools(analyst_a_session, analyst_agent):
    approvals, _ = tool_approvals(analyst_a_session, analyst_agent.id)
    response = put_tool_approvals(analyst_a_session, analyst_agent.id, [*approvals, ARTIFACT_APPROVAL_PROBE])
    try:
        assert response.status_code in REFUSED_APPROVAL_STATUSES and error_code(response) == "invalid_grant_key", (
            "C2-F4: with artifacts off, an unattended approval for an artifact tool must be refused, "
            f"or it auto-allows the tool the moment artifacts are enabled; {brief(response)}"
        )
    finally:
        if response.status_code == 200:
            restored = put_tool_approvals(analyst_a_session, analyst_agent.id, approvals)
            assert restored.status_code == 200, f"cleanup: restore the agent's tool approvals; {brief(restored)}"
