from __future__ import annotations

import json
import os
from pathlib import Path

DIR_VAR = "AGNES_MARKDOWN_READS_DIR"
ROOT_VAR = "AGNES_MARKDOWN_READS_ROOT"
TEST_VAR = "AGNES_MARKDOWN_READS_TEST"
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR


def _is_read(args: tuple) -> bool:
    mode = args[1] if len(args) > 1 else None
    if isinstance(mode, str):
        return not any(flag in mode for flag in "wax+")
    if not os.path.isabs(os.fsdecode(args[0])):
        return False
    flags = args[2] if len(args) > 2 else 0
    return not (isinstance(flags, int) and flags & _WRITE_FLAGS)


def _names_markdown(target: object) -> bool:
    if isinstance(target, bytes):
        return target.endswith(b".md")
    return isinstance(target, str) and target.endswith(".md")


class Recorder:
    def __init__(self, root: Path, out: Path, label: str) -> None:
        self.root = str(root)
        self.out = out
        self.label = label
        self.current = ""
        self.reads: dict[str, set[str]] = {}

    def hook(self, event: str, args: tuple) -> None:
        if event != "open" or not self.current or not args or not _names_markdown(args[0]):
            return
        try:
            if not _is_read(args):
                return
            relative = os.path.relpath(os.path.abspath(os.fsdecode(args[0])), self.root)
        except (OSError, ValueError, TypeError):
            return
        if relative.startswith(os.pardir):
            return
        self.reads.setdefault(Path(relative).as_posix(), set()).add(self.current)

    def write(self) -> None:
        if not self.reads:
            return
        self.out.mkdir(parents=True, exist_ok=True)
        payload = {path: sorted(tests) for path, tests in sorted(self.reads.items())}
        (self.out / f"{self.label}-{os.getpid()}.json").write_text(json.dumps(payload), encoding="utf-8")


def install_for_subprocess() -> Recorder | None:
    import atexit
    import sys

    test, root, out = os.environ.get(TEST_VAR), os.environ.get(ROOT_VAR), os.environ.get(DIR_VAR)
    if not (test and root and out):
        return None
    recorder = Recorder(Path(root), Path(out), "subprocess")
    recorder.current = test
    sys.addaudithook(recorder.hook)
    atexit.register(recorder.write)
    return recorder
