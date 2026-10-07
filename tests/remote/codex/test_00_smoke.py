import json

import pytest

from tests.remote.codex._fake_model import mcp_call, shell_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(0)]


@pytest.mark.scenario("0.1")
def test_driver_reaches_both_mcp_servers_and_the_cli(onboarded, seeded_tables, evidence):
    driver, ws = onboarded
    run = driver.turn(
        [
            mcp_call("agnes_server", "catalog", {}),
            mcp_call("agnes", "disk_info", {}),
            shell_call("agnes --version"),
        ],
        cwd=ws,
    )
    evidence(thread=run.thread_id, outputs=[o[:300] for o in run.tool_outputs])
    assert run.returncode == 0, json.dumps(run.events)[-2000:]
    assert seeded_tables.granted in run.text
    assert len(run.tool_outputs) == 3
