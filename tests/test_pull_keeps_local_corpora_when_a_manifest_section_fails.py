from __future__ import annotations

from pathlib import Path

import pytest

from cli.commands.pull import pull_app
from tests._cli import CliRunner


@pytest.fixture(autouse=True)
def _isolate_config_dir(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "_agnes_cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg_dir))


def _route_cli_to(client, token, monkeypatch):
    auth = {"Authorization": f"Bearer {token}"}

    def _api_get(path, *args, params=None, **kwargs):
        return client.get(path, params=params, headers=auth)

    def _stream_download(path, target_path, progress_callback=None, headers_out=None):
        resp = client.get(path, headers=auth)
        resp.raise_for_status()
        Path(target_path).write_bytes(resp.content)
        return len(resp.content)

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)


def _seed_local_knowledge(workspace: Path) -> list[Path]:
    corpus = workspace / "user" / "knowledge" / "col_a.duckdb"
    digest = workspace / ".claude" / "rules" / "ka_handbook.md"
    for path in (corpus, digest):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"local copy")
    return [corpus, digest]


@pytest.mark.parametrize(
    "section",
    ["_build_knowledge_artifacts_section", "_build_memory_domains_section"],
    ids=["knowledge-artifacts", "memory-domains"],
)
def test_pull_deletes_no_local_corpus_when_a_manifest_section_fails(seeded_app, tmp_path, monkeypatch, section):
    def _boom(*args, **kwargs):
        raise RuntimeError("section down")

    monkeypatch.setattr(f"app.api.sync.{section}", _boom)
    _route_cli_to(seeded_app["client"], seeded_app["admin_token"], monkeypatch)
    workspace = tmp_path / "ws"
    local = _seed_local_knowledge(workspace)
    monkeypatch.setenv("AGNES_SERVER", "http://server.test")
    monkeypatch.setenv("AGNES_TOKEN", "tok")

    outcome = CliRunner().invoke(pull_app, ["--workspace", str(workspace), "--quiet"])

    assert outcome.exit_code != 0
    assert "manifest_unavailable" in (outcome.stderr or "") + (outcome.stdout or "")
    assert all(path.read_bytes() == b"local copy" for path in local)
    assert sorted(p.name for p in (workspace / "user" / "knowledge").iterdir()) == ["col_a.duckdb"]


@pytest.mark.parametrize(
    "section",
    ["_build_knowledge_artifacts_section", "_build_memory_domains_section"],
    ids=["knowledge-artifacts", "memory-domains"],
)
def test_manifest_answers_503_when_a_knowledge_or_memory_section_cannot_be_built(seeded_app, monkeypatch, section):
    def _boom(*args, **kwargs):
        raise RuntimeError("section down")

    monkeypatch.setattr(f"app.api.sync.{section}", _boom)

    r = seeded_app["client"].get("/api/sync/manifest", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["error"] == "manifest_unavailable"
    assert r.headers["Retry-After"] == "5"
