"""Tests for `agnes admin metrics {import,export,validate}`."""

from tests._cli import CliRunner

# CI-safety: Typer/rich emits ANSI escapes in --help output. Strip before asserts.
_ANSI_RE = __import__("re").compile(r"\x1b\[[0-9;]*m")


def _clean(s: str) -> str:
    return _ANSI_RE.sub("", s)


from cli.commands.admin import admin_app


def test_admin_metrics_subcommands_present():
    runner = CliRunner()
    result = runner.invoke(admin_app, ["metrics", "--help"])
    assert result.exit_code == 0
    assert "import" in _clean(result.output)
    assert "export" in _clean(result.output)
    assert "validate" in _clean(result.output)


def test_import_help_documents_the_reconcile_flags():
    runner = CliRunner()
    result = runner.invoke(admin_app, ["metrics", "import", "--help"])
    assert result.exit_code == 0
    out = _clean(result.output)
    assert "--prune" in out
    assert "--dry-run" in out
    assert "--source-ref" in out


class _FakeRepo:
    """Stands in for the metric repo so the CLI's own reporting is the subject.

    The reconcile semantics are covered against real backends in
    tests/test_metrics.py and tests/db_pg/test_ported_methods_contract.py.
    """

    def __init__(self, report):
        self.report = report
        self.calls = []

    def reconcile_from_yaml(self, path, **kwargs):
        self.calls.append((str(path), kwargs))
        return self.report


def _run(monkeypatch, tmp_path, report, argv):
    import cli.commands.admin_metrics as mod

    repo = _FakeRepo(report)
    monkeypatch.setattr(mod, "metric_repo", lambda: repo)
    monkeypatch.setattr(mod, "require_local_state", lambda: None)
    monkeypatch.setattr(mod, "_audit_prune", lambda *a, **k: None)
    monkeypatch.setattr(mod, "resolve_server_url", lambda: None)
    (tmp_path / "m").mkdir()
    result = CliRunner().invoke(admin_app, ["metrics", "import", str(tmp_path / "m"), *argv])
    return result, repo


def test_import_without_prune_says_what_it_left_behind(monkeypatch, tmp_path):
    """An operator who forgot --prune must not read a clean import as
    'everything is in sync'."""
    report = {"added": ["a/1"], "updated": [], "adopted": [], "written": ["a/1"], "deleted": []}
    result, _ = _run(monkeypatch, tmp_path, report, [])
    assert result.exit_code == 0, result.output
    assert "--prune not set" in _clean(result.output)


def test_dry_run_says_would_and_passes_the_flag_through(monkeypatch, tmp_path):
    report = {"added": ["a/1"], "updated": [], "adopted": [], "written": ["a/1"], "deleted": ["a/2"]}
    result, repo = _run(monkeypatch, tmp_path, report, ["--dry-run", "--prune"])
    out = _clean(result.output)
    assert "Would import" in out
    assert "would delete a/2" in out
    flags = {k: v for k, v in repo.calls[0][1].items() if k != "on_delete"}
    assert flags == {"source_ref": None, "prune": True, "dry_run": True}
    assert callable(repo.calls[0][1]["on_delete"]), "the repo must be able to audit before each delete"


def test_prune_lists_each_deletion(monkeypatch, tmp_path):
    report = {"added": [], "updated": ["a/1"], "adopted": [], "written": ["a/1"], "deleted": ["a/2", "a/3"]}
    result, _ = _run(monkeypatch, tmp_path, report, ["--prune"])
    out = _clean(result.output)
    assert "deleted a/2" in out and "deleted a/3" in out


def test_source_ref_reaches_the_repo(monkeypatch, tmp_path):
    report = {"added": [], "updated": [], "adopted": [], "written": [], "deleted": []}
    _, repo = _run(monkeypatch, tmp_path, report, ["--source-ref", "finance", "--prune"])
    assert repo.calls[0][1]["source_ref"] == "finance"


def test_refused_prune_exits_with_the_reason_not_a_traceback(monkeypatch, tmp_path):
    """The repo refuses prune shapes that would empty the scope; the operator
    should read why, and the command should fail rather than look successful."""
    import cli.commands.admin_metrics as mod

    class _Refusing:
        def reconcile_from_yaml(self, path, **kwargs):
            raise ValueError("refusing to prune against a single file: …")

    monkeypatch.setattr(mod, "metric_repo", lambda: _Refusing())
    monkeypatch.setattr(mod, "require_local_state", lambda: None)
    (tmp_path / "m").mkdir()
    result = CliRunner().invoke(admin_app, ["metrics", "import", str(tmp_path / "m"), "--prune"])
    assert result.exit_code == 1
    assert "refusing to prune" in _clean(result.output)
    assert "Traceback" not in _clean(result.output)


