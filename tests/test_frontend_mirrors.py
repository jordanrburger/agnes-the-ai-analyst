from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

from app.web.page_registry import gate_document, mirrors_document, routes_document
from scripts.frontend_mirror_notice import main, notices_for

REPO_ROOT = Path(__file__).resolve().parents[1]


def _mirrors() -> list[dict]:
    return mirrors_document()["mirrors"]


def _staged() -> list[dict]:
    return mirrors_document()["staged"]


def _entries() -> list[dict]:
    return [*_mirrors(), *_staged()]


def _spa_routes() -> list[dict]:
    return routes_document()["routes"]


def _paths_of(entry: dict) -> list[str]:
    return [*entry["heads"]["jinja"], *entry["heads"]["react"], *(s["path"] for s in entry["shared"])]


def test_every_mirrored_route_is_a_flipped_spa_route() -> None:
    by_path = {r["path"]: r for r in _spa_routes()}
    for m in _mirrors():
        route = by_path.get(m["route"])
        assert route is not None, f"{m['route']} is in web/pages (mirror record) but not in web/pages (route record)"
        assert route["spa"] is True, f"{m['route']} has a mirror entry but is not served as SPA"
        assert route.get("legacy", True) is True, (
            f"{m['route']} declares legacy:false (no Jinja twin) yet has a mirror entry"
        )


def test_every_flipped_route_with_a_jinja_twin_is_registered() -> None:
    registered = {m["route"] for m in _mirrors()}
    missing = [r["path"] for r in _spa_routes() if r["spa"] and r.get("legacy", True) and r["path"] not in registered]
    assert not missing, (
        "flipped pages with a Jinja twin and no web/pages entry: "
        + ", ".join(missing)
        + " — add the entry in the PR that flips the page (docs/frontend-spa.md → Mirrors)"
    )


def test_every_staged_route_is_an_unflipped_spa_route_with_a_jinja_head() -> None:
    by_path = {r["path"]: r for r in _spa_routes()}
    for m in _staged():
        route = by_path.get(m["route"])
        assert route is not None, (
            f"{m['route']} is staged in web/pages (mirror record) but not in web/pages (route record)"
        )
        assert route["spa"] is False, (
            f"{m['route']} is served as SPA; move its entry from staged to mirrors in the PR that flips it"
        )
        assert route.get("legacy", True) is True, f"{m['route']} declares legacy:false yet is staged"


def test_every_unflipped_route_with_a_react_head_is_staged() -> None:
    staged = {m["route"] for m in _staged()}
    missing = [r["path"] for r in _spa_routes() if not r["spa"] and r["path"] not in staged]
    assert not missing, (
        "React heads built behind spa:false with no web/pages `staged` entry: "
        + ", ".join(missing)
        + " — add the entry in the PR that adds the React head (docs/frontend-spa.md → Mirrors)"
    )


def test_staged_metadata_is_well_formed() -> None:
    routes = [m["route"] for m in _entries()]
    assert len(routes) == len(set(routes)), "a route has two web/pages (mirror record) entries"
    for m in _staged():
        assert "legacy_route" not in m and "flipped" not in m, f"{m['route']}: a staged page has no twin yet"
        assert m["heads"]["react"][0].startswith("web/src/routes/"), m["route"]
        assert m["heads"]["jinja"][0].startswith("app/web/templates/"), m["route"]


def test_every_registered_path_exists_and_every_shared_file_says_why() -> None:
    for m in _entries():
        for rel in _paths_of(m):
            assert (REPO_ROOT / rel).exists(), f"{m['route']}: {rel} does not exist"
        for shared in m["shared"]:
            assert shared["note"].strip(), f"{m['route']}: {shared['path']} has no note"


def test_mirror_metadata_is_well_formed() -> None:
    routes = [m["route"] for m in _mirrors()]
    assert len(routes) == len(set(routes)), "a route has two web/pages (mirror record) entries"
    for m in _mirrors():
        assert m["legacy_route"] == f"/_legacy{m['route']}", m["route"]
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", m["flipped"]), m["route"]
        assert isinstance(m["heads"]["react"], list) and m["heads"]["react"], m["route"]
        assert isinstance(m["heads"]["jinja"], list) and m["heads"]["jinja"], m["route"]
        assert m["heads"]["jinja"][0].startswith("app/web/templates/"), m["route"]


_PAGE_SCRIPT = re.compile(r"static_url\(\s*['\"](js/[^'\"]+\.js)['\"]")
_PAGE_STYLESHEET = re.compile(r"static_url\(\s*['\"](css/[^'\"]+\.css)['\"]")


def test_every_page_script_the_jinja_head_loads_is_registered() -> None:
    for m in _entries():
        template = (REPO_ROOT / m["heads"]["jinja"][0]).read_text()
        loaded = {f"app/web/static/{s}" for s in _PAGE_SCRIPT.findall(template) if not s.startswith("js/components/")}
        registered = {*m["heads"]["jinja"], *(s["path"] for s in m["shared"])}
        missing = sorted(loaded - registered)
        assert not missing, (
            f"{m['route']}: the Jinja head loads {missing}, which web/pages (mirror record) does not list; "
            "add a page-only script to heads.jinja, or to shared with a note when the React head also relies on it"
        )


