"""The merge-queue fail-fast wiring in the CI workflows stays connected.

Each assertion pins one edge of the wiring (a flag, a `needs`, a rollup entry) whose loss
would not turn anything red: the queue would just get slower again, or a new job would stop
gating the required `test` check.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ci() -> dict:
    return _load("ci.yml")


def _triggers(workflow: dict) -> dict:
    return workflow.get(True, workflow.get("on")) or {}


def _run_text(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


@pytest.mark.parametrize("job", ["test-shard", "test-pg"])
def test_pytest_stops_at_the_first_failure_only_in_the_merge_queue(ci: dict, job: str) -> None:
    text = _run_text(ci["jobs"][job])
    assert '"${maxfail[@]}"' in text and "maxfail=(--maxfail=1)" in text
    assert '[ "$EVENT" = merge_group ]' in text, "--maxfail must be scoped to merge_group; PRs keep the full report"
    assert ci["jobs"][job]["steps"][-1]["if"].startswith("(failure() || cancelled())"), "the Eject step must stay last"


@pytest.mark.parametrize("job", ["test-shard", "test-pg"])
def test_shards_do_not_wait_for_the_queue_guards(ci: dict, job: str) -> None:
    """The guards run beside the shards; waiting would add minutes to every passing entry."""
    assert ci["jobs"][job]["needs"] == "decide"


def test_queue_guards_run_beside_the_shards_and_eject_the_run_on_failure(ci: dict) -> None:
    guards = ci["jobs"]["queue-guards"]
    assert guards["needs"] == "decide"
    assert guards["permissions"]["actions"] == "write"
    eject = guards["steps"][-1]
    assert "gh run cancel" in eject["run"]
    assert "failure()" in eject["if"]


def test_queue_guards_run_only_in_the_merge_queue_and_cover_the_cheap_conflict_catchers(ci: dict) -> None:
    guards = ci["jobs"]["queue-guards"]
    assert "merge_group" in guards["if"]
    text = _run_text(guards)
    for needle in (
        "verify_syncmap.py",
        "alembic heads",
        "tests/test_frontend_mirrors.py",
        "tests/test_alembic_revision_ratchet.py",
    ):
        assert needle in text, f"queue-guards no longer runs {needle}"


def test_the_required_test_rollup_depends_on_every_new_job(ci: dict) -> None:
    needs = set(ci["jobs"]["test"]["needs"])
    assert {"queue-guards", "web-static", "web-unit"} <= needs
    assert "web" not in needs and "web" not in ci["jobs"]


def test_web_jobs_are_gated_on_the_web_scope_output(ci: dict) -> None:
    for job in ("web-static", "web-unit"):
        assert ci["jobs"][job]["if"] == "needs.decide.outputs.web == 'true'"
    assert ci["jobs"]["web-unit"]["strategy"]["matrix"]["shard"] == [1, 2, 3]
    assert "--shard=${{ matrix.shard }}/3" in _run_text(ci["jobs"]["web-unit"])


def test_formal_models_does_not_run_in_the_merge_queue() -> None:
    assert "merge_group" not in _triggers(_load("formal-models.yml"))


def test_frontend_gates_are_path_scoped_but_still_listen_for_the_queue() -> None:
    workflow = _load("frontend-gates.yml")
    assert "merge_group" in _triggers(workflow)
    assert workflow["jobs"]["frontend-gates"]["needs"] == "decide"
    assert workflow["jobs"]["frontend-gates"]["if"] == "needs.decide.outputs.run == 'true'"
    script = _run_text(workflow["jobs"]["decide"])
    for path in ("web/", "app/", "static/", "tests/snapshots/openapi", "scripts/list_web_routes", r"frontend-gates\.yml"):
        assert path in script
