"""Reading the app list must not call a tool that writes (#2154).

Nothing in the MCP protocol says "this one lists apps", so the lister has to
be guessed. The guess was one substring test — a name carrying both ``data``
and ``app`` — and the first match won. On the connector this feature was built
around, that match is ``create_python_js_data_app_git_credential`` and the real
lister, ``get_data_apps``, is fifteenth. "Read the app list", presented as a
read, therefore PUT a mutating tool into materialize mode and invoked it with
``{}``.

Two halves, tested here together because either alone leaves the hole open:

  * the client ranks candidates and refuses to nominate a write tool at all;
  * the endpoint refuses ``lister: true`` for a tool it can see is not a
    lister, so a hand-rolled request cannot do what the UI no longer does.

The regression this file most wants to prevent is the OBVIOUS fix: gating on
``readOnlyHint``. It is a tri-state, most public servers send nothing, and the
registry stores that as ``mutating: true`` — so "candidates must be declared
read-only" would make the flow impossible on precisely the servers it exists
for. ``test_an_unannotated_server_can_still_list`` pins that.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------
# The client's choice
# --------------------------------------------------------------------------


#: The shape the reporter hit, trimmed to the tools that matter and kept in
#: the alphabetical order the source detail returns them in — which is what
#: made `create_…` win under the old first-match rule.
KEBOOLA_SHAPE = [
    {
        "tool_id": "t1",
        "original_name": "create_python_js_data_app_git_credential",
        "mutating": True,
        "input_schema": {"type": "object", "required": ["configuration_id"]},
    },
    {"tool_id": "t2", "original_name": "deploy_data_app", "mutating": True},
    {"tool_id": "t3", "original_name": "modify_python_js_data_app", "mutating": True},
    {"tool_id": "t4", "original_name": "get_data_apps", "mutating": True},
]


# --------------------------------------------------------------------------
# The endpoint's own refusal
# --------------------------------------------------------------------------
#
# `MaterializeRequest.lister` trusted the caller's designation for ANY tool id.
# The UI no longer nominates a write tool, but "the client stopped sending it"
# is not a guard — the flag makes the run project rows into `data_apps`, so a
# hand-rolled request could still invoke a mutating tool and catalogue whatever
# it wrote. The endpoint applies the same two disqualifiers, and it must refuse
# BEFORE dialling: the damage is the call itself, not the projection.

pytest.importorskip("mcp", reason="mcp SDK not installed")


def _seed_lister_source(tools: list[dict], source_id: str = "src_lister") -> None:
    from src.db import get_system_db
    from src.repositories.mcp_sources import MCPSourceRepository
    from src.repositories.tool_registry import ToolRegistryRepository

    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id=source_id,
        name="lister-probe",
        transport="http",
        url="https://upstream.example.com/mcp",
        auth_method="bearer",
        scope="shared",
    )
    reg = ToolRegistryRepository(conn)
    for t in tools:
        reg.upsert(
            tool_id=t["tool_id"],
            source_id=source_id,
            original_name=t["name"],
            exposed_name=t["name"],
            mode="materialize",
            schedule="daily 03:00",
            input_schema=t.get("input_schema"),
            mutating=t.get("mutating", True),
            enabled=t.get("enabled", True),
        )
    conn.close()


@pytest.fixture
def never_dialled(monkeypatch):
    """Fails the test if the extractor is reached at all."""
    calls = []

    async def _boom(**kwargs):
        calls.append(kwargs)
        return {"tables": [], "errors": []}

    monkeypatch.setattr("connectors.mcp.extractor.extract_source_async", _boom)
    return calls


@pytest.mark.parametrize(
    "tool_id,name,schema",
    [
        ("w1", "create_python_js_data_app_git_credential", {"required": ["configuration_id"]}),
        ("w2", "deploy_data_app", None),
        ("w3", "get_data_app_detail", {"required": ["app_id"]}),
    ],
    ids=["write-verb-and-required-args", "write-verb", "requires-arguments"],
)
def test_lister_is_refused_for_a_tool_that_cannot_be_one(seeded_app, never_dialled, tool_id, name, schema):
    _seed_lister_source([{"tool_id": tool_id, "name": name, "input_schema": schema}])
    r = seeded_app["client"].post(
        "/api/admin/mcp-sources/src_lister/materialize",
        json={"tool_id": tool_id, "lister": True},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["error"] == "not_a_lister_tool"
    assert r.json()["detail"]["hint"].startswith("Choose the tool that lists apps")
    assert never_dialled == [], "the endpoint dialled the upstream before refusing"


def test_lister_is_refused_for_a_disabled_row(seeded_app, never_dialled):
    """The materialize step skips a disabled row, so without this the run answers
    200 "no materialize tools to run" and the panel reports a source with no apps.
    The client stopped offering such a tool; a hand-rolled request must get the
    same answer, and a real reason, before anything is dialled."""
    _seed_lister_source([{"tool_id": "d1", "name": "get_data_apps", "mutating": False, "enabled": False}])
    r = seeded_app["client"].post(
        "/api/admin/mcp-sources/src_lister/materialize",
        json={"tool_id": "d1", "lister": True},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "not_a_lister_tool"
    assert "disabled" in detail["message"]
    # The panel renders only `message`, so the remedy has to be in it.
    assert "switch it on" in detail["message"].lower()
    # The hint fits the reason: this one is fixed by switching the tool on, not by
    # choosing another.
    assert "switch the tool on" in detail["hint"].lower()
    assert never_dialled == [], "the endpoint dialled the upstream before refusing"


def test_a_real_lister_is_allowed_through(seeded_app, never_dialled):
    """The guard must not close the door it exists to keep usable — an
    unannotated `get_data_apps` is the common case, not an edge."""
    _seed_lister_source([{"tool_id": "ok1", "name": "get_data_apps", "mutating": True}])
    r = seeded_app["client"].post(
        "/api/admin/mcp-sources/src_lister/materialize",
        json={"tool_id": "ok1", "lister": True},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 200, r.text
    assert len(never_dialled) == 1, "the run never happened"


def test_the_same_tool_still_materializes_without_the_lister_flag(seeded_app, never_dialled):
    """The refusal is about DESIGNATING a lister, not about running a tool.
    Per-tool "Materialize now" on a write tool is a deliberate admin act and
    is untouched."""
    _seed_lister_source([{"tool_id": "w2", "name": "deploy_data_app"}])
    r = seeded_app["client"].post(
        "/api/admin/mcp-sources/src_lister/materialize",
        json={"tool_id": "w2"},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 200, r.text
    assert len(never_dialled) == 1


# --------------------------------------------------------------------------
# How the choice is offered
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# A disabled row cannot be read through
# --------------------------------------------------------------------------
