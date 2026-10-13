from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.backlog import sync_labels
from scripts.backlog.sync_labels import LabelSpec, SyncConfigError, load_label_specs, main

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


class FakeGh:
    def __init__(self, existing: list[dict[str, str]], fail_on: str | None = None) -> None:
        self.existing = existing
        self.fail_on = fail_on
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "gh"
        assert "shell" not in kwargs
        self.calls.append(cmd)
        verb = cmd[2]
        if verb == self.fail_on:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 403: Resource not accessible")
        if verb == "list":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(self.existing), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def writes(self) -> list[list[str]]:
        return [call for call in self.calls if call[2] in ("create", "edit")]


@pytest.fixture
def labels_file(tmp_path: Path) -> Path:
    path = tmp_path / "labels.yml"
    path.write_text(yaml.safe_dump(LABELS_YML, sort_keys=False), encoding="utf-8")
    return path


def _install(monkeypatch: pytest.MonkeyPatch, fake: FakeGh) -> FakeGh:
    monkeypatch.setattr(sync_labels.subprocess, "run", fake)
    return fake


def _run(labels_file: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, Any]:
    code = main(["--labels", str(labels_file), "--repo", REPO, *extra])
    out = capsys.readouterr().out
    return code, json.loads(out) if out else None


def test_creates_missing_updates_changed_and_skips_equal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    fake = _install(
        monkeypatch,
        FakeGh(
            [
                {"name": "bug", "color": "d73a4a", "description": "Something isn't working"},
                {"name": "ready:r0", "color": "ededed", "description": "Old text"},
            ]
        ),
    )

    code, report = _run(labels_file, capsys)

    assert code == 0
    assert report == {"created": ["area:data", "Pinned"], "updated": ["ready:r0"], "unchanged": 1, "dry_run": False}
    assert fake.writes() == [
        ["gh", "label", "create", f"--repo={REPO}", "--color=c5def5", "--description=Area: data", "--", "area:data"],
        [
            "gh",
            "label",
            "create",
            f"--repo={REPO}",
            "--color=0e8a16",
            "--description=Kept open on purpose",
            "--",
            "Pinned",
        ],
        ["gh", "label", "edit", f"--repo={REPO}", "--color=ededed", "--description=Readiness r0", "--", "ready:r0"],
    ]


