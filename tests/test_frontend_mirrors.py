from __future__ import annotations

import datetime
import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "web" / "mirrors.json"
SPA_ROUTES = REPO_ROOT / "web" / "spa-routes.json"
GATE_PAGES = REPO_ROOT / "web" / "gates" / "pages.json"
NOTICE_SCRIPT = REPO_ROOT / "scripts" / "frontend_mirror_notice.py"
ENTRY_KEYS = {"path", "legacy", "flipped", "jinja", "react", "shared"}

_spec = importlib.util.spec_from_file_location("frontend_mirror_notice", NOTICE_SCRIPT)
assert _spec and _spec.loader
notice = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(notice)


def _mirrors() -> list[dict]:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))["mirrors"]


def _flipped_routes() -> list[dict]:
    routes = json.loads(SPA_ROUTES.read_text(encoding="utf-8"))["routes"]
    return [r for r in routes if r.get("spa")]


def test_every_entry_has_exactly_the_registry_keys():
    for mirror in _mirrors():
        assert set(mirror) == ENTRY_KEYS, mirror.get("path")


def test_every_flipped_route_is_registered_once():
    registered = [m["path"] for m in _mirrors()]
    assert len(registered) == len(set(registered)), "a page is registered twice in web/mirrors.json"
    missing = sorted({r["path"] for r in _flipped_routes()} - set(registered))
    assert not missing, (
        f"spa: true routes with no web/mirrors.json entry: {missing}. A flip registers its mirror "
        "in the same change (docs/frontend-spa.md -> Adding a page)."
    )


def test_every_entry_is_a_flipped_route():
    flipped = {r["path"] for r in _flipped_routes()}
    stale = sorted(m["path"] for m in _mirrors() if m["path"] not in flipped)
    assert not stale, f"web/mirrors.json names pages that are not spa: true in web/spa-routes.json: {stale}"


def test_legacy_path_is_the_prefixed_canonical_path():
    for mirror in _mirrors():
        assert mirror["legacy"] == "/_legacy" + mirror["path"], mirror["path"]


def test_flip_date_is_an_iso_date():
    for mirror in _mirrors():
        datetime.date.fromisoformat(mirror["flipped"])


def test_every_named_path_exists():
    for mirror in _mirrors():
        named = [*mirror["jinja"], *mirror["react"], *(s["path"] for s in mirror["shared"])]
        missing = [p for p in named if not (REPO_ROOT / p).exists()]
        assert not missing, f"{mirror['path']}: web/mirrors.json names files that do not exist: {missing}"


def test_each_head_names_its_page_file():
    for mirror in _mirrors():
        assert any(p.startswith("app/web/templates/") and p.endswith(".html") for p in mirror["jinja"]), mirror["path"]
        assert any(p.startswith("web/src/routes/") and p.endswith(".tsx") for p in mirror["react"]), mirror["path"]


def test_every_shared_file_carries_a_note():
    for mirror in _mirrors():
        for item in mirror["shared"]:
            assert set(item) == {"path", "note"}, mirror["path"]
            assert item["note"].strip(), f"{mirror['path']}: {item['path']} has no note"


def test_every_route_stylesheet_is_listed_as_shared():
    by_path = {m["path"]: m for m in _mirrors()}
    for route in _flipped_routes():
        mirror = by_path.get(route["path"])
        if mirror is None:
            continue
        shared = {s["path"] for s in mirror["shared"]}
        missing = sorted(
            f"app/web/static/{css}" for css in route.get("stylesheets", ()) if f"app/web/static/{css}" not in shared
        )
        assert not missing, (
            f"{route['path']}: stylesheets both heads load but web/mirrors.json does not list: {missing}"
        )


def test_every_mirror_is_covered_by_the_gates():
    gated = {p["path"] for p in json.loads(GATE_PAGES.read_text(encoding="utf-8"))["pages"] if "skip" not in p}
    uncovered = sorted(m["path"] for m in _mirrors() if m["path"] not in gated)
    assert not uncovered, f"mirrored pages web/gates/pages.json does not gate: {uncovered}"


