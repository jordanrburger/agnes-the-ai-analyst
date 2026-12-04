from __future__ import annotations

import argparse
import fcntl
import filecmp
import json
import re
import shutil
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

_ASSET = re.compile(r"[A-Za-z0-9._-]+-[A-Za-z0-9_-]{8}\.(css|js|ttf|woff2?|wasm|png|jpe?g|webp|gif|avif|svg|ico)")
_IMAGE_ASSETS = "/app/app/web/static/spa/assets/."


def _assets(directory: Path) -> dict[str, Path]:
    files = {}
    for path in directory.iterdir():
        if not _ASSET.fullmatch(path.name):
            continue
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"SPA asset is not a regular file: {path.name}")
        files[path.name] = path
    if not files:
        raise ValueError(f"No public SPA assets in {directory}")
    return files


def _copy_bundle(container: str, directory: Path) -> Path:
    directory.mkdir()
    subprocess.run(["docker", "cp", f"{container}:{_IMAGE_ASSETS}", str(directory)], check=True)
    return directory


def _merge(sources: dict[str, Path], files: dict[str, Path]) -> None:
    for name in sources.keys() & files.keys():
        if not filecmp.cmp(sources[name], files[name], shallow=False):
            raise ValueError(f"Different content at the same SPA asset URL: {name}")
    sources.update(files)


def publish(store: Path, current: Path, previous: list[Path]) -> int:
    store.mkdir(parents=True, exist_ok=True)
    served = store / "static" / "spa" / "assets"
    served.mkdir(parents=True, exist_ok=True)
    with (store / ".publish.lock").open("a") as lock, TemporaryDirectory(dir=store) as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stage = Path(tmp)
        current_files = _assets(current)
        files = current_files.copy()
        for directory in previous:
            _merge(files, _assets(directory))

        state_path = store / ".generations.json"
        if state_path.exists():
            state = json.loads(state_path.read_text())
            history = set(state["previous"] if set(state["current"]) == current_files.keys() else state["current"])
        else:
            history = set()

        existing = _assets(served) if any(served.iterdir()) else {}
        for name in existing.keys() & files.keys():
            if not filecmp.cmp(existing[name], files[name], shallow=False):
                raise ValueError(f"Different public SPA asset already exists: {name}")

        keep = (history & existing.keys()) | files.keys()
        state = {"current": sorted(current_files), "previous": sorted(keep - current_files.keys())}
        staged_state = stage / "generations.json"
        staged_state.write_text(json.dumps(state) + "\n")

        for name in files.keys() - existing.keys():
            path = stage / "asset"
            shutil.copyfile(files[name], path)
            path.chmod(0o644)
            path.replace(served / name)
        staged_state.replace(state_path)

        for name in existing.keys() - keep:
            existing[name].unlink()
    return len(keep)


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish public SPA assets from the next and still-running containers")
    parser.add_argument("store", type=Path)
    parser.add_argument("current")
    parser.add_argument("previous", nargs="*")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        current = _copy_bundle(args.current, stage / "current")
        previous = [
            _copy_bundle(container, stage / str(index))
            for index, container in enumerate(dict.fromkeys(args.previous))
            if container != args.current
        ]
        count = publish(args.store, current, previous)
    print(f"Published {count} public SPA assets")


if __name__ == "__main__":
    main()
