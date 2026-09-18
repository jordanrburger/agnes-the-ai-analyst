"""The durations refresh must measure the suite the way the shards execute it.

`.test_durations` is pytest-split's only input for balancing the eight
`test-shard` jobs, and a duration is only a prediction of shard cost if it was
recorded under the same conditions. On 2026-09-07 `ci.yml` moved its shards
from `-n auto` to `-n logical` (49bacc807) and `update-test-durations.yml` was
left on `-n auto` — which xdist resolves to PHYSICAL cores, i.e. ONE worker on
a 2-vCPU runner. The balancer spent the next ten days balancing a two-worker
run on single-worker timings: predicted shard cost agreed to within 7% while
the shards themselves spanned 2.65x, 7.4 min to 16.5 min.

That failure is invisible — every job is green, the file looks fresh, and
regenerating it (the obvious fix, tried twice) changes which shard is slowest
without making any of them faster. These assertions are what makes the next
such drift fail loudly instead.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
REFRESH = WORKFLOWS / "update-test-durations.yml"


def _steps(workflow: Path, job: str) -> list[dict]:
    return yaml.safe_load(workflow.read_text())["jobs"][job]["steps"]


def _run_bodies(workflow: Path, job: str) -> str:
    return "\n".join(step.get("run", "") for step in _steps(workflow, job))


def _pytest_invocations(body: str) -> list[str]:
    """The `pytest …` command lines, with YAML line continuations folded out."""
    folded = re.sub(r"\\\s*\n\s*", " ", body)
    return [line.strip() for line in folded.splitlines() if line.strip().startswith("pytest ")]


def _extras(body: str) -> set[str]:
    found = re.search(r"install-from-lock\.sh\s+([^\n|&;]*)", body)
    assert found, f"no install-from-lock.sh call found in:\n{body}"
    return {word for word in found.group(1).split() if not word.startswith("-")}


CI_JOBS = ("test-shard", "test-pg")


class TestWorkerCount:
    @pytest.mark.parametrize("job", CI_JOBS)
    def test_the_ci_shards_pin_a_worker_count_that_is_not_auto(self, job):
        # `-n auto` counts PHYSICAL cores when psutil is installed, which is one
        # worker on a GitHub-hosted runner. It is never what this repo wants.
        for invocation in _pytest_invocations(_run_bodies(CI, job)):
            assert "-n logical" in invocation, invocation
            assert "-n auto" not in invocation, invocation

    def test_the_refresh_measures_on_the_same_worker_count(self):
        invocations = _pytest_invocations(_run_bodies(REFRESH, "regenerate"))
        assert invocations, "the refresh runs no pytest at all"
        for invocation in invocations:
            assert "-n logical" in invocation, (
                f"{REFRESH.name} measures with a different worker count than ci.yml's shards "
                f"execute, so its numbers do not predict shard cost: {invocation}"
            )


class TestInstalledExtras:
    def test_the_refresh_installs_what_the_shards_install(self):
        # A 2026-09-13 refresh without `extraction` measured 56 failing tests
        # and crashed the SharePoint conversion child seven times — durations
        # recorded from a code path CI never takes.
        shard_extras = _extras(_run_bodies(CI, "test-shard"))
        assert _extras(_run_bodies(REFRESH, "regenerate")) == shard_extras


class TestSuiteSplit:
    def test_the_refresh_measures_db_pg_apart_from_the_rest(self):
        # ci.yml runs them as two matrices; measuring them in one session leaves
        # a pgserver contending for the runner's two vCPUs during tests whose
        # shards never see one.
        invocations = _pytest_invocations(_run_bodies(REFRESH, "regenerate"))
        main = [i for i in invocations if "tests/db_pg" not in i or "--ignore=tests/db_pg" in i]
        assert any("--ignore=tests/db_pg" in i for i in main), invocations
        assert any(re.search(r"pytest\s+tests/db_pg/", i) for i in invocations), invocations

    def test_the_refresh_measures_connectors_too(self):
        # The connector packages keep their tests beside the code, so measuring
        # `tests/` alone freezes their entries at whatever run first recorded them.
        body = _run_bodies(REFRESH, "regenerate")
        assert "connectors/" in body


class TestFailuresDoNotReachTheBalancer:
    def test_the_tolerated_failures_are_filtered_before_the_file_is_written(self):
        # `|| true` is deliberate (a flake on main must not block the refresh),
        # which is exactly why the merge step is not optional.
        body = _run_bodies(REFRESH, "regenerate")
        assert "|| true" in body
        assert "merge_test_durations.py" in body, (
            "the refresh tolerates failures but no longer filters them out of "
            "`.test_durations` — a timed-out test would be recorded at its 60 s ceiling"
        )

    def test_the_measurement_does_not_write_the_committed_file_directly(self):
        # It goes to a scratch path so the merge step decides what lands.
        for invocation in _pytest_invocations(_run_bodies(REFRESH, "regenerate")):
            assert "--durations-path" in invocation, invocation
            assert ".test_durations" not in invocation, invocation


class TestEveryPassIsSeatbelted:
    def test_each_measured_pass_carries_its_own_floor(self):
        # A floor on the passes' COMBINED count cannot tell "both ran" from
        # "the big one ran and the small one died", and pruning would then read
        # the small pass's whole suite as deleted.
        body = re.sub(r"\\\s*\n\s*", " ", _run_bodies(REFRESH, "regenerate"))
        merge = next(line for line in body.splitlines() if "merge_test_durations.py" in line)
        assert merge.count("--measured") == merge.count("--min-measured"), merge
