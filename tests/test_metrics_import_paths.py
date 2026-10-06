import pytest

YAML = b"name: mrr\ndisplay_name: MRR\nsql: SELECT 1\n"


@pytest.fixture
def admin(seeded_app):
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    return client, headers


def _upload(client, headers, files, **data):
    return client.post("/api/admin/metrics/import", files=files, data=data, headers=headers)


def _create_body(**extra):
    return {
        "id": "ops/uptime",
        "name": "uptime",
        "display_name": "Uptime",
        "category": "ops",
        "sql": "SELECT 1",
        **extra,
    }


class TestManualCreateOwnsItsSource:
    def test_a_request_carrying_source_is_refused(self, admin):
        client, headers = admin
        resp = client.post("/api/admin/metrics", json=_create_body(source="yaml_import"), headers=headers)
        assert resp.status_code == 422
        assert "source" in resp.text
        assert client.get("/api/metrics/ops/uptime", headers=headers).status_code == 404

    def test_a_created_metric_is_manual_and_survives_a_prune(self, admin, tmp_path):
        client, headers = admin
        assert client.post("/api/admin/metrics", json=_create_body(), headers=headers).json()["source"] == "manual"
        files = [("file", ("revenue/mrr.yml", YAML, "application/x-yaml"))]
        _upload(client, headers, files, mode="directory", source_ref="x")
        resp = _upload(
            client,
            headers,
            [("file", ("revenue/arr.yml", YAML.replace(b"mrr", b"arr"), "x"))],
            mode="directory",
            source_ref="x",
            prune=True,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deleted"] == ["revenue/mrr"]
        assert client.get("/api/metrics/ops/uptime", headers=headers).status_code == 200


class TestUploadAgreesWithTheCli:
    def test_category_falls_back_to_the_directory_in_the_filename(self, admin):
        client, headers = admin
        resp = _upload(client, headers, [("file", ("revenue/mrr.yml", YAML, "application/x-yaml"))])
        assert resp.status_code == 200, resp.text
        assert resp.json()["count"] == 1
        got = client.get("/api/metrics/revenue/mrr", headers=headers).json()
        assert got["category"] == "revenue"
        assert got["source"] == "web_upload"

    def test_category_in_the_file_wins_over_the_directory(self, admin):
        client, headers = admin
        body = b"name: mrr\ncategory: finance\nsql: SELECT 1\n"
        _upload(client, headers, [("file", ("revenue/mrr.yml", body, "x"))])
        assert client.get("/api/metrics/finance/mrr", headers=headers).status_code == 200

    def test_no_category_anywhere_is_refused_and_says_why(self, admin):
        client, headers = admin
        resp = _upload(client, headers, [("file", ("mrr.yml", YAML, "x"))])
        assert resp.status_code == 400
        assert "category" in resp.json()["detail"]

    def test_several_files_in_one_request(self, admin):
        client, headers = admin
        files = [
            ("file", ("revenue/mrr.yml", YAML, "x")),
            ("file", ("ops/uptime.yml", YAML.replace(b"mrr", b"uptime"), "x")),
        ]
        resp = _upload(client, headers, files)
        assert resp.json()["count"] == 2

    def test_dry_run_reports_and_writes_nothing(self, admin):
        client, headers = admin
        resp = _upload(client, headers, [("file", ("revenue/mrr.yml", YAML, "x"))], dry_run=True)
        body = resp.json()
        assert resp.status_code == 200
        assert body["status"] == "dry_run"
        assert body["added"] == ["revenue/mrr"]
        assert client.get("/api/metrics/revenue/mrr", headers=headers).status_code == 404

    def test_directory_mode_stamps_the_writer_the_cli_uses_and_the_label(self, admin):
        client, headers = admin
        _upload(client, headers, [("file", ("revenue/mrr.yml", YAML, "x"))], mode="directory", source_ref="fin")
        from src.repositories import metric_repo

        row = metric_repo().get("revenue/mrr")
        assert row["source"] == "yaml_import"
        assert row["source_ref"] == "fin"

    def test_prune_requires_directory_mode(self, admin):
        client, headers = admin
        resp = _upload(client, headers, [("file", ("revenue/mrr.yml", YAML, "x"))], prune=True)
        assert resp.status_code == 422

    def test_source_ref_requires_directory_mode(self, admin):
        client, headers = admin
        resp = _upload(client, headers, [("file", ("revenue/mrr.yml", YAML, "x"))], source_ref="fin")
        assert resp.status_code == 422

    def test_prune_dry_run_lists_deletions_and_keeps_them(self, admin):
        client, headers = admin
        both = [
            ("file", ("revenue/mrr.yml", YAML, "x")),
            ("file", ("revenue/arr.yml", YAML.replace(b"mrr", b"arr"), "x")),
        ]
        _upload(client, headers, both, mode="directory")
        resp = _upload(client, headers, both[:1], mode="directory", prune=True, dry_run=True)
        assert resp.json()["deleted"] == ["revenue/arr"]
        assert client.get("/api/metrics/revenue/arr", headers=headers).status_code == 200

    def test_prune_refuses_when_a_file_is_unreadable(self, admin):
        client, headers = admin
        _upload(client, headers, [("file", ("revenue/mrr.yml", YAML, "x"))], mode="directory")
        files = [("file", ("revenue/mrr.yml", YAML, "x")), ("file", ("revenue/bad.yml", b"name: [", "x"))]
        resp = _upload(client, headers, files, mode="directory", prune=True)
        assert resp.status_code == 400
        assert "refusing to prune" in resp.json()["detail"]

    def test_prune_refuses_when_a_list_entry_has_no_name(self, admin):
        client, headers = admin
        _upload(client, headers, [("file", ("revenue/mrr.yml", YAML, "x"))], mode="directory")
        mixed = b"- name: mrr\n  sql: SELECT 1\n- sql: SELECT 2\n"
        resp = _upload(client, headers, [("file", ("revenue/all.yml", mixed, "x"))], mode="directory")
        assert resp.status_code == 200
        assert resp.json()["unreadable"] == ["revenue/all.yml"]
        assert resp.json()["count"] == 1
        resp = _upload(client, headers, [("file", ("revenue/all.yml", mixed, "x"))], mode="directory", prune=True)
        assert resp.status_code == 400
        assert "refusing to prune" in resp.json()["detail"]

    def test_a_traversal_segment_never_becomes_a_category(self, admin):
        client, headers = admin
        files = [("file", ("revenue/mrr.yml", YAML, "x")), ("file", ("../evil.yml", YAML, "x"))]
        resp = _upload(client, headers, files, mode="directory")
        body = resp.json()
        assert body["added"] == ["revenue/mrr"]
        assert body["skipped"] == ["../evil.yml"]
        resp = _upload(client, headers, [("file", ("../evil.yml", YAML, "x"))])
        assert resp.status_code == 400
        assert client.get("/api/metrics/../mrr", headers=headers).status_code in (404, 400)

    def test_prune_deletions_are_audited(self, admin):
        client, headers = admin
        both = [
            ("file", ("revenue/mrr.yml", YAML, "x")),
            ("file", ("revenue/arr.yml", YAML.replace(b"mrr", b"arr"), "x")),
        ]
        _upload(client, headers, both, mode="directory")
        _upload(client, headers, both[:1], mode="directory", prune=True)
        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action="metrics.prune")
        assert [r["resource"] for r in rows] == ["metric:revenue/arr"]

    def test_files_the_glob_would_skip_are_reported(self, admin):
        client, headers = admin
        files = [
            ("file", ("revenue/mrr.yml", YAML, "x")),
            ("file", ("metrics.yml", YAML, "x")),
            ("file", ("revenue/nested/deep.yml", YAML, "x")),
        ]
        resp = _upload(client, headers, files, mode="directory")
        body = resp.json()
        assert body["count"] == 1
        assert sorted(body["skipped"]) == ["metrics.yml", "revenue/nested/deep.yml"]


