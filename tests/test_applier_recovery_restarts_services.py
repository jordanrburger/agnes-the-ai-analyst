"""B3-NEW — _recover_stuck_jobs must restart agnes-app-1 and
agnes-scheduler-1 after marking a stuck job failed, otherwise the
services stay DOWN indefinitely after a SIGKILL/OOM mid-tick."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


def _run_recovery(tmp_path: Path, revert_rc: int) -> list[str]:
    bash = shutil.which("bash")
    if bash is None or shutil.which("python3") is None:
        pytest.skip("bash and python3 are required")
    script = Path("scripts/ops/agnes-state-applier.sh").read_text()
    fn_match = re.search(r"^_recover_stuck_jobs\(\)\s*\{.*?^\}", script, re.MULTILINE | re.DOTALL)
    assert fn_match is not None, "function _recover_stuck_jobs not found"
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    (jobs_dir / "job1.json").write_text(
        json.dumps({"status": "running", "source_backend": "duckdb", "source_url": ""})
    )
    transcript = tmp_path / "transcript"
    harness = f"""
set -e
TRANSCRIPT={transcript}
write_instance_yaml() {{ echo "revert $1" >> "$TRANSCRIPT"; return {revert_rc}; }}
update_job() {{ echo "update_job $2" >> "$TRANSCRIPT"; }}
logger() {{ cat > /dev/null 2>&1 || true; }}
dc() {{ echo "dc $*" >> "$TRANSCRIPT"; }}
{fn_match.group(0)}
_recover_stuck_jobs
"""
    subprocess.run(
        [bash, "-c", harness],
        check=True,
        stdin=subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "JOBS_DIR": str(jobs_dir)},
        timeout=60,
    )
    return transcript.read_text().splitlines()


def test_recover_stuck_jobs_restarts_app_and_scheduler(tmp_path: Path) -> None:
    calls = _run_recovery(tmp_path, revert_rc=0)
    assert "dc up -d --no-deps --force-recreate app scheduler" in calls, calls
    assert "update_job failed" in calls, calls


def test_recovery_restart_is_after_revert(tmp_path: Path) -> None:
    calls = _run_recovery(tmp_path, revert_rc=0)
    restart = calls.index("dc up -d --no-deps --force-recreate app scheduler")
    assert calls.index("revert duckdb") < restart, calls

    refused = tmp_path / "refused"
    refused.mkdir()
    withheld = _run_recovery(refused, revert_rc=1)
    assert "revert duckdb" in withheld, withheld
    assert not any(c.startswith("dc ") for c in withheld), withheld
