from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.backlog import sync_labels
from scripts.backlog.sync_labels import main

FIXTURE_LABELS = Path(__file__).parent / "backlog" / "fixtures" / "labels.yml"
REPO = "acme/widgets"

LABELS_YML = {
    "version": 1,
    "closed_families": [{"family": "area:", "description": "Fixed set"}],
    "prefixes": [{"prefix": "feature:", "description": "One label per feature"}],
    "labels": [
        {"name": "area:data", "color": "C5DEF5", "description": "Area: data", "origin": "new", "paths": ["src/**"]},
        {"name": "ready:r0", "color": "ededed", "description": "Readiness r0", "origin": "new"},
        {"name": "bug", "color": "d73a4a", "description": "Something isn't working", "origin": "existing"},
        {"name": "Pinned", "color": "0e8a16", "description": "Kept open on purpose", "origin": "new"},
    ],
}

AREA_DATA = {"name": "area:data", "color": "c5def5", "description": "Area: data"}
READY_R0 = {"name": "ready:r0", "color": "ededed", "description": "Readiness r0"}
BUG = {"name": "bug", "color": "d73a4a", "description": "Something isn't working"}
PINNED = {"name": "Pinned", "color": "0e8a16", "description": "Kept open on purpose"}
STALE_BUG = {**BUG, "description": "Old"}


class FakeGh:
    def __init__(self, pages: list[list[dict[str, str]]], fail_on: str | None = None) -> None:
        self.pages = pages
        self.fail_on = fail_on
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "gh"
        assert "shell" not in kwargs
        self.calls.append(cmd)
        verb = cmd[1] if cmd[1] == "api" else cmd[2]
        if verb == self.fail_on:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 403: Resource not accessible")
        if verb == "api":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(self.pages), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def writes(self) -> list[list[str]]:
        return [call for call in self.calls if call[1] == "label"]


def _write(verb: str, name: str, color: str, description: str) -> list[str]:
    return ["gh", "label", verb, f"--repo={REPO}", f"--color={color}", f"--description={description}", "--", name]


def _no_gh(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    raise FileNotFoundError("gh")


def _garbage(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(cmd, 0, stdout="not json", stderr="")


@pytest.fixture
def labels_file(tmp_path: Path) -> Path:
    path = tmp_path / "labels.yml"
    path.write_text(yaml.safe_dump(LABELS_YML, sort_keys=False), encoding="utf-8")
    return path


def _run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fake: Any, labels: Path, *extra: str
) -> tuple[int, Any, str]:
    monkeypatch.setattr(sync_labels.subprocess, "run", fake)
    code = main(["--labels", str(labels), "--repo", REPO, *extra])
    captured = capsys.readouterr()
    return code, json.loads(captured.out) if captured.out else None, captured.err


@pytest.mark.parametrize(
    ("existing", "created", "updated", "unchanged", "writes"),
    [
        pytest.param(
            [BUG, {**READY_R0, "description": "Old text"}],
            ["area:data", "Pinned"],
            ["ready:r0"],
            1,
            [
                _write("create", "area:data", "c5def5", "Area: data"),
                _write("create", "Pinned", "0e8a16", "Kept open on purpose"),
                _write("edit", "ready:r0", "ededed", "Readiness r0"),
            ],
            id="create-update-unchanged",
        ),
        pytest.param(
            [{**AREA_DATA, "color": "ffffff"}, READY_R0, BUG, PINNED],
            [],
            ["area:data"],
            3,
            [_write("edit", "area:data", "c5def5", "Area: data")],
            id="color-only-update",
        ),
        pytest.param(
            [{**AREA_DATA, "color": "C5DEF5"}, READY_R0, BUG, PINNED],
            [],
            [],
            4,
            [],
            id="all-equal",
        ),
        pytest.param(
            [{**AREA_DATA, "name": "AREA:Data"}, {"name": "pinned", "color": "000000", "description": ""}],
            ["ready:r0", "bug"],
            ["pinned"],
            1,
            [
                _write("create", "ready:r0", "ededed", "Readiness r0"),
                _write("create", "bug", "d73a4a", "Something isn't working"),
                _write("edit", "pinned", "0e8a16", "Kept open on purpose"),
            ],
            id="case-insensitive-keeps-github-casing",
        ),
        pytest.param(
            [
                AREA_DATA,
                READY_R0,
                BUG,
                PINNED,
                {"name": "wontfix", "color": "ffffff", "description": "Will not be worked on"},
                {"name": "feature:old", "color": "aaaaaa", "description": ""},
            ],
            [],
            [],
            4,
            [],
            id="labels-outside-the-file-never-touched",
        ),
    ],
)
def test_sync_writes_exactly_the_planned_changes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    labels_file: Path,
    existing: list[dict[str, str]],
    created: list[str],
    updated: list[str],
    unchanged: int,
    writes: list[list[str]],
) -> None:
    fake = FakeGh([existing])

    code, report, _ = _run(monkeypatch, capsys, fake, labels_file)

    assert code == 0
    assert report == {"created": created, "updated": updated, "unchanged": unchanged, "dry_run": False}
    assert fake.writes() == writes