class TestCliThroughTheRealEndpoint:
    def test_directory_round_trip_with_prune(self, admin, monkeypatch, tmp_path):
        import cli.commands.admin_metrics as mod
        from cli.commands.admin import admin_app
        from tests._cli import CliRunner

        client, headers = admin
        monkeypatch.setattr(mod, "resolve_server_url", lambda: "https://agnes.example.com")
        monkeypatch.setattr(mod, "get_token", lambda: "tok")
        monkeypatch.setattr(
            mod,
            "api_post",
            lambda path, files, data, timeout: client.post(path, files=files, data=data, headers=headers),
        )
        root = tmp_path / "export"
        (root / "revenue").mkdir(parents=True)
        (root / "revenue" / "mrr.yml").write_text("name: mrr\nsql: SELECT 1\n")
        (root / "revenue" / "arr.yml").write_text("name: arr\nsql: SELECT 1\n")
        (root / "notes.yml").write_text("name: stray\n")

        first = CliRunner().invoke(admin_app, ["metrics", "import", str(root), "--scope", "server"])
        assert first.exit_code == 0, first.output
        assert "added   2" in first.stdout
        assert "notes.yml" in first.stderr

        (root / "revenue" / "arr.yml").unlink()
        dry = CliRunner().invoke(
            admin_app, ["metrics", "import", str(root), "--scope", "server", "--prune", "--dry-run"]
        )
        assert "would delete revenue/arr" in dry.stdout
        assert client.get("/api/metrics/revenue/arr", headers=headers).status_code == 200

        real = CliRunner().invoke(admin_app, ["metrics", "import", str(root), "--scope", "server", "--prune"])
        assert "deleted revenue/arr" in real.stdout
        assert client.get("/api/metrics/revenue/arr", headers=headers).status_code == 404
