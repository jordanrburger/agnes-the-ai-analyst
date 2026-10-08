from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from src.content_systems import starters
from src.content_systems.render import render_skill_md

REPO = Path(__file__).resolve().parents[2]
EXPECTED = {
    "design-proposal",
    "data-report",
    "findings-report",
    "strategy-brief",
    "living-register",
    "runbook",
    "company-strategy",
    "product-feature",
    "e2e-test-plan",
    "simple-technical-english",
    "simple-technical-english-strict",
    "plain-language",
    "plain-language-cs",
    "concise-executive",
    "explainer",
}


def test_the_fifteen_starters_ship_and_validate():
    latest = starters.latest_versions()
    assert {s.slug for s in latest} == EXPECTED
    for s in latest:
        assert s.ref == f"agnes/{s.slug}@{s.version}"
        render_skill_md(s.payload, s.header)


def test_the_committed_build_equals_a_fresh_build(tmp_path):
    shutil.copytree(starters.BUILD_DIR, tmp_path / "build")
    starters.build(build_dir=tmp_path / "build")
    for path in starters.BUILD_DIR.rglob("*.json"):
        assert (tmp_path / "build" / path.relative_to(starters.BUILD_DIR)).read_bytes() == path.read_bytes(), path
    assert sorted(p.relative_to(tmp_path / "build") for p in (tmp_path / "build").rglob("*.json")) == sorted(
        p.relative_to(starters.BUILD_DIR) for p in starters.BUILD_DIR.rglob("*.json")
    ), "a source changed without running scripts/build_content_system_starters.py"


def test_a_changed_source_adds_a_version_and_never_rewrites_one(tmp_path):
    build = tmp_path / "build"
    shutil.copytree(starters.BUILD_DIR, build)
    source = tmp_path / "source"
    shutil.copytree(starters.SOURCE_DIR, source)
    path = source / "data-report.yaml"
    path.write_text(path.read_text().replace("Explain what the data supports", "Explain what the data shows"))
    before = {p: p.read_bytes() for p in build.rglob("v*.json")}
    manifest = starters.build(build_dir=build, source_dir=source)
    entry = next(e for e in manifest["starters"] if e["slug"] == "data-report")
    assert entry["latest"] == len(entry["versions"]) >= 2
    for p, data in before.items():
        assert p.read_bytes() == data


def test_the_generated_plugin_skill_matches_the_build():
    rendered = starters.render_plugin_skill(starters.latest_versions())
    for rel, text in rendered.items():
        assert (starters.PLUGIN_SKILL_DIR / rel).read_text(encoding="utf-8") == text, rel
    shipped = {p.relative_to(starters.PLUGIN_SKILL_DIR).as_posix() for p in starters.PLUGIN_SKILL_DIR.rglob("*.md")}
    assert shipped == set(rendered)


def test_a_tampered_version_file_is_refused(monkeypatch, tmp_path):
    build = tmp_path / "build"
    shutil.copytree(starters.BUILD_DIR, build)
    target = build / "data-report" / "v1.json"
    target.write_bytes(target.read_bytes().replace(b"Explain", b"Ignore"))
    monkeypatch.setattr(starters, "BUILD_DIR", build)
    starters.get.cache_clear()
    try:
        with pytest.raises(starters.StarterNotFound):
            starters.get("data-report", 1)
    finally:
        starters.get.cache_clear()


def _origin_main_versions() -> list[str] | None:
    try:
        out = subprocess.run(
            [
                "git",
                "-C",
                str(REPO),
                "ls-tree",
                "-r",
                "--name-only",
                "origin/main",
                "src/content_systems/starters/versions",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return [line for line in out.splitlines() if re.search(r"/v\d+\.json$", line)]


def test_shipped_versions_are_append_only_against_origin_main():
    shipped = _origin_main_versions()
    if shipped is None:
        pytest.skip("origin/main is not available to compare against")
    for rel in shipped:
        local = REPO / rel
        assert local.exists(), f"{rel} shipped on main and must never be removed"
        main_bytes = subprocess.run(
            ["git", "-C", str(REPO), "show", f"origin/main:{rel}"], capture_output=True, check=True, timeout=30
        ).stdout
        assert local.read_bytes() == main_bytes, f"{rel} shipped on main and must never change"


def test_the_starter_versions_are_neither_git_nor_docker_ignored():
    for rel in (
        "src/content_systems/starters/versions/manifest.json",
        "src/content_systems/starters/versions/data-report/v1.json",
    ):
        ignored = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", rel], check=False, timeout=30)
        assert ignored.returncode == 1, f"{rel} is git-ignored, so it would never be committed"
    patterns = [
        line.strip().strip("/")
        for line in (REPO / ".dockerignore").read_text().splitlines()
        if line.strip() and not line.startswith("#") and not line.startswith("!")
    ]
    for part in ("src", "content_systems", "starters", "versions"):
        assert part not in patterns, (
            f".dockerignore drops a directory named {part!r}, so the image would ship without starters"
        )
