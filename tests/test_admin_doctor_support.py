"""Tests for GET /api/admin/doctor/support — the support-bundle doctor.

The endpoint feeds `agnes doctor`'s server section: one structured, redacted
snapshot an operator can attach to a support ticket. The tests pin the three
things the feature exists for:

- admin-only (the payload enumerates security posture — build fingerprints,
  secret presence, schema state);
- **redacted** — secret *values* must never appear anywhere in the body,
  only presence booleans;
- degradations are loud — `retrieval.mode == "lexical_only"` carries a
  non-ok verdict instead of hiding in a field nobody reads (#898), and the
  support mirror's own configuration is reported rather than being the one
  thing a support bundle structurally could not show (#2666).

Design: docs/superpowers/specs/2026-08-23-support-bundle-doctor-design.md.
"""

from unittest.mock import patch


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _run(client, token):
    resp = client.get("/api/admin/doctor/support", headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestSupportDoctorAuth:
    def test_unauthenticated_is_rejected(self, seeded_app):
        resp = seeded_app["client"].get("/api/admin/doctor/support")
        assert resp.status_code == 401

    def test_non_admin_is_rejected(self, seeded_app):
        resp = seeded_app["client"].get("/api/admin/doctor/support", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403

    def test_admin_can_run(self, seeded_app):
        report = _run(seeded_app["client"], seeded_app["admin_token"])
        assert "generated_at" in report


class TestSupportDoctorShape:
    def test_all_sections_present(self, seeded_app):
        report = _run(seeded_app["client"], seeded_app["admin_token"])
        for key in (
            "build",
            "schema",
            "retrieval",
            "sync",
            "disk",
            "process",
            "support_mirror",
            "kai_sandboxes",
            "secrets",
        ):
            assert key in report, f"section {key!r} missing: {sorted(report)}"

    def test_build_section_carries_version_fields(self, seeded_app):
        build = _run(seeded_app["client"], seeded_app["admin_token"])["build"]
        for key in ("version", "channel", "image_tag", "commit_sha", "deployed_at"):
            assert key in build

    def test_disk_section_reports_data_dir_usage(self, seeded_app):
        disk = _run(seeded_app["client"], seeded_app["admin_token"])["disk"]
        assert disk["total_bytes"] > 0
        assert disk["free_bytes"] >= 0
        assert "data_dir" in disk

    def test_disk_system_db_honors_state_dir_override(self, tmp_path, monkeypatch):
        # STATE_DIR relocates system.duckdb out of ${DATA_DIR}/state
        # (src.db._get_state_dir); the disk section must size the file where
        # get_system_db() actually keeps it, not the default nested path.
        from app.services.support_bundle import _collect_disk

        data_dir = tmp_path / "data"
        data_dir.mkdir()
        state_dir = tmp_path / "relocated-state"
        state_dir.mkdir()
        (state_dir / "system.duckdb").write_bytes(b"x" * 1234)
        monkeypatch.setenv("DATA_DIR", str(data_dir))
        monkeypatch.setenv("STATE_DIR", str(state_dir))

        disk = _collect_disk()
        assert disk["system_db_bytes"] == 1234

    def test_process_section_names_backend_and_roles(self, seeded_app):
        proc = _run(seeded_app["client"], seeded_app["admin_token"])["process"]
        assert proc["state_backend"] in ("duckdb", "postgres")
        assert isinstance(proc["roles"], list) and proc["roles"]

    def test_crashing_collector_reports_itself(self, seeded_app):
        # One crashing resolver must degrade to an error entry, not a 500 —
        # the whole point of a doctor is answering while things are broken.
        with patch(
            "app.services.support_bundle._collect_disk",
            side_effect=RuntimeError("boom"),
        ):
            report = _run(seeded_app["client"], seeded_app["admin_token"])
        assert report["disk"]["status"] == "error"
        assert "boom" in report["disk"]["detail"]


class TestSupportDoctorRetrieval:
    def test_lexical_only_is_a_loud_warning(self, seeded_app):
        with patch("src.ingest.retrieval.retrieval_mode", return_value="lexical_only"):
            retrieval = _run(seeded_app["client"], seeded_app["admin_token"])["retrieval"]
        assert retrieval["mode"] == "lexical_only"
        assert retrieval["status"] == "warning"

    def test_hybrid_is_ok(self, seeded_app):
        with patch("src.ingest.retrieval.retrieval_mode", return_value="hybrid"):
            retrieval = _run(seeded_app["client"], seeded_app["admin_token"])["retrieval"]
        assert retrieval["mode"] == "hybrid"
        assert retrieval["status"] == "ok"


class TestSupportDoctorSync:
    def test_rollup_groups_by_source_and_carries_last_errors(self, seeded_app):
        from src.repositories import sync_state_repo, table_registry_repo

        registry = table_registry_repo()
        registry.register(id="orders", name="orders", source_type="keboola")
        registry.register(id="events", name="events", source_type="keboola")
        registry.register(id="tickets", name="tickets", source_type="jira")

        state = sync_state_repo()
        state.update_sync("orders", rows=10, file_size_bytes=100, hash="h1")
        state.set_error("events", "extract exploded: connection reset")
        state.update_sync("tickets", rows=5, file_size_bytes=50, hash="h2")

        sync = _run(seeded_app["client"], seeded_app["admin_token"])["sync"]
        sources = sync["sources"]
        assert sources["keboola"]["tables"] == 2
        assert sources["keboola"]["errors"] == 1
        assert sources["jira"]["errors"] == 0
        failing = sources["keboola"]["last_errors"]
        assert failing and failing[0]["table_id"] == "events"
        assert "connection reset" in failing[0]["error"]

    def test_last_errors_is_a_capped_sample_in_registry_order(self, seeded_app):
        """`last_errors` is a SAMPLE capped at 5, in registry name order.

        Deliberately not "most recent": nothing records when a failure
        happened (`set_error` writes no timestamp and preserves `last_sync`
        as the last *success*), so a recency sort would order by last
        success while claiming failure recency. The contract is therefore
        a deterministic capped sample — and the `errors` COUNT must stay
        exact even when the detail list truncates.
        """
        from src.repositories import sync_state_repo, table_registry_repo

        registry = table_registry_repo()
        state = sync_state_repo()
        names = [f"fail_{i:02d}" for i in range(7)]
        for name in names:
            registry.register(id=name, name=name, source_type="databricks")
            state.set_error(name, f"boom in {name}")

        sync = _run(seeded_app["client"], seeded_app["admin_token"])["sync"]
        agg = sync["sources"]["databricks"]
        assert agg["errors"] == 7
        assert [e["table_id"] for e in agg["last_errors"]] == names[:5]

    def test_sync_state_is_keyed_by_name_not_id(self, seeded_app):
        """`sync_state.table_id` mirrors `table_registry.name`, never `id`.

        The convention is documented at `app/api/sync.py`'s manifest builder
        and `app/api/admin.py`'s registry join, and every writer obeys it
        (`_meta.table_name` → `update_sync`/`set_error`). Nothing enforces
        disjoint id/name namespaces, though: a PUT-rename leaves `id` fixed
        while `name` moves, so one table's `id` can equal another's `name`.
        An id-keyed lookup then returns a truthy but WRONG row and silently
        reports one source's failure against a different source — the worst
        failure mode for an artifact whose whole job is to be trusted in a
        support ticket.
        """
        from src.repositories import sync_state_repo, table_registry_repo

        registry = table_registry_repo()
        # `collide` is the *id* of a bigquery table that never synced, and
        # also the *name* of a keboola table that failed.
        registry.register(id="collide", name="Renamed BQ Table", source_type="bigquery")
        registry.register(id="kbc_row", name="collide", source_type="keboola")
        sync_state_repo().set_error("collide", "keboola extract failed")

        sync = _run(seeded_app["client"], seeded_app["admin_token"])["sync"]
        assert sync["sources"]["keboola"]["errors"] == 1
        # The bigquery table must NOT inherit keboola's failure.
        assert sync["sources"]["bigquery"]["errors"] == 0
        assert sync["sources"]["bigquery"]["never_synced"] == 1
        assert sync["sources"]["bigquery"]["last_errors"] == []

    def test_registered_but_never_synced_table_still_counts(self, seeded_app):
        from src.repositories import table_registry_repo

        table_registry_repo().register(id="fresh", name="fresh", source_type="bigquery")
        sync = _run(seeded_app["client"], seeded_app["admin_token"])["sync"]
        assert sync["sources"]["bigquery"]["tables"] == 1
        assert sync["sources"]["bigquery"]["never_synced"] == 1


class TestSupportDoctorRedaction:
    SENTINEL = "sk-SENTINEL-NEVER-IN-OUTPUT-1234567890"

    def test_secret_values_never_appear_in_body(self, seeded_app, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", self.SENTINEL)
        resp = seeded_app["client"].get("/api/admin/doctor/support", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert self.SENTINEL not in resp.text

    def test_upstream_error_text_cannot_smuggle_a_password_out(self, seeded_app):
        """The one field here that is not ours: a driver's own error string.

        An upstream failure routinely quotes the connection URL with the
        password in the userinfo position. The CLI scrubs the bundle it
        writes, but the endpoint must not hand a credential to any consumer
        — a later admin UI panel would not know to scrub.
        """
        from src.repositories import sync_state_repo, table_registry_repo

        table_registry_repo().register(id="leaky", name="leaky", source_type="keboola")
        sync_state_repo().set_error("leaky", "could not connect: postgres://agnes:s3cr3tpw@10.0.0.1:5432/db")

        resp = seeded_app["client"].get("/api/admin/doctor/support", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "s3cr3tpw" not in resp.text
        # The rest of the message survives — it is the diagnostic value.
        assert "10.0.0.1:5432" in resp.text

    def test_a_crashing_collector_cannot_leak_a_credential_either(self, seeded_app):
        """The containment path is a credential route, not just an error path.

        Every collector's exception funnels through one wrapper, and
        ``_collect_schema`` reaches the PG engine — whose driver exceptions
        are known to quote the connection URL. Scrubbing only the one field
        with a reproducing test would leave the generic path open, including
        for collectors added later.
        """
        boom = RuntimeError("could not connect: postgres://agnes:s3cr3tpw@10.0.0.1:5432/db")
        with patch("app.services.support_bundle._collect_schema", side_effect=boom):
            resp = seeded_app["client"].get("/api/admin/doctor/support", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "s3cr3tpw" not in resp.text
        assert resp.json()["schema"]["status"] == "error"

    def test_secrets_section_reports_presence_only(self, seeded_app, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", self.SENTINEL)
        monkeypatch.delenv("SENDGRID_API_KEY", raising=False)
        secrets = _run(seeded_app["client"], seeded_app["admin_token"])["secrets"]
        assert secrets["OPENAI_API_KEY"] is True
        assert secrets["SENDGRID_API_KEY"] is False
        for value in secrets.values():
            assert isinstance(value, bool)


class TestSupportMirrorSection:
    """The section that did not exist while the thing it reports was broken.

    On the instance in #2655 an operator ran `agnes doctor` and attached a
    bundle in which every section was green and none of them was about the
    mirror. `secrets` alone cannot answer it: it reads `os.environ` only, so
    it misses values configured under `support:` in `instance.yaml`, and its
    booleans call a secret under the length floor present while the sender
    treats it as unset.
    """

    URL = "https://intake.example.com/x1"
    SECRET = "s" * 40

    @staticmethod
    def _clean(monkeypatch):
        for name in (
            "AGNES_SUPPORT_INTAKE_URL",
            "AGNES_SUPPORT_INTAKE_SECRET",
            "AGNES_SUPPORT_PUSH_SECRET",
            "AGNES_SUPPORT_CUTOVER_AT",
        ):
            monkeypatch.delenv(name, raising=False)

    def _section(self, seeded_app):
        return _run(seeded_app["client"], seeded_app["admin_token"])["support_mirror"]

    def test_nothing_configured_reads_as_untouched(self, seeded_app, monkeypatch):
        self._clean(monkeypatch)
        section = self._section(seeded_app)
        assert section["status"] == "info"
        assert section["inbound_configured"] is False

    def test_fully_configured_reports_an_empty_gap(self, seeded_app, monkeypatch):
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", self.URL)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", self.SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        section = self._section(seeded_app)
        assert section["status"] == "ok"
        assert section["outbound_gap"] == []

    def test_a_half_configured_mirror_names_what_is_missing(self, seeded_app, monkeypatch):
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", self.URL)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", self.SECRET)
        section = self._section(seeded_app)
        assert section["status"] == "warning"
        assert [item["variable"] for item in section["outbound_gap"]] == ["AGNES_SUPPORT_CUTOVER_AT"]
        assert section["outbound_gap"][0]["why"]

    def test_a_short_secret_is_present_in_secrets_and_still_named_in_the_gap(self, seeded_app, monkeypatch):
        """Presence AND shape — the state a boolean alone cannot express.

        `secrets` says the variable is set, because it is; the gap says the
        sender refuses it, because it does. Either half on its own sends the
        operator to the wrong place.
        """
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", self.URL)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "short")
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        report = _run(seeded_app["client"], seeded_app["admin_token"])
        assert report["secrets"]["AGNES_SUPPORT_INTAKE_SECRET"] is True
        gap = report["support_mirror"]["outbound_gap"]
        assert [item["variable"] for item in gap] == ["AGNES_SUPPORT_INTAKE_SECRET"]

    def test_an_http_url_is_named_in_the_gap(self, seeded_app, monkeypatch):
        """The bundle an operator attaches must show a scheme typo too."""
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "http://intake.example.com/x1")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", self.SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        section = self._section(seeded_app)
        assert section["status"] == "warning"
        assert [item["variable"] for item in section["outbound_gap"]] == ["AGNES_SUPPORT_INTAKE_URL"]

    def test_the_two_support_secrets_are_reported_by_presence(self, seeded_app, monkeypatch):
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", self.SECRET)
        report = _run(seeded_app["client"], seeded_app["admin_token"])
        assert report["secrets"]["AGNES_SUPPORT_PUSH_SECRET"] is True
        assert report["secrets"]["AGNES_SUPPORT_INTAKE_SECRET"] is False
        assert report["support_mirror"]["inbound_configured"] is True

    def test_a_vault_held_secret_is_present_and_its_source_is_named(self, seeded_app, monkeypatch):
        """env > vault: a secret only the vault holds must not read as absent
        in `secrets`, and `secret_sources` says where each one comes from."""
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from src.repositories import system_secrets_repo

        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            system_secrets_repo().upsert("support/push_secret", self.SECRET)
            report = _run(seeded_app["client"], seeded_app["admin_token"])
        finally:
            system_secrets_repo().delete("support/push_secret")
            _reset_ephemeral_key_for_tests()
        assert self.SECRET not in str(report)
        assert report["secrets"]["AGNES_SUPPORT_PUSH_SECRET"] is True
        assert report["secrets"]["AGNES_SUPPORT_INTAKE_SECRET"] is False
        assert report["support_mirror"]["secret_sources"] == {
            "AGNES_SUPPORT_INTAKE_SECRET": "unset",
            "AGNES_SUPPORT_PUSH_SECRET": "vault",
        }
        assert report["support_mirror"]["inbound_configured"] is True

    def test_an_undecryptable_vault_row_reads_vault_as_the_admin_card_does(self, seeded_app, monkeypatch):
        """After a vault-key change the row still exists but will not decrypt.
        The admin card calls it an unusable vault row; the bundle (and so
        `agnes doctor`) must name the same source, not `unset`, while still
        not counting it as present."""
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from src.repositories import system_secrets_repo

        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            system_secrets_repo().upsert("support/push_secret", self.SECRET)
            monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
            _reset_ephemeral_key_for_tests()
            report = _run(seeded_app["client"], seeded_app["admin_token"])
            card = seeded_app["client"].get(
                "/api/admin/support-secrets",
                headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            )
        finally:
            system_secrets_repo().delete("support/push_secret")
            _reset_ephemeral_key_for_tests()
        assert report["secrets"]["AGNES_SUPPORT_PUSH_SECRET"] is False
        assert report["support_mirror"]["secret_sources"]["AGNES_SUPPORT_PUSH_SECRET"] == "vault"
        card_row = {row["name"]: row for row in card.json()["secrets"]}["AGNES_SUPPORT_PUSH_SECRET"]
        assert (card_row["source"], card_row["usable"]) == ("vault", False)

    def test_a_vault_held_slack_token_is_present_too(self, seeded_app, monkeypatch):
        """The Slack tokens are read from the vault: a token only the vault
        holds is not absent, and one only the environment holds is."""
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from src.repositories import system_secrets_repo

        monkeypatch.setenv("SLACK_APP_TOKEN", "xapp-" + "e" * 30)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            system_secrets_repo().delete("SLACK_APP_TOKEN")
            system_secrets_repo().upsert("SLACK_BOT_TOKEN", "xoxb-" + "t" * 30)
            report = _run(seeded_app["client"], seeded_app["admin_token"])
        finally:
            _reset_ephemeral_key_for_tests()
        assert report["secrets"]["SLACK_BOT_TOKEN"] is True
        assert report["secrets"]["SLACK_APP_TOKEN"] is False
        assert "xoxb-" + "t" * 30 not in str(report)

    def test_an_undecryptable_vault_row_is_not_present(self, seeded_app, monkeypatch):
        """After an AGNES_VAULT_KEY change the row still exists, but its
        reader gets None, so the bundle must not call it present."""
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from src.repositories import system_secrets_repo

        monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            system_secrets_repo().upsert("SLACK_BOT_TOKEN", "xoxb-" + "t" * 30)
            monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
            _reset_ephemeral_key_for_tests()
            report = _run(seeded_app["client"], seeded_app["admin_token"])
        finally:
            system_secrets_repo().delete("SLACK_BOT_TOKEN")
            _reset_ephemeral_key_for_tests()
        assert report["secrets"]["SLACK_BOT_TOKEN"] is False

    def test_a_vault_row_for_an_env_only_name_is_not_present(self, seeded_app, monkeypatch):
        """SMTP_PASSWORD is read from the environment only, so a vault row of
        that name is nothing its reader would use and must not read present."""
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from src.repositories import system_secrets_repo

        monkeypatch.delenv("SMTP_PASSWORD", raising=False)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            system_secrets_repo().upsert("SMTP_PASSWORD", "p" * 40)
            report = _run(seeded_app["client"], seeded_app["admin_token"])
        finally:
            system_secrets_repo().delete("SMTP_PASSWORD")
            _reset_ephemeral_key_for_tests()
        assert report["secrets"]["SMTP_PASSWORD"] is False

    def test_a_support_row_under_the_variable_name_is_not_present(self, seeded_app, monkeypatch):
        """The support secrets live under ``support/<name>``; a row keyed by
        the variable name is not what the resolver reads."""
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests
        from src.repositories import system_secrets_repo

        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        try:
            system_secrets_repo().upsert("AGNES_SUPPORT_PUSH_SECRET", self.SECRET)
            report = _run(seeded_app["client"], seeded_app["admin_token"])
        finally:
            system_secrets_repo().delete("AGNES_SUPPORT_PUSH_SECRET")
            _reset_ephemeral_key_for_tests()
        assert report["secrets"]["AGNES_SUPPORT_PUSH_SECRET"] is False
        assert report["support_mirror"]["secret_sources"]["AGNES_SUPPORT_PUSH_SECRET"] == "unset"

    def test_the_bundle_and_the_deploy_gate_grade_the_same_instance_alike(self, seeded_app, monkeypatch):
        """One verdict, two surfaces. They had no shared owner before, and a
        bundle that said "fine" over a deploy gate that said "half-set" is
        the same class of disagreement this whole PR is about."""
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", self.URL)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", self.SECRET)
        section = self._section(seeded_app)
        doctor = (
            seeded_app["client"]
            .post("/api/admin/doctor/new-instance", headers=_auth(seeded_app["admin_token"]), json={})
            .json()
        )
        row = next(c for c in doctor["checks"] if c["name"] == "support-mirror")
        assert section["status"] == row["status"] == "warning"

    def test_no_support_secret_value_reaches_the_body(self, seeded_app, monkeypatch):
        """The redaction posture is the same one the rest of the bundle keeps
        — and this section carries prose, which is the shape that could leak
        one by accident."""
        sentinel = "AGNES-SUPPORT-SENTINEL-NEVER-IN-OUTPUT-1234567890"
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", sentinel)
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", sentinel)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", f"https://intake.example.com/{sentinel}")
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", sentinel)
        resp = seeded_app["client"].get("/api/admin/doctor/support", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert sentinel not in resp.text

    def test_a_crashing_collector_reports_itself_here_too(self, seeded_app):
        with patch("app.support_config.outbound_status", side_effect=RuntimeError("config exploded")):
            report = _run(seeded_app["client"], seeded_app["admin_token"])
        assert report["support_mirror"]["status"] == "error"
        assert "config exploded" in report["support_mirror"]["detail"]

    def test_a_degraded_mirror_is_loud_in_the_section_status_itself(self, seeded_app, monkeypatch):
        """A consumer scanning section statuses for a non-ok - the obvious
        way to write a health rollup, and what `retrieval` already invites -
        must not read a green bundle on a half-configured mirror (#898)."""
        self._clean(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", self.URL)
        report = _run(seeded_app["client"], seeded_app["admin_token"])
        assert report["support_mirror"]["status"] == "warning"
        assert report["support_mirror"]["status"] != "ok"


class TestKaiSandboxesSection:
    def _readyz(self, *, running, paused, max_total, api_key=True, stopped=None):
        import httpx

        return httpx.Response(
            200,
            json={
                "ready": True,
                "checks": {"api_key": api_key, "image": True, "network": True},
                "sandboxes": {
                    "running": running,
                    "paused": paused,
                    "max_total": max_total,
                    **({} if stopped is None else {"stopped": stopped}),
                },
            },
            request=httpx.Request("GET", "http://apps-runner:8600/e2b/readyz"),
        )

    def _section(self, seeded_app, response=None, error=None):
        with patch("httpx.get", return_value=response, side_effect=error) as get:
            section = _run(seeded_app["client"], seeded_app["admin_token"])["kai_sandboxes"]
        return section, get

    def test_without_a_gateway_key_nothing_is_probed(self, seeded_app, monkeypatch):
        monkeypatch.delenv("KAI_SANDBOX_GATEWAY_KEY", raising=False)
        section, get = self._section(seeded_app)
        assert section["status"] == "info"
        get.assert_not_called()

    def test_counts_below_the_cap_are_ok(self, seeded_app, monkeypatch):
        monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", "e2b_" + "a" * 40)
        section, get = self._section(seeded_app, self._readyz(running=2, paused=5, max_total=20))
        assert section == {"status": "ok", "running": 2, "paused": 5, "stopped": 0, "max_total": 20}
        assert get.call_args.args[0].endswith("/e2b/readyz")

    def test_a_host_at_its_cap_is_a_warning(self, seeded_app, monkeypatch):
        monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", "e2b_" + "a" * 40)
        section, _ = self._section(seeded_app, self._readyz(running=3, paused=17, max_total=20))
        assert section["status"] == "warning"
        assert (section["running"], section["paused"], section["max_total"]) == (3, 17, 20)

    def test_stopped_sandboxes_count_towards_the_cap(self, seeded_app, monkeypatch):
        monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", "e2b_" + "a" * 40)
        section, _ = self._section(seeded_app, self._readyz(running=2, paused=3, stopped=15, max_total=20))
        assert section["status"] == "warning"
        assert section["stopped"] == 15

    def test_a_disabled_cap_is_never_a_warning(self, seeded_app, monkeypatch):
        monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", "e2b_" + "a" * 40)
        section, _ = self._section(seeded_app, self._readyz(running=40, paused=90, max_total=0))
        assert section["status"] == "ok"

    def test_an_unreachable_sidecar_is_informational_not_an_error(self, seeded_app, monkeypatch):
        import httpx

        monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", "e2b_" + "a" * 40)
        section, _ = self._section(seeded_app, error=httpx.ConnectError("no route"))
        assert section["status"] == "info"
        assert "not reachable" in section["detail"]