def test_taking_over_another_sources_metric_is_called_out(monkeypatch, tmp_path):
    """ "added" would read as "a new metric appears"; this row already exists
    and is about to change owner, which the operator needs to see."""
    report = {"added": [], "updated": [], "adopted": ["revenue/mrr"], "written": ["revenue/mrr"], "deleted": []}
    result, _ = _run(monkeypatch, tmp_path, report, ["--dry-run"])
    out = _clean(result.output)
    assert "would take over revenue/mrr" in out
    assert "another source" in out


def test_deletions_carry_the_pre_upgrade_upload_caveat(monkeypatch, tmp_path):
    """Uploads made through /admin before the web_upload split are stamped
    yaml_import and cannot be told apart from CLI imports, so they fall in
    scope. The warning belongs where the deletions are listed, not only in the
    release notes."""
    report = {"added": [], "updated": [], "adopted": [], "written": [], "deleted": ["a/2"]}
    result, _ = _run(monkeypatch, tmp_path, report, ["--prune", "--dry-run"])
    out = _clean(result.output)
    assert "before this release are indistinguishable" in out


def test_no_caveat_when_there_is_nothing_to_delete(monkeypatch, tmp_path):
    report = {"added": ["a/1"], "updated": [], "adopted": [], "written": ["a/1"], "deleted": []}
    result, _ = _run(monkeypatch, tmp_path, report, ["--prune"])
    assert "indistinguishable" not in _clean(result.output)


def test_unreadable_files_are_reported_not_swallowed(monkeypatch, tmp_path):
    """Skipping a broken file is right — one bad file must not abort a
    directory — but silence lets a partial import read as a complete one."""
    report = {
        "added": ["a/1"],
        "updated": [],
        "adopted": [],
        "written": ["a/1"],
        "deleted": [],
        "unreadable": ["/x/revenue/broken.yml"],
    }
    result, _ = _run(monkeypatch, tmp_path, report, [])
    out = _clean(result.output)
    assert "skipped /x/revenue/broken.yml" in out


def test_files_the_glob_skipped_are_named_on_stderr(monkeypatch, tmp_path):
    report = {
        "added": [],
        "updated": [],
        "adopted": [],
        "written": [],
        "deleted": [],
        "skipped": [str(tmp_path / "m" / "metrics.yml")],
    }
    result, _ = _run(monkeypatch, tmp_path, report, [])
    assert "skipped" in result.stderr
    assert "metrics.yml" in result.stderr
    assert "metrics.yml" not in result.stdout


class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


def _api_tree(tmp_path):
    root = tmp_path / "metrics"
    (root / "revenue").mkdir(parents=True)
    (root / "revenue" / "mrr.yml").write_text("name: mrr\nsql: SELECT 1\n")
    (root / "top.yml").write_text("name: top\n")
    return root


def _api_run(monkeypatch, tmp_path, argv, response=None, configured=True):
    import cli.commands.admin_metrics as mod

    calls = []
    body = response or {
        "status": "imported",
        "count": 1,
        "added": ["revenue/mrr"],
        "updated": [],
        "adopted": [],
        "deleted": [],
        "unreadable": [],
        "skipped": [],
    }

    def fake_post(path, **kwargs):
        calls.append((path, kwargs))
        return _Resp(200, body)

    monkeypatch.setattr(mod, "api_post", fake_post)
    monkeypatch.setattr(mod, "resolve_server_url", lambda: "https://agnes.example.com" if configured else None)
    monkeypatch.setattr(mod, "get_token", lambda: "tok" if configured else None)
    monkeypatch.setattr(mod, "metric_repo", lambda: (_ for _ in ()).throw(AssertionError("direct DB path used")))
    monkeypatch.setattr(mod, "require_local_state", lambda: None)
    root = _api_tree(tmp_path)
    result = CliRunner().invoke(admin_app, ["metrics", "import", str(root), *argv])
    return result, calls


def test_scope_server_uploads_the_directory_through_the_api(monkeypatch, tmp_path):
    result, calls = _api_run(
        monkeypatch, tmp_path, ["--scope", "server", "--dry-run", "--prune", "--source-ref", "fin"]
    )
    assert result.exit_code == 0, result.output
    path, kwargs = calls[0]
    assert path == "/api/admin/metrics/import"
    assert [f[1][0] for f in kwargs["files"]] == ["revenue/mrr.yml"]
    assert kwargs["data"] == {"mode": "directory", "dry_run": "true", "prune": "true", "source_ref": "fin"}
    out = _clean(result.output)
    assert "Would import 1 metric(s)" in out
    assert "top.yml" in result.stderr