def test_every_stylesheet_the_jinja_head_links_is_registered() -> None:
    for m in _entries():
        template = (REPO_ROOT / m["heads"]["jinja"][0]).read_text()
        linked = {f"app/web/static/{s}" for s in _PAGE_STYLESHEET.findall(template)}
        registered = {*m["heads"]["jinja"], *(s["path"] for s in m["shared"])}
        missing = sorted(linked - registered)
        assert not missing, (
            f"{m['route']}: the Jinja head links {missing}, which web/pages (mirror record) does not list; "
            "add a Jinja-only stylesheet to heads.jinja, or to shared with a note when the React head also relies on it"
        )


def test_every_stylesheet_the_route_declares_is_registered_as_shared() -> None:
    by_path = {r["path"]: r for r in _spa_routes()}
    for m in _entries():
        declared = {f"app/web/static/{s.lstrip('/')}" for s in by_path[m["route"]].get("stylesheets", [])}
        registered = {s["path"] for s in m["shared"]}
        missing = sorted(declared - registered)
        assert not missing, (
            f"{m['route']} links {missing} from web/pages (route record) but web/pages (mirror record) does not list them as shared"
        )


def test_both_heads_are_covered_by_the_gates(shared_app) -> None:
    gated = {p["path"] for p in gate_document()["pages"]}
    served = {getattr(r, "path", None) for r in shared_app.routes}
    for m in _mirrors():
        assert m["route"] in gated, f"{m['route']} is not in web/pages (gate record)"
        assert m["legacy_route"] in served, f"{m['legacy_route']} is not registered in app/web/router.py"


def test_a_route_without_a_jinja_twin_serves_no_legacy_path(shared_app) -> None:
    served = {getattr(r, "path", None) for r in shared_app.routes}
    twinless = [r["path"] for r in _spa_routes() if r["spa"] and r.get("legacy", True) is False]
    leaked = [p for p in twinless if f"/_legacy{p}" in served]
    assert not leaked, "legacy:false routes that still serve a /_legacy twin: " + ", ".join(leaked)


def test_notice_fires_for_every_registered_path() -> None:
    registry = _mirrors()
    for m in registry:
        for rel in _paths_of(m):
            out = "\n".join(notices_for(rel, registry))
            assert m["route"] in out, f"no notice for {rel}"
            assert m["legacy_route"] in out, f"the notice for {rel} does not name the Jinja twin"


def test_notice_fires_for_every_staged_path_and_says_the_react_head_is_not_live() -> None:
    registry = _entries()
    for m in _staged():
        for rel in _paths_of(m):
            out = "\n".join(notices_for(rel, registry))
            assert m["route"] in out, f"no notice for {rel}"
            assert "not live yet" in out, f"the notice for {rel} does not say the React head is staged"
            assert f"/_legacy{m['route']}" not in out, f"the notice for {rel} names a twin that is not served"


def test_the_default_registry_includes_staged_entries() -> None:
    if not _staged():
        pytest.skip("no page is staged")
    m = _staged()[0]
    out = "\n".join(notices_for(m["heads"]["jinja"][0]))
    assert m["route"] in out and "not live yet" in out


def test_notice_fires_for_a_file_inside_a_registered_directory_and_an_absolute_path() -> None:
    if not _mirrors():
        pytest.skip("no page has a Jinja twin")
    registry = _mirrors()
    feature_dir = next(p for p in registry[0]["heads"]["react"] if p.endswith("/"))
    assert notices_for(f"{feature_dir}Anything.tsx", registry)
    assert notices_for(str(REPO_ROOT / registry[0]["heads"]["jinja"][0]), registry)


def test_notice_is_silent_for_an_unrelated_file() -> None:
    registry = _mirrors()
    assert notices_for("src/db.py", registry) == []
    assert notices_for("app/web/static/css/icon_btn.css.bak", registry) == []


def test_hook_mode_emits_additional_context_only_for_a_mirrored_file(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if not _mirrors():
        pytest.skip("no page has a Jinja twin")
    jinja = _mirrors()[0]["heads"]["jinja"][0]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_input": {"file_path": jinja}})))
    assert main(["frontend_mirror_notice.py", "--hook"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert _mirrors()[0]["legacy_route"] in payload["hookSpecificOutput"]["additionalContext"]

    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_input": {"file_path": "src/db.py"}})))
    assert main(["frontend_mirror_notice.py", "--hook"]) == 0
    assert capsys.readouterr().out == ""

    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert main(["frontend_mirror_notice.py", "--hook"]) == 0


def test_the_notice_is_wired_as_a_post_edit_hook() -> None:
    settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text())
    commands = [h["command"] for entry in settings["hooks"]["PostToolUse"] for h in entry["hooks"]]
    assert any("frontend_mirror_notice.py" in c and "--hook" in c for c in commands)


def test_hook_mode_resolves_a_relative_path_against_the_payload_cwd(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    if not _mirrors():
        pytest.skip("no page has a Jinja twin")
    m = _mirrors()[0]
    jinja = Path(m["heads"]["jinja"][0])
    payload = {"cwd": str(REPO_ROOT / jinja.parent), "tool_input": {"file_path": jinja.name}}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["frontend_mirror_notice.py", "--hook"]) == 0
    context = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert m["legacy_route"] in context
