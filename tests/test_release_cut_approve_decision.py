from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release-cut-approve.yml"


def _approve_step() -> dict:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    steps = workflow["jobs"]["approve"]["steps"]
    return next(step for step in steps if step.get("name", "").startswith("Approve the cut"))


def _decision_expression(run: str) -> str:
    match = re.search(r"decision_labels=\$\(jq -r '([^']+)' <<<\"\$pr\"\)", run)
    assert match, "the approve step no longer derives decision_labels with jq"
    return match.group(1)


def test_the_go_label_is_declared_once_in_the_step_env() -> None:
    assert _approve_step()["env"]["RC_DECISION_GO"] == "rc-decision: go"


def test_the_pull_request_query_fetches_labels() -> None:
    assert "labels(first: 50) { nodes { name } }" in _approve_step()["run"]


def test_the_approval_is_reached_only_through_the_decision_check() -> None:
    run = _approve_step()["run"]
    decision = run.index('if [ "$decision_labels" != "$RC_DECISION_GO" ]; then')
    approve = run.index('-f commit_id="$head_sha" -f event=APPROVE')
    parked = run.index("actions/runs?head_sha=$head_sha&event=pull_request")
    assert decision < approve < parked


def test_a_missing_decision_withdraws_a_standing_approval() -> None:
    run = _approve_step()["run"]
    block = run[
        run.index('if [ "$decision_labels" != "$RC_DECISION_GO" ]; then') : run.index('elif [ -n "$ours_id" ]; then')
    ]
    assert 'dismiss "Withdrawn: this cut is approved only while it carries exactly the label' in block
    assert 'ours_id=""' in block


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed")
@pytest.mark.parametrize(
    ("labels", "approves"),
    [
        ([], False),
        (["release-cut"], False),
        (["release-cut", "rc-decision: go"], True),
        (["release-cut", "rc-decision: no-go"], False),
        (["rc-decision: go", "rc-decision: no-go"], False),
        (["rc-decision: GO"], False),
    ],
)
def test_only_exactly_one_go_label_approves(labels: list[str], approves: bool) -> None:
    expression = _decision_expression(_approve_step()["run"])
    payload = json.dumps({"number": 1, "labels": {"nodes": [{"name": name} for name in labels]}})
    result = subprocess.run(["jq", "-r", expression], input=payload, capture_output=True, text=True, check=True)
    assert (result.stdout.strip() == _approve_step()["env"]["RC_DECISION_GO"]) is approves
