from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lr = _load("rc_linear_report_under_test", "scripts/rc/linear_report.py")

RUN = lr.Run(
    date="2026-12-01",
    url="https://github.com/o/r/actions/runs/42",
    candidate_tag="v2026.12.1-rc1",
    classes=("regression", "pre_existing", "new_coverage", "upgrade"),
    issue_labels=("QA", "Bug"),
    max_new=2,
    kind="daily",
    repo_url="https://github.com/o/r",
)
KEY = "tests/remote/test_cli.py::test_new"
FP = hashlib.sha256(KEY.encode()).hexdigest()[:12]


def _domain_for(key: str) -> tuple[str, bool]:
    return ("domain:cli", True) if "test_cli" in key else ("domain:shared", False)


def _finding(cls: str = "regression", key: str = KEY, browser: str = "chromium") -> dict:
    return {"class": cls, "key": key, "node_ids": [f"{key}[{browser}]"], "variants": [browser], "message": "boom"}


def _issue(
    identifier: str, *, closed: bool = False, created_at: str = "2026-11-01", comments=(), description: str = ""
) -> object:
    return lr.Issue(
        id=f"id-{identifier}",
        identifier=identifier,
        url=f"https://linear.app/x/issue/{identifier}",
        created_at=created_at,
        closed=closed,
        description=f"rc-fingerprint: {FP}\n{description}",
        comments=tuple(comments),
    )


def test_fingerprint_is_the_short_sha256_of_the_key_only():
    assert lr.fingerprint(KEY) == FP
    assert len(FP) == 12


@pytest.mark.parametrize(
    ("findings", "matches", "expected"),
    [
        ([_finding()], [_issue("TEAG-1")], [("comment", "TEAG-1", None, [])]),
        (
            [_finding()],
            [_issue("TEAG-1", comments=[f"seen\nrc-run: {RUN.url} {FP}"])],
            [("already_reported", "TEAG-1", None, [])],
        ),
        (
            [_finding()],
            [_issue("TEAG-1", closed=True, description=f"rc-run: {RUN.url} {FP}")],
            [("already_reported", "TEAG-1", None, [])],
        ),
        ([_finding()], [_issue("TEAG-1", comments=[f"rc-run: {RUN.url}0 {FP}"])], [("comment", "TEAG-1", None, [])]),
        (
            [_finding()],
            [_issue("TEAG-1", comments=[f"rc-run: {RUN.url} {lr.fingerprint('other')}"])],
            [("comment", "TEAG-1", None, [])],
        ),
        (
            [_finding()],
            [_issue("TEAG-1", closed=True), _issue("TEAG-2", closed=True, created_at="2026-11-20")],
            [("create", None, "TEAG-2", ["QA", "Bug", "domain:cli"])],
        ),
        ([_finding()], [], [("create", None, None, ["QA", "Bug", "domain:cli"])]),
        ([_finding("flaky")], [], [("skipped_class", None, None, [])]),
        ([_finding("known_now_passing")], [], [("skipped_class", None, None, [])]),
        (
            [_finding("pre_existing", browser="firefox"), _finding("regression")],
            [],
            [("create", None, None, ["QA", "Bug", "domain:cli"])],
        ),
        (
            [
                _finding("pre_existing", browser="firefox"),
                _finding("regression"),
                _finding(key="tests/remote/test_cli.py::test_b"),
                _finding(key="tests/remote/test_cli.py::test_c"),
            ],
            [],
            [("create_over_cap", None, None, ["QA", "Bug", "domain:cli"])],
        ),
    ],
    ids=[
        "open-comment",
        "open-already-reported",
        "closed-already-reported",
        "other-run-marker",
        "same-run-other-fingerprint",
        "closed-new-related",
        "new",
        "flaky",
        "known-now-passing",
        "one-key-per-browser-grouped",
        "over-cap-keeps-grouped-details",
    ],
)
def test_plan_decides_per_finding(findings, matches, expected):
    actions = lr.plan(findings, {FP: matches}, RUN, _domain_for)
    got = [
        (
            a.kind,
            a.target.identifier if a.target else None,
            a.related_to.identifier if a.related_to else None,
            a.labels,
        )
        for a in actions
    ]
    assert got == expected
    for action in actions:
        if action.kind in ("create", "comment", "create_over_cap"):
            assert f"rc-run: {RUN.url} {FP}" in action.body.splitlines()
            assert f"Daily regression run {RUN.url}" in action.body
            assert action.body.splitlines().count(f"rc-run: {RUN.url} {FP}") == 1
            for finding in findings:
                assert f"`{finding['node_ids'][0]}`" in action.body
                assert f"- Class: {lr.CLASS_LABEL[finding['class']]}" in action.body
        if action.kind == "create":
            assert f"rc-fingerprint: {FP}" in action.body
            assert action.title == f"Regression: {KEY}"