def test_auto_scope_uses_the_api_when_a_server_and_token_are_configured(monkeypatch, tmp_path):
    result, calls = _api_run(monkeypatch, tmp_path, [])
    assert result.exit_code == 0, result.output
    assert len(calls) == 1


def test_scope_server_without_a_configured_server_fails_with_a_hint(monkeypatch, tmp_path):
    result, calls = _api_run(monkeypatch, tmp_path, ["--scope", "server"], configured=False)
    assert result.exit_code == 1
    assert calls == []
    assert "agnes auth login" in result.stderr


def test_an_api_refusal_exits_with_the_servers_reason(monkeypatch, tmp_path):
    import cli.commands.admin_metrics as mod

    result, _ = _api_run(monkeypatch, tmp_path, ["--scope", "server"])
    monkeypatch.setattr(mod, "api_post", lambda *a, **k: _Resp(400, {"detail": "refusing to prune: x"}))
    result = CliRunner().invoke(
        admin_app, ["metrics", "import", str(tmp_path / "metrics"), "--scope", "server", "--prune"]
    )
    assert result.exit_code == 1
    assert "refusing to prune: x" in result.stderr


def test_prune_against_a_single_file_is_refused_before_anything_is_sent(monkeypatch, tmp_path):
    _, calls = _api_run(monkeypatch, tmp_path, ["--scope", "server"])
    calls.clear()
    single = tmp_path / "metrics" / "revenue" / "mrr.yml"
    result = CliRunner().invoke(admin_app, ["metrics", "import", str(single), "--scope", "server", "--prune"])
    assert result.exit_code == 1
    assert "single file" in result.stderr
    assert calls == []


def test_an_unknown_scope_is_rejected(monkeypatch, tmp_path):
    result, _ = _api_run(monkeypatch, tmp_path, ["--scope", "everywhere"])
    assert result.exit_code == 2


def test_remote_import_with_nothing_eligible_lists_the_skipped_files_without_a_request(monkeypatch, tmp_path):
    result, calls = _api_run(monkeypatch, tmp_path, ["--scope", "server"])
    calls.clear()
    (tmp_path / "metrics" / "revenue" / "mrr.yml").unlink()
    result = CliRunner().invoke(admin_app, ["metrics", "import", str(tmp_path / "metrics"), "--scope", "server"])
    assert result.exit_code == 0, result.output
    assert calls == []
    assert "Imported 0 metric(s)" in _clean(result.output)
    assert "top.yml" in result.stderr


def test_remote_prune_with_nothing_eligible_is_refused_before_anything_is_sent(monkeypatch, tmp_path):
    result, calls = _api_run(monkeypatch, tmp_path, ["--scope", "server"])
    calls.clear()
    (tmp_path / "metrics" / "revenue" / "mrr.yml").unlink()
    result = CliRunner().invoke(
        admin_app, ["metrics", "import", str(tmp_path / "metrics"), "--scope", "server", "--prune"]
    )
    assert result.exit_code == 1
    assert calls == []
    assert "refusing to prune" in result.stderr


def _make_unreadable(monkeypatch, name):
    from pathlib import Path as _P

    real = _P.read_bytes

    def read_bytes(self):
        if self.name == name:
            raise PermissionError(f"{self} is not readable")
        return real(self)

    monkeypatch.setattr(_P, "read_bytes", read_bytes)


def test_remote_import_reports_an_unreadable_file_and_sends_the_rest(monkeypatch, tmp_path):
    result, calls = _api_run(monkeypatch, tmp_path, ["--scope", "server"])
    calls.clear()
    (tmp_path / "metrics" / "revenue" / "arr.yml").write_text("name: arr\nsql: SELECT 1\n")
    _make_unreadable(monkeypatch, "arr.yml")
    result = CliRunner().invoke(admin_app, ["metrics", "import", str(tmp_path / "metrics"), "--scope", "server"])
    assert result.exit_code == 0, result.output
    assert [f[1][0] for f in calls[0][1]["files"]] == ["revenue/mrr.yml"]
    assert "arr.yml" in result.stderr


def test_remote_prune_refuses_when_a_file_cannot_be_read(monkeypatch, tmp_path):
    result, calls = _api_run(monkeypatch, tmp_path, ["--scope", "server"])
    calls.clear()
    (tmp_path / "metrics" / "revenue" / "arr.yml").write_text("name: arr\nsql: SELECT 1\n")
    _make_unreadable(monkeypatch, "arr.yml")
    result = CliRunner().invoke(
        admin_app, ["metrics", "import", str(tmp_path / "metrics"), "--scope", "server", "--prune"]
    )
    assert result.exit_code == 1
    assert calls == []
    assert "refusing to prune" in result.stderr and "arr.yml" in result.stderr
