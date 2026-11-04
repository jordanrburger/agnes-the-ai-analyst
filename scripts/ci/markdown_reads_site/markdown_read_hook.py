from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import FrameType

DIR_VAR = "AGNES_MARKDOWN_READS_DIR"
ROOT_VAR = "AGNES_MARKDOWN_READS_ROOT"
TEST_VAR = "AGNES_MARKDOWN_READS_TEST"
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR
_LISTING_EVENTS = frozenset({"os.listdir", "os.scandir"})
_MACHINERY_FILES = ("<frozen importlib", "<frozen zipimport")
_MACHINERY_MODULES = ("importlib", "_frozen_importlib", "zipimport", "pkgutil", "pkg_resources", "site", "_pytest")
_MACHINERY_FRAME_DEPTH = 3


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


def _called_by_machinery() -> bool:
    frame: FrameType | None = sys._getframe(1)
    for _ in range(_MACHINERY_FRAME_DEPTH):
        if frame is None:
            return False
        module = frame.f_globals.get("__name__") or ""
        if frame.f_code.co_filename.startswith(_MACHINERY_FILES) or module.split(".")[0] in _MACHINERY_MODULES:
            return True
        frame = frame.f_back
    return False


class Recorder:
    def __init__(self, root: Path, out: Path, label: str) -> None:
        self.root = str(root)
        self.out = out
        self.label = label
        self.current = ""
        self.reads: dict[str, set[str]] = {}
        self.listings: dict[str, set[str]] = {}

    def _relative(self, target: str | bytes) -> str | None:
        relative = os.path.relpath(os.path.abspath(os.fsdecode(target)), self.root)
        return None if relative.startswith(os.pardir) else Path(relative).as_posix()

    def hook(self, event: str, args: tuple) -> None:
        if not self.current or not args:
            return
        if event in _LISTING_EVENTS:
            self._record_listing(args[0])
        elif event == "open" and _names_markdown(args[0]):
            self._record_read(args)

    def _record_read(self, args: tuple) -> None:
        try:
            relative = self._relative(args[0]) if _is_read(args) else None
        except (OSError, ValueError, TypeError):
            return
        if relative is not None:
            self.reads.setdefault(relative, set()).add(self.current)

    def _record_listing(self, target: object) -> None:
        if target is None:
            target = "."
        if not isinstance(target, (str, bytes)) or _called_by_machinery():
            return
        try:
            relative = self._relative(target)
        except (OSError, ValueError, TypeError):
            return
        if relative is not None:
            self.listings.setdefault(relative, set()).add(self.current)

    def write(self) -> None:
        if not self.reads and not self.listings:
            return
        self.out.mkdir(parents=True, exist_ok=True)
        payload = {
            "reads": {path: sorted(tests) for path, tests in sorted(self.reads.items())},
            "listings": {path: sorted(tests) for path, tests in sorted(self.listings.items())},
        }
        (self.out / f"{self.label}-{os.getpid()}.json").write_text(json.dumps(payload), encoding="utf-8")


def install_for_subprocess() -> Recorder | None:
    import atexit

    test, root, out = os.environ.get(TEST_VAR), os.environ.get(ROOT_VAR), os.environ.get(DIR_VAR)
    if not (test and root and out):
        return None
    recorder = Recorder(Path(root), Path(out), "subprocess")
    recorder.current = test
    sys.addaudithook(recorder.hook)
    atexit.register(recorder.write)
    return recorder