def test_findings_over_the_cap_become_one_issue_per_domain_and_comments_still_happen():
    keys = [f"tests/remote/test_x.py::test_{n}" for n in range(2)] + ["tests/remote/test_cli.py::test_new"]
    open_key = "tests/remote/test_cli.py::test_open"
    open_fp = lr.fingerprint(open_key)
    findings = [_finding(key=key) for key in keys] + [_finding(key=open_key)]
    actions = lr.plan(findings, {open_fp: [_issue("TEAG-9")]}, RUN, _domain_for)
    assert [a.kind for a in actions] == ["comment", "create_over_cap", "create_over_cap"]
    shared, cli = actions[1], actions[2]
    assert shared.labels == ["QA", "Bug", "domain:shared"]
    assert cli.labels == ["QA", "Bug", "domain:cli"]
    assert shared.title == "2 domain:shared regression findings over the cap on 2026-12-01"
    assert all(f"rc-fingerprint: {lr.fingerprint(key)}" in shared.body for key in keys[:2])
    assert sorted(shared.unmapped) == keys[:2]
    assert cli.keys == [keys[2]]


def test_upgrade_checks_take_the_upgrade_domain_and_tests_keep_theirs():
    domain_for = lr.with_upgrade_domain(_domain_for, "domain:operation")
    assert domain_for("upgrade") == ("domain:operation", True)
    assert domain_for("upgrade:migrations") == ("domain:operation", True)
    assert domain_for("tests/remote/test_cli.py::test_x") == ("domain:cli", True)


def test_linear_urls_lose_their_title_slug_and_unknown_shapes_keep_only_the_identifier():
    assert lr.issue_url("https://linear.app/x/issue/TEAG-7/regression-tests-cli-new-fails", "TEAG-7") == (
        "https://linear.app/x/issue/TEAG-7"
    )
    assert lr.issue_url("https://linear.app/x/team/issue/TEAG-7/title", "TEAG-7") == "TEAG-7"


def test_dry_run_summary_says_would():
    open_issue = _issue("TEAG-7")
    actions = lr.plan(
        [_finding(), _finding(key="tests/remote/test_cli.py::test_other")], {FP: [open_issue]}, RUN, _domain_for
    )
    summary = lr.render_summary(
        actions, lr.Outcome(commented=[a for a in actions if a.kind == "comment"]), RUN, "dry-run"
    )
    assert "- would comment [TEAG-7]" in summary


def test_a_culprit_is_linked_only_when_it_is_a_pull_request_of_the_repository():
    good = {**_finding(), "culprit": {"pr": "7", "url": "https://github.com/o/r/pull/7"}}
    bad = {**_finding(), "culprit": {"pr": "7", "url": "https://evil.example/pull/7"}}
    assert "- Culprit: [#7](https://github.com/o/r/pull/7)" in lr._finding_lines(good, RUN)
    assert not any("Culprit" in line for line in lr._finding_lines(bad, RUN))


def test_a_finding_of_a_closed_issue_names_its_predecessor_as_text():
    closed = _issue("TEAG-3", closed=True)
    actions = lr.plan([_finding()], {FP: [closed]}, RUN, _domain_for)
    assert actions[0].kind == "create"
    assert "Previously reported in [TEAG-3](" in actions[0].body
    assert "{'identifier'" not in actions[0].body


def test_only_an_exact_fingerprint_line_matches_an_issue():
    node = {"id": "i", "identifier": "TEAG-9", "url": "https://linear.app/x/issue/TEAG-9", "comments": {"nodes": []}}
    own = {**node, "description": f"body\nrc-fingerprint: {FP}\n"}
    quoted = {**node, "identifier": "TEAG-10", "description": f"see > rc-fingerprint: {FP} in TEAG-9"}
    indented = {**node, "identifier": "TEAG-11", "description": f"example:\n\n    rc-fingerprint: {FP}\n"}
    assert [issue.identifier for issue in lr.issues_marked_with([own, quoted, indented], FP)] == ["TEAG-9"]
