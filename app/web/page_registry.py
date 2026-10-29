from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PAGES_DIR: Final = REPO_ROOT / "web" / "pages"
GATE_CONFIG: Final = REPO_ROOT / "web" / "gates" / "config.json"
FRAGMENT_KEYS: Final = frozenset({"path", "route", "gate", "mirror", "staged", "status"})
_CONVERTER_RE: Final = re.compile(r"\{(\w+):\w+\}")
STATES: Final = ("blocked", "building", "staged", "jinja", "flipped", "server")
_STATUS_KEYS: Final = frozenset({"state", "pr", "blocked"})


def fragment_name(path: str) -> str:
    stem = _CONVERTER_RE.sub(r"{\1}", path).strip("/").replace("/", ".")
    return stem or "index"


def _sort_key(path: str) -> list[tuple[bool, str]]:
    return [(segment.startswith("{") or segment == "$", segment) for segment in path.split("/")]


def load_fragments(pages_dir: Path = PAGES_DIR) -> list[dict[str, Any]]:
    if not pages_dir.is_dir():
        return []
    fragments = []
    for file in sorted(pages_dir.glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or type(data.get("path")) is not str:
            raise ValueError(f"{file.name}: a page fragment is an object with a string 'path'")
        unknown = sorted(set(data) - FRAGMENT_KEYS)
        if unknown:
            raise ValueError(f"{file.name}: unknown field(s) {unknown}; a fragment may carry {sorted(FRAGMENT_KEYS)}")
        expected = f"{fragment_name(data['path'])}.json"
        if file.name != expected:
            raise ValueError(f"{file.name}: holds {data['path']!r}, so it must be named {expected}")
        for key in FRAGMENT_KEYS - {"path"}:
            if key in data and not isinstance(data[key], dict):
                raise ValueError(f"{file.name}: '{key}' must be an object")
        if "status" in data:
            _check_status(file.name, data["status"])
        fragments.append(data)
    return sorted(fragments, key=lambda f: _sort_key(f["path"]))


def _check_status(name: str, status: dict[str, Any]) -> None:
    unknown = sorted(set(status) - _STATUS_KEYS)
    if unknown:
        raise ValueError(f"{name}: unknown status field(s) {unknown}; status may carry {sorted(_STATUS_KEYS)}")
    if status.get("state") not in STATES:
        raise ValueError(f"{name}: status.state must be one of {list(STATES)}")
    pr = status.get("pr")
    if pr is not None and (type(pr) is not int or pr <= 0):
        raise ValueError(f"{name}: status.pr must be a pull request number")
    question = status.get("blocked")
    if status["state"] == "blocked" and not (isinstance(question, str) and question.strip()):
        raise ValueError(f"{name}: a blocked page names its open question in status.blocked")


def routes_document(pages_dir: Path = PAGES_DIR) -> dict[str, Any]:
    return {"routes": [{"path": f["path"], **f["route"]} for f in load_fragments(pages_dir) if "route" in f]}


def gate_document(pages_dir: Path = PAGES_DIR, config: Path = GATE_CONFIG) -> dict[str, Any] | None:
    if not config.exists():
        return None
    settings = json.loads(config.read_text(encoding="utf-8"))
    pages = [{"path": f["path"], **f["gate"]} for f in load_fragments(pages_dir) if "gate" in f]
    return {**settings, "pages": pages}


def mirrors_document(pages_dir: Path = PAGES_DIR) -> dict[str, Any]:
    fragments = load_fragments(pages_dir)
    return {
        "mirrors": [{"route": f["path"], **f["mirror"]} for f in fragments if "mirror" in f],
        "staged": [{"route": f["path"], **f["staged"]} for f in fragments if "staged" in f],
    }


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_fragment(fragment: dict[str, Any], pages_dir: Path = PAGES_DIR) -> Path:
    target = pages_dir / f"{fragment_name(fragment['path'])}.json"
    if set(fragment) == {"path"}:
        target.unlink(missing_ok=True)
        return target
    ordered = {key: fragment[key] for key in ("path", "status", "route", "gate", "mirror", "staged") if key in fragment}
    pages_dir.mkdir(parents=True, exist_ok=True)
    target.write_text(_dump(ordered), encoding="utf-8")
    return target


def write_gate_document(document: dict[str, Any], pages_dir: Path = PAGES_DIR, config: Path = GATE_CONFIG) -> None:
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(_dump({k: v for k, v in document.items() if k != "pages"}), encoding="utf-8")
    wanted = {page["path"]: {k: v for k, v in page.items() if k != "path"} for page in document["pages"]}
    existing = {f["path"]: f for f in load_fragments(pages_dir)}
    for path in sorted(set(wanted) | set(existing)):
        fragment = dict(existing.get(path, {"path": path}))
        if path in wanted:
            if fragment.get("gate") == wanted[path]:
                continue
            fragment["gate"] = wanted[path]
        elif "gate" in fragment:
            del fragment["gate"]
            if not fragment.keys() & {"route", "mirror", "staged"}:
                fragment.pop("status", None)
        else:
            continue
        write_fragment(fragment, pages_dir)