def test_dry_run_makes_no_write_calls(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    fake = FakeGh([[STALE_BUG]])

    code, report, _ = _run(monkeypatch, capsys, fake, labels_file, "--dry-run")

    assert code == 0
    assert report == {
        "created": ["area:data", "ready:r0", "Pinned"],
        "updated": ["bug"],
        "unchanged": 0,
        "dry_run": True,
    }
    assert len(fake.calls) == 1
    assert fake.writes() == []


def test_every_label_page_is_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    filler = [{"name": f"other-{index}", "color": "ffffff", "description": ""} for index in range(200)]
    fake = FakeGh([filler[:100], filler[100:], [AREA_DATA, READY_R0, BUG, PINNED]])

    code, report, _ = _run(monkeypatch, capsys, fake, labels_file, "--dry-run")

    assert code == 0
    assert report == {"created": [], "updated": [], "unchanged": 4, "dry_run": True}
    assert fake.calls == [["gh", "api", f"repos/{REPO}/labels?per_page=100", "--method=GET", "--paginate", "--slurp"]]


def test_prefixes_and_closed_families_are_not_labels(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    listed = yaml.safe_load(FIXTURE_LABELS.read_text(encoding="utf-8"))["labels"]

    code, report, _ = _run(monkeypatch, capsys, FakeGh([[]]), FIXTURE_LABELS, "--dry-run")

    assert code == 0
    assert report["created"] == [entry["name"] for entry in listed]


LONG_NAME = "x" * 51
LONG_DESCRIPTION = "d" * 101


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, "labels file not found"),
        (b"labels: [\n", "not valid YAML"),
        (b"\xff\xfe labels: []\n", "cannot be read"),
        (b"- name: bug\n", "mapping with a 'labels' list"),
        (b"labels:\n  - color: d73a4a\n    description: x\n", "labels[0] needs a non-empty name"),
        (b"labels:\n  - {name: bug, color: '#d73a4a', description: x}\n", "(bug) needs a color of six hex digits"),
        (b"labels:\n  - {name: bug, color: d73a4a}\n", "(bug) needs a description string"),
        (
            f"labels:\n  - {{name: {LONG_NAME}, color: d73a4a, description: x}}\n".encode(),
            f"({LONG_NAME}) has a name longer than 50 characters",
        ),
        (
            f"labels:\n  - {{name: bug, color: d73a4a, description: {LONG_DESCRIPTION}}}\n".encode(),
            "(bug) has a description longer than 100 characters",
        ),
        (
            b"labels:\n  - {name: bug, color: d73a4a, description: x}\n  - {name: BUG, color: d73a4a, description: x}\n",
            "label 'BUG' is listed more than once",
        ),
        (
            (
                b"prefixes:\n  - prefix: feedback-\n    label_description_pattern: '^Client feedback round-up, [A-Z][a-z]+ 20[0-9]{2}$'\n"
                b"    predates_pattern: {feedback-jun26: 260bf749e13164eb}\nlabels:\n"
                b"  - {name: feedback-jun26, color: c87283, description: Round-up (Jane + Acme)}\n"
                b"  - {name: feedback-oct26, color: c87283, description: Round-up (Jane + Acme)}\n"
            ),
            "(feedback-oct26): a feedback-* description must match",
        ),
        (
            (
                b"prefixes:\n  - prefix: feedback-\n    name_pattern: '^feedback-(?P<month>[a-z]{3})(?P<year>[0-9]{2})$'\n"
                b"    label_description_pattern: '^Client feedback round-up, (?P<month>[A-Z][a-z]+) 20(?P<year>[0-9]{2})$'\n"
                b"labels:\n  - {name: feedback-oct26, color: c87283, description: 'Client feedback round-up, January 2020'}\n"
            ),
            "the month in the name (oct) and the description (January) differ",
        ),
    ],
)
def test_config_errors_exit_two_without_calling_gh(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    content: bytes | None,
    message: str,
) -> None:
    fake = FakeGh([[]])
    path = tmp_path / "labels.yml"
    if content is not None:
        path.write_bytes(content)

    code, report, err = _run(monkeypatch, capsys, fake, path)

    assert code == 2
    assert report is None
    assert err.startswith("sync_labels: ")
    assert message in err
    assert "Traceback" not in err
    assert fake.calls == []


@pytest.mark.parametrize(
    ("fake", "message"),
    [
        (FakeGh([[]], fail_on="api"), f"gh api repos/{REPO}/labels?per_page=100 failed: HTTP 403"),
        (FakeGh([[]], fail_on="create"), "gh label create failed: HTTP 403"),
        (FakeGh([[STALE_BUG, AREA_DATA, READY_R0, PINNED]], fail_on="edit"), "gh label edit failed: HTTP 403"),
        (_no_gh, "gh CLI not found"),
        (_garbage, "invalid JSON"),
    ],
)
def test_gh_failures_exit_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path, fake: Any, message: str
) -> None:
    code, report, err = _run(monkeypatch, capsys, fake, labels_file)

    assert code == 2
    assert report is None
    assert message in err
    assert "Traceback" not in err


@pytest.mark.parametrize("argv", [["--repo", REPO], ["--labels", "labels.yml"], ["--labels", "x", "--repo", "nope"]])
def test_usage_errors_exit_two(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(argv)

    assert exc.value.code == 2