def _registry(tmp_path: pathlib.Path) -> pathlib.Path:
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "mirrors.json").write_text(
        json.dumps(
            {
                "mirrors": [
                    {
                        "path": "/admin/a",
                        "legacy": "/_legacy/admin/a",
                        "flipped": "2026-09-30",
                        "jinja": ["app/web/templates/admin_a.html"],
                        "react": ["web/src/routes/admin/a.tsx", "web/src/features/a"],
                        "shared": [{"path": "app/web/static/css/shared.css", "note": "Row buttons."}],
                    },
                    {
                        "path": "/admin/b",
                        "legacy": "/_legacy/admin/b",
                        "flipped": "2026-09-30",
                        "jinja": ["app/web/templates/admin_b.html"],
                        "react": ["web/src/routes/admin/b.tsx"],
                        "shared": [{"path": "app/web/static/css/shared.css", "note": "Card styles."}],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    return tmp_path


def test_react_file_names_the_jinja_twin(tmp_path):
    root = _registry(tmp_path)
    message = notice.notice_for("web/src/features/a/columns.tsx", root)
    assert "React head of `/admin/a`" in message
    assert "`app/web/templates/admin_a.html`" in message
    assert "gates:structure -g '/admin/a has'" in message


def test_jinja_file_names_the_react_twin(tmp_path):
    root = _registry(tmp_path)
    message = notice.notice_for(str(root / "app/web/templates/admin_a.html"), root)
    assert "Jinja head of `/admin/a`" in message
    assert "`web/src/features/a`" in message


def test_shared_file_names_every_page_that_loads_it(tmp_path):
    root = _registry(tmp_path)
    message = notice.notice_for("app/web/static/css/shared.css", root)
    assert "`/admin/a` (Row buttons.)" in message
    assert "`/admin/b` (Card styles.)" in message


def test_unregistered_or_outside_file_is_silent(tmp_path):
    root = _registry(tmp_path)
    assert notice.notice_for("web/src/features/ab/x.tsx", root) == ""
    assert notice.notice_for("/elsewhere/web/src/features/a/x.tsx", root) == ""


def test_missing_or_malformed_registry_is_silent(tmp_path):
    assert notice.notice_for("web/src/routes/admin/a.tsx", tmp_path) == ""
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "mirrors.json").write_text("{", encoding="utf-8")
    assert notice.notice_for("web/src/routes/admin/a.tsx", tmp_path) == ""


@pytest.mark.parametrize("bad", [None, "web/src/x.tsx", 3, [None, 3]])
def test_a_malformed_entry_field_is_skipped_not_raised(tmp_path, bad):
    (tmp_path / "web").mkdir()
    entry = {"path": "/admin/a", "legacy": "/_legacy/admin/a", "jinja": bad, "react": bad, "shared": bad}
    (tmp_path / "web" / "mirrors.json").write_text(json.dumps({"mirrors": [entry]}), encoding="utf-8")
    assert notice.notice_for("web/src/routes/admin/a.tsx", tmp_path) == ""


def _run(payload: str, root: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(NOTICE_SCRIPT)],
        input=payload,
        text=True,
        capture_output=True,
        env={"CLAUDE_PROJECT_DIR": str(root), "PATH": ""},
        check=False,
    )


def test_hook_emits_additional_context_for_a_mirrored_file(tmp_path):
    root = _registry(tmp_path)
    result = _run(json.dumps({"tool_input": {"file_path": str(root / "web/src/routes/admin/b.tsx")}}), root)
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PostToolUse"
    assert "React head of `/admin/b`" in output["additionalContext"]


@pytest.mark.parametrize(
    "payload", ["", "not json", "[]", '{"tool_input": {}}', '{"tool_input": {"file_path": "x.py"}}']
)
def test_hook_is_silent_on_anything_else(tmp_path, payload):
    result = _run(payload, _registry(tmp_path))
    assert result.returncode == 0
    assert result.stdout == ""