def test_color_change_alone_is_an_update(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    fake = _install(
        monkeypatch,
        FakeGh(
            [
                {"name": "area:data", "color": "ffffff", "description": "Area: data"},
                {"name": "ready:r0", "color": "ededed", "description": "Readiness r0"},
                {"name": "bug", "color": "d73a4a", "description": "Something isn't working"},
                {"name": "pinned", "color": "0e8a16", "description": "Kept open on purpose"},
            ]
        ),
    )

    code, report = _run(labels_file, capsys)

    assert code == 0
    assert report["updated"] == ["area:data"]
    assert report["created"] == []
    assert report["unchanged"] == 3
    assert [call[2] for call in fake.writes()] == ["edit"]


def test_everything_equal_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    fake = _install(
        monkeypatch,
        FakeGh(
            [
                {"name": "area:data", "color": "C5DEF5", "description": "Area: data"},
                {"name": "ready:r0", "color": "ededed", "description": "Readiness r0"},
                {"name": "bug", "color": "d73a4a", "description": "Something isn't working"},
                {"name": "Pinned", "color": "0e8a16", "description": "Kept open on purpose"},
            ]
        ),
    )

    code, report = _run(labels_file, capsys)

    assert code == 0
    assert report == {"created": [], "updated": [], "unchanged": 4, "dry_run": False}
    assert fake.writes() == []


def test_name_match_is_case_insensitive_and_keeps_github_casing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    fake = _install(
        monkeypatch,
        FakeGh(
            [
                {"name": "AREA:Data", "color": "c5def5", "description": "Area: data"},
                {"name": "pinned", "color": "000000", "description": ""},
            ]
        ),
    )

    code, report = _run(labels_file, capsys)

    assert code == 0
    assert report["created"] == ["ready:r0", "bug"]
    assert report["updated"] == ["pinned"]
    assert report["unchanged"] == 1
    edits = [call for call in fake.writes() if call[2] == "edit"]
    assert edits == [
        [
            "gh",
            "label",
            "edit",
            f"--repo={REPO}",
            "--color=0e8a16",
            "--description=Kept open on purpose",
            "--",
            "pinned",
        ]
    ]


def test_labels_missing_from_the_file_are_never_touched(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    fake = _install(
        monkeypatch,
        FakeGh(
            [
                {"name": "wontfix", "color": "ffffff", "description": "Will not be worked on"},
                {"name": "feature:old", "color": "aaaaaa", "description": ""},
            ]
        ),
    )

    code, _ = _run(labels_file, capsys)

    assert code == 0
    assert all(call[2] in ("list", "create") for call in fake.calls)
    assert not any("wontfix" in call or "feature:old" in call for call in fake.writes())


def test_dry_run_makes_no_write_calls(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    fake = _install(monkeypatch, FakeGh([{"name": "bug", "color": "000000", "description": "Old"}]))

    code, report = _run(labels_file, capsys, "--dry-run")

    assert code == 0
    assert report == {
        "created": ["area:data", "ready:r0", "Pinned"],
        "updated": ["bug"],
        "unchanged": 0,
        "dry_run": True,
    }
    assert [call[1:3] for call in fake.calls] == [["label", "list"]]


def test_prefixes_and_closed_families_are_not_labels() -> None:
    specs = load_label_specs(FIXTURE_LABELS)
    listed = yaml.safe_load(FIXTURE_LABELS.read_text(encoding="utf-8"))["labels"]

    assert [spec.name for spec in specs] == [entry["name"] for entry in listed]
    assert not any(spec.name in ("area:", "feedback-", "sr:", "factory:", "agent-", "feature:") for spec in specs)
    assert all(isinstance(spec, LabelSpec) and len(spec.color) == 6 for spec in specs)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("labels: [\n", "not valid YAML"),
        ("- name: bug\n", "mapping with a 'labels' list"),
        ("labels:\n  - name: bug\n    color: '#d73a4a'\n    description: x\n", "six hex digits"),
        ("labels:\n  - name: bug\n    color: d73a4a\n", "description string"),
        ("labels:\n  - color: d73a4a\n    description: x\n", "non-empty name"),
        (
            "labels:\n  - {name: bug, color: d73a4a, description: x}\n  - {name: BUG, color: d73a4a, description: x}\n",
            "more than once",
        ),
    ],
)
def test_invalid_labels_file_raises(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "labels.yml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(SyncConfigError, match=message):
        load_label_specs(path)


def test_missing_labels_file_exits_two_without_calling_gh(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    fake = _install(monkeypatch, FakeGh([]))

    code = main(["--labels", str(tmp_path / "absent.yml"), "--repo", REPO])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "labels file not found" in captured.err
    assert "Traceback" not in captured.err
    assert fake.calls == []


def test_invalid_labels_file_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    _install(monkeypatch, FakeGh([]))
    path = tmp_path / "labels.yml"
    path.write_text("labels: {name: bug}\n", encoding="utf-8")

    code = main(["--labels", str(path), "--repo", REPO])

    assert code == 2
    assert "sync_labels:" in capsys.readouterr().err


@pytest.mark.parametrize("verb", ["list", "create"])
def test_gh_failure_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path, verb: str
) -> None:
    _install(monkeypatch, FakeGh([], fail_on=verb))

    code = main(["--labels", str(labels_file), "--repo", REPO])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert f"gh label {verb} failed: HTTP 403" in captured.err


def test_gh_missing_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    def no_gh(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("gh")

    monkeypatch.setattr(sync_labels.subprocess, "run", no_gh)

    assert main(["--labels", str(labels_file), "--repo", REPO, "--dry-run"]) == 2
    assert "gh CLI not found" in capsys.readouterr().err


def test_gh_invalid_json_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], labels_file: Path
) -> None:
    def garbage(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="not json", stderr="")

    monkeypatch.setattr(sync_labels.subprocess, "run", garbage)

    assert main(["--labels", str(labels_file), "--repo", REPO, "--dry-run"]) == 2
    assert "invalid JSON" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["--repo", REPO], ["--labels", "labels.yml"], ["--labels", "x", "--repo", "nope"]])
def test_usage_errors_exit_two(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(argv)

    assert exc.value.code == 2
