from __future__ import annotations

import os
import subprocess
import sys

from tests.remote.conftest import REMOTE_DIR, load_known_issues

REPO_ROOT = REMOTE_DIR.parents[1]
# Parametrized at run time from the instance (its OpenAPI routes); offline they collect as a placeholder only.
LIVE_PARAMETRIZED = {"test_route_sweep.py::test_get_route"}
REMOTE_ENV = ("AGNES_RC_URL", "AGNES_RC_TOKEN")


def _collected_node_ids() -> set[str]:
    env = {k: v for k, v in os.environ.items() if k not in REMOTE_ENV}
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", str(REMOTE_DIR), "--collect-only", "-q", "-m", "remote or not remote"]
        + ["-p", "no:cacheprovider"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=50,
        check=False,
    )
    assert completed.returncode == 0, (
        f"collecting tests/remote failed:\n{completed.stdout[-2000:]}{completed.stderr[-2000:]}"
    )
    prefix = f"{REMOTE_DIR.relative_to(REPO_ROOT).as_posix()}/"
    return {line.removeprefix(prefix) for line in completed.stdout.splitlines() if "::" in line}


def test_every_known_issue_names_a_collected_test() -> None:
    collected = _collected_node_ids()
    functions = {node_id.partition("[")[0] for node_id in collected}
    stale = sorted(
        node_id
        for node_id in load_known_issues()
        if node_id not in collected
        and not (node_id.partition("[")[0] in LIVE_PARAMETRIZED and node_id.partition("[")[0] in functions)
    )
    assert not stale, f"known_issues.yaml entries that match no test in tests/remote (renamed or removed?): {stale}"
