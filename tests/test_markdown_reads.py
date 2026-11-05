from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts.ci import markdown_reads
from scripts.ci.markdown_reads_site.markdown_read_hook import Recorder


def _as_import_system(recorder: Recorder, directory: str) -> None:
    recorder.hook("os.listdir", (directory,))


_as_import_system.__code__ = _as_import_system.__code__.replace(co_filename="<frozen importlib._bootstrap_external>")


def test_recorder_keeps_reads_and_listings_under_the_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    recorder = Recorder(root, tmp_path / "reads", "gw0")
    recorder.current = "tests/test_probe.py"
    for args in (
        ("docs/read.md", "r", os.O_RDONLY),
        (str(root / "docs" / "absolute.md"), None, os.O_RDONLY),
        (b"docs/bytes.md", "rb", os.O_RDONLY),
        ("docs/written.md", "w", os.O_WRONLY | os.O_CREAT),
        ("docs/relative.md", None, os.O_RDONLY),
        (str(tmp_path / "outside.md"), "r", os.O_RDONLY),
        ("docs/code.py", "r", os.O_RDONLY),
    ):
        recorder.hook("open", args)
    recorder.hook("os.scandir", (str(root / ".claude" / "skills"),))
    recorder.hook("os.listdir", ("docs",))
    recorder.hook("os.scandir", (None,))
    _as_import_system(recorder, str(root / ".claude"))
    recorder.hook("os.scandir", (str(tmp_path),))
    recorder.current = ""
    recorder.hook("open", ("docs/between.md", "r", os.O_RDONLY))
    recorder.hook("os.scandir", ("docs",))
    recorder.write()
    tracked = ["docs/absolute.md", "docs/between.md", "docs/bytes.md", "docs/read.md", "docs/relative.md"]
    skill = ".claude/skills/x/SKILL.md"
    monkeypatch.setattr(markdown_reads, "tracked_markdown", lambda _root: [*tracked, "docs/written.md", skill])

    table = markdown_reads.build(tmp_path / "reads", root, "c")

    probe = ["tests/test_probe.py"]
    assert table["readers"] == {
        skill: [],
        "docs/absolute.md": probe,
        "docs/between.md": [],
        "docs/bytes.md": probe,
        "docs/read.md": probe,
        "docs/relative.md": [],
        "docs/written.md": [],
    }
    assert table["listers"] == {".": probe, ".claude/skills": probe, "docs": probe}
