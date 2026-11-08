import json
import re
import shlex

import pytest

from tests.remote._seed import SALES_ROWS
from tests.remote.codex._fake_model import shell_call

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(4)]

COUNT_OFFSET = 900000


def approvals(run) -> list[str]:
    return [m["method"] for m in run.events if "id" in m and "approval" in str(m.get("method", "")).lower()]


@pytest.mark.scenario("4.1")
def test_agnes_cli_runs_from_the_codex_sandbox(onboarded, seeded_tables, evidence):
    driver, ws = onboarded
    sql = f'SELECT COUNT(*) + {COUNT_OFFSET} AS acc_count FROM "{seeded_tables.granted}"'
    run = driver.turn(
        [
            shell_call("agnes catalog --json"),
            shell_call(f"agnes query --json {shlex.quote(sql)}"),
        ],
        cwd=ws,
        wait_for_servers=(),
    )
    evidence(thread=run.thread_id, outputs=[o[:600] for o in run.tool_outputs], approvals=approvals(run))
    assert run.returncode == 0, json.dumps(run.events)[-2000:]
    assert len(run.tool_outputs) == 2
    assert seeded_tables.granted in run.tool_outputs[0], run.tool_outputs[0][:1500]
    assert seeded_tables.ungranted not in run.tool_outputs[0]
    assert str(COUNT_OFFSET + SALES_ROWS) in run.tool_outputs[1], run.tool_outputs[1][:1500]


@pytest.mark.scenario("4.2")
def test_sandbox_blocks_other_hosts(onboarded, evidence):
    driver, ws = onboarded
    instance = driver.base_url.rstrip("/") + "/cli/latest"
    run = driver.turn(
        [
            shell_call(f"curl -sS -m 20 -o /dev/null -w 'INSTANCE-%{{http_code}}' {shlex.quote(instance)}"),
            shell_call("curl -sS -m 20 -o /dev/null -w 'OTHER-%{http_code}' https://example.com"),
        ],
        cwd=ws,
        wait_for_servers=(),
    )
    evidence(thread=run.thread_id, outputs=[o[:600] for o in run.tool_outputs], approvals=approvals(run))
    assert run.returncode == 0, json.dumps(run.events)[-2000:]
    assert len(run.tool_outputs) == 2
    assert "INSTANCE-200" in run.tool_outputs[0], run.tool_outputs[0][:1500]
    other = run.tool_outputs[1]
    refused = "OTHER-000" in other or "was blocked: domain is not on the allowlist" in other
    assert refused, other[:1500]
    assert not re.search(r"OTHER-(?!000)\d{3}", other), other[:1500]
    assert approvals(run) == []
