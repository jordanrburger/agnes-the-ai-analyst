"""Tests for the /admin/server-config UI page and its companion API.

Covers:
- Auth gate on both the HTML page and GET/POST /api/admin/server-config.
- The page-shell markers the JS hangs off (so we don't break the contract
  by renaming an ID/data-attribute without updating the script).
- GET response shape: editable_sections + per-section dict + secrets
  redacted.
- POST request shape: section patch validates, danger-zone gate enforced,
  unknown sections rejected.
- Audit log entry: written on every save with sanitized diff (secret
  fields masked, non-secret diff present).
- instance.yaml write happens at DATA_DIR/state/instance.yaml.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


# --- HTML page ----------------------------------------------------------------


class TestServerConfigPageAuth:
    def test_non_admin_cannot_load_page(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        c.cookies.set("access_token", token)
        try:
            resp = c.get(
                "/admin/server-config",
                headers={"Accept": "text/html"},
                follow_redirects=False,
            )
        finally:
            c.cookies.clear()
        # require_role(Role.ADMIN) → 403 for non-admins.
        assert resp.status_code in (302, 401, 403), resp.text

    def test_unauthenticated_redirects(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get(
            "/admin/server-config",
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )
        assert resp.status_code in (302, 303, 401, 403), resp.text


class TestServerConfigPageRendersSections:
    """The page is shell-only — sections are rendered client-side from the
    GET response. The static HTML still ships every section's title in
    SECTION_META so the JS can label them; verify the labels are present."""

    def test_page_includes_all_section_titles(self, seeded_app):
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        try:
            resp = c.get("/admin/server-config/classic")
        finally:
            c.cookies.clear()
        assert resp.status_code == 200
        body = resp.text
        # The seven editable sections appear in the JS SECTION_META map.
        for section in (
            "instance",
            "data_source",
            "email",
            "telegram",
            "theme",
            "server",
            "auth",
        ):
            assert f"{section}:" in body, f"section meta missing: {section}"

    def test_page_marks_danger_sections_in_js(self, seeded_app):
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        try:
            resp = c.get("/admin/server-config/classic")
        finally:
            c.cookies.clear()
        body = resp.text
        # auth + server are flagged danger client-side too.
        assert 'DANGER_SECTIONS = new Set(["auth", "server"])' in body


# --- GET /api/admin/server-config --------------------------------------------


class TestGetServerConfigAPI:
    def test_get_requires_auth(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/api/admin/server-config")
        assert resp.status_code == 401

    def test_get_requires_admin(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        assert resp.status_code == 403

    def test_get_returns_section_envelope(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        assert resp.status_code == 200
        data = resp.json()
        assert "sections" in data
        assert "editable_sections" in data
        assert "danger_sections" in data
        assert isinstance(data["sections"], dict)
        # Every editable section is surfaced (empty dict when unset) so the
        # UI can render headers without hitting "section missing" branches.
        for section in data["editable_sections"]:
            assert section in data["sections"]
        # Danger zone is the documented subset.
        assert set(data["danger_sections"]) == {"auth", "server"}

    def test_get_redacts_secret_fields(self, seeded_app, monkeypatch, tmp_path):
        """Pre-populate instance.yaml with a secret; GET must not leak it."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            yaml.dump(
                {
                    "instance": {"name": "Acme Analyst"},
                    "email": {"smtp_host": "smtp.example.com", "smtp_password": "supersecret"},
                    "auth": {"google_client_secret": "oauth-secret-value", "allowed_domain": "example.com"},
                    "telegram": {"bot_token": "telegram-token-value"},
                }
            )
        )
        # Bust the in-process cache so the next GET re-reads the file.
        import app.instance_config as ic

        ic._instance_config = None

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        assert resp.status_code == 200
        data = resp.json()
        body = json.dumps(data)
        # Cleartext values for any secret-looking key must NOT appear.
        for leak in ("supersecret", "oauth-secret-value", "telegram-token-value"):
            assert leak not in body, f"redaction failed: '{leak}' leaked in {body}"
        # Non-secret fields pass through.
        assert data["sections"]["instance"]["name"] == "Acme Analyst"
        assert data["sections"]["email"]["smtp_host"] == "smtp.example.com"
        assert data["sections"]["auth"]["allowed_domain"] == "example.com"

    def test_get_does_not_mask_the_chat_token_budget(self, seeded_app, monkeypatch, tmp_path):
        """`chat.max_session_tokens` matches the "token" redactor substring by
        naming coincidence. Masked, GET hands the panel `***` for a
        `type=number` input, the browser shows it empty, and the next "Save
        section" posts `null` — silently resetting the operator's budget to
        the default. The registry declares it numeric, and a number is never
        a credential, so the value must pass through verbatim — alongside the
        spend cap, which the same card must show as a float field."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            yaml.dump({"chat": {"max_session_tokens": 123456, "daily_anthropic_spend_usd": 100.0}})
        )
        import app.instance_config as ic

        ic._instance_config = None

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        assert resp.status_code == 200
        data = resp.json()
        assert data["sections"]["chat"]["max_session_tokens"] == 123456
        assert data["sections"]["chat"]["daily_anthropic_spend_usd"] == 100.0
        known = data["known_fields"]["chat"]
        assert known["max_session_tokens"]["kind"] == "int"
        assert known["daily_anthropic_spend_usd"]["kind"] == "float"
        assert known["rate_messages_per_hour"]["kind"] == "int"

    def test_get_redacts_the_snowflake_credential_env_NAMES(self, seeded_app, monkeypatch, tmp_path):
        """`token_env` / `private_key_env` hold env-var NAMES, not values, but
        `_is_secret_key` matches them on "token"/"private" and `_redact` masks
        them anyway — the key signals it points at a credential.

        That is deliberate, and it is also why the /admin/data-sources
        Snowflake wizard must not take a credential's storage name from this
        read: doing so made it PUT the password to
        `/api/admin/datasource-secrets/***`, so a second pass through the
        wizard could never store or rotate one. Pinned here because the
        wizard's shape guard becomes removable the day this stops masking."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            yaml.dump(
                {
                    "data_source": {
                        "snowflake": {
                            "account": "acme-xy12345",
                            "user": "AGNES",
                            "token_env": "SNOWFLAKE_PASSWORD",
                            "private_key_env": "SNOWFLAKE_PRIVATE_KEY",
                            "private_key_passphrase_env": "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
                        }
                    }
                }
            )
        )
        import app.instance_config as ic

        ic._instance_config = None

        c = seeded_app["client"]
        resp = c.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        sf = resp.json()["sections"]["data_source"]["snowflake"]
        assert sf["token_env"] == "***"
        assert sf["private_key_env"] == "***"
        assert sf["private_key_passphrase_env"] == "***"
        # Non-secret siblings still come through, so the wizard can prefill.
        assert sf["account"] == "acme-xy12345"
        assert sf["user"] == "AGNES"


# --- POST /api/admin/server-config -------------------------------------------


class TestPostServerConfigAPI:
    def test_post_requires_auth(self, seeded_app):
        c = seeded_app["client"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "X"}}},
        )
        assert resp.status_code == 401

    def test_post_requires_admin(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "X"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 403

    def test_post_empty_sections_returns_422(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {}},
            headers=_auth(token),
        )
        assert resp.status_code == 422

    @pytest.mark.parametrize(
        "sections,status,detail",
        [
            pytest.param({"thmee": {"primary": "#000"}}, 400, "thmee", id="unknown_section"),
            pytest.param({"jira": {"anything": "value"}}, 422, "unknown jira key", id="jira_unknown_keys"),
            pytest.param(
                {"auth": {"allowed_domain": "evil.example.com"}},
                400,
                "confirm_danger",
                id="danger_section_without_confirmation",
            ),
            pytest.param(
                {"server": {"public_url": "https://data.acme.com"}},
                400,
                "confirm_danger",
                id="server_section_without_confirmation",
            ),
        ],
    )
    def test_post_is_refused(self, seeded_app, sections, status, detail):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": sections},
            headers=_auth(token),
        )
        assert resp.status_code == status
        assert detail in resp.json()["detail"]

    def test_post_danger_section_with_confirmation_accepted(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {"auth": {"allowed_domain": "example.com"}},
                "confirm_danger": True,
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["status"] == "ok"
        assert data["restart_required"] is True
        assert "auth" in data["sections_updated"]

    def test_post_writes_instance_yaml(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "New Name", "subtitle": "Sub"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        written = tmp_path / "state" / "instance.yaml"
        assert written.exists(), "instance.yaml should be written to DATA_DIR/state/"
        loaded = yaml.safe_load(written.read_text())
        assert loaded["instance"]["name"] == "New Name"
        assert loaded["instance"]["subtitle"] == "Sub"

    def test_post_deep_merges_existing_sections(self, seeded_app, tmp_path, monkeypatch):
        """Saving one section must not wipe other sections that already
        exist in the file. This is the regression that made us pick
        deep-merge over wholesale replace."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            yaml.dump(
                {
                    "instance": {"name": "Original", "subtitle": "Keep me"},
                    "email": {"smtp_host": "smtp.example.com", "smtp_port": 587},
                }
            )
        )

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        # Patch ONLY instance.name — subtitle and the entire email section
        # must survive.
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Renamed"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200

        loaded = yaml.safe_load((state / "instance.yaml").read_text())
        assert loaded["instance"]["name"] == "Renamed"
        assert loaded["instance"]["subtitle"] == "Keep me"
        assert loaded["email"]["smtp_host"] == "smtp.example.com"
        assert loaded["email"]["smtp_port"] == 587

    def test_post_section_must_be_object(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        # Pydantic accepts the request but our handler also validates the
        # inner type — sending a string for a section value is a 422.
        resp = c.post(
            "/api/admin/server-config",
            # Use a list — Pydantic Dict[str, Dict[str, Any]] coerces some
            # types but a non-mapping fails validation outright.
            json={"sections": {"instance": "not a dict"}},
            headers=_auth(token),
        )
        # Either 422 (Pydantic validation) or 422-equivalent — both valid.
        assert resp.status_code in (400, 422)

    def test_corrupt_overlay_refused_with_500_not_silently_overwritten(self, seeded_app, tmp_path, monkeypatch):
        """A malformed overlay used to be silently replaced — that masked
        disk corruption / partial writes / hand-edits and dropped every
        previously-saved section on the next save. The endpoint must now
        refuse with 500 so the operator can investigate."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        # Plant a deliberately broken YAML — unclosed brace + tab indent —
        # so PyYAML raises rather than yielding a dict.
        overlay_path = state / "instance.yaml"
        overlay_path.write_text("instance: {name: 'good'\nauth:\n\tallowed_domain: bad")

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "New Name"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 500, resp.text
        assert "corrupt overlay" in resp.json()["detail"]
        # Critical: the corrupt file is NOT replaced. Operator gets a chance
        # to back it up.
        assert overlay_path.read_text().startswith("instance: {name: 'good'")

    def test_round_tripped_redacted_secret_does_not_corrupt_overlay(self, seeded_app, tmp_path, monkeypatch):
        """Regression: GET redacts secret-keyed children in nested objects to
        ``"***"`` so the form never displays cleartext. The data_source
        section renders as a JSON textarea, so a no-op save would otherwise
        send the masked JSON back verbatim. Without scrub, the deep-merge
        would persist ``token_env: "***"`` on top of the real
        ``"KEBOOLA_STORAGE_TOKEN"``, silently breaking the next sync. The
        server-side scrub must drop the sentinel so the overlay value
        survives a round-trip."""
        import yaml as _yaml

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        # Plant a real overlay with the actual env-var name in token_env.
        (state / "instance.yaml").write_text(
            _yaml.dump(
                {
                    "data_source": {
                        "type": "keboola",
                        "keboola": {
                            "stack_url": "https://connection.keboola.com",
                            "token_env": "KEBOOLA_STORAGE_TOKEN",
                        },
                    },
                }
            )
        )
        # Bust the in-process cache so the next read sees the planted overlay.
        import app.instance_config as ic

        ic._instance_config = None

        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        # Simulate a UI round-trip: send back the redacted payload verbatim.
        # The sentinel matches the string `_mask` produces.
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {
                    "data_source": {
                        "keboola": {
                            "stack_url": "https://connection.keboola.com",
                            "token_env": "***",  # redaction sentinel — must not persist
                        }
                    }
                }
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        # Real env-var name must survive on disk.
        overlay = _yaml.safe_load((state / "instance.yaml").read_text())
        assert overlay["data_source"]["keboola"]["token_env"] == "KEBOOLA_STORAGE_TOKEN", (
            f"overlay corrupted by round-tripped sentinel: {overlay}"
        )

    @pytest.mark.parametrize(
        "private_url",
        [
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1:8080/",
            "http://10.0.0.1/",
            "http://localhost/",
        ],
    )
    def test_post_rejects_private_url_in_keboola_stack_url(self, seeded_app, tmp_path, monkeypatch, private_url):
        """SSRF gate symmetric with /configure: data_source.keboola.stack_url
        must not point to private/loopback/link-local networks. Without this
        check, the editor would let an admin sneak the GCE/EC2 metadata
        endpoint or an internal service into the overlay and trigger SSRF on
        the next sync."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"data_source": {"keboola": {"stack_url": private_url}}}},
            headers=_auth(token),
        )
        assert resp.status_code == 400, resp.text
        assert (
            "private or reserved network" in resp.json()["detail"]
            or "could not resolve hostname" in resp.json()["detail"]
        )
        # Overlay must not have been written.
        assert not (tmp_path / "state" / "instance.yaml").exists()


class TestPostServerConfigChatSection:
    def test_message_limit_save_rejects_zero_and_applies_positive_boundary(self, seeded_app, tmp_path, monkeypatch):
        from app.instance_config import chat_message_max_chars

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        refused = client.post(
            "/api/admin/server-config", json={"sections": {"chat": {"max_message_chars": 0}}}, headers=headers
        )
        assert refused.status_code == 422, refused.text
        accepted = client.post(
            "/api/admin/server-config", json={"sections": {"chat": {"max_message_chars": 1}}}, headers=headers
        )
        assert accepted.status_code == 200, accepted.text
        assert chat_message_max_chars() == 1

    def test_admin_can_raise_the_chat_concurrency_cap(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"chat": {"concurrency_per_user": 6}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        saved = yaml.safe_load((tmp_path / "state" / "instance.yaml").read_text())
        assert saved["chat"]["concurrency_per_user"] == 6

        # And the runtime resolves the saved value, with no restart in between
        # — that is the whole point of putting this knob in the panel.
        import app.instance_config as ic
        from app.chat.config import ChatConfig, concurrency_cap

        ic.reset_cache()
        try:
            assert concurrency_cap(ChatConfig(concurrency_per_user=3)) == 6
        finally:
            ic.reset_cache()

    @pytest.mark.parametrize("bad", [0, -1])
    def test_a_cap_below_one_is_refused_rather_than_stored(self, seeded_app, tmp_path, monkeypatch, bad):
        """The runtime ignores anything below 1 (it would 429 every new
        conversation on the instance). Storing it anyway would leave the panel
        showing a number the enforcement does not use, with nothing on screen
        to explain the difference."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"chat": {"concurrency_per_user": bad}}},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text
        assert "chat.enabled" in resp.json()["detail"], "the refusal does not name what to use instead"
        assert not (tmp_path / "state" / "instance.yaml").exists()

    def test_a_non_integer_cap_is_refused(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"chat": {"concurrency_per_user": "lots"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text


class TestPostServerConfigKaiSandboxCap:
    def test_the_saved_cap_is_what_the_sidecar_reads_and_is_declared_in_the_panel(
        self, seeded_app, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"chat": {"kai_max_total_sandboxes": 7}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        from services.apps_runner import kai_sandbox_gateway as gw

        gw.reset_state()
        assert gw._max_total_sandboxes() == 7
        gw.reset_state()

        listing = c.get("/api/admin/server-config", headers=_auth(token)).json()
        assert listing["known_fields"]["chat"]["kai_max_total_sandboxes"]["kind"] == "int"
        assert listing["known_fields"]["chat"]["kai_max_total_sandboxes"]["default"] == gw.DEFAULT_MAX_TOTAL_SANDBOXES


class TestPostServerConfigDailyBackupRetention:
    def test_admin_can_set_the_daily_backup_retention(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"retention": {"daily_backups_days": 3}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        saved = yaml.safe_load((tmp_path / "state" / "instance.yaml").read_text())
        assert saved["retention"]["daily_backups_days"] == 3

    @pytest.mark.parametrize("bad", [0, -1, 100000, "lots", True])
    def test_a_value_the_backup_job_would_ignore_is_refused(self, seeded_app, tmp_path, monkeypatch, bad):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"retention": {"daily_backups_days": bad}}},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text
        assert not (tmp_path / "state" / "instance.yaml").exists()


class TestPostServerConfigCertifiedQueriesCheckTime:
    def test_admin_sets_a_daily_time_and_the_scheduler_resolves_it(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"certified_queries": {"check_time": "04:15"}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text

        from src.semantic.certified_query_checks import check_schedule

        assert check_schedule() == "daily 04:15"

    @pytest.mark.parametrize("bad", ["25:00", "2:30", "every 5m", "cron 0 2 * * *", "02:30,04:00", 230, True])
    def test_anything_but_a_daily_time_is_refused(self, seeded_app, tmp_path, monkeypatch, bad):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"certified_queries": {"check_time": bad}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 422, resp.text
        assert not (tmp_path / "state" / "instance.yaml").exists()

    def test_the_default_applies_when_unset(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from src.semantic.certified_query_checks import check_schedule

        assert check_schedule() == "daily 02:30"


class TestPostServerConfigServerSection:
    def test_admin_can_set_public_url(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {"server": {"public_url": "https://data.acme.com"}},
                "confirm_danger": True,
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        saved = yaml.safe_load((tmp_path / "state" / "instance.yaml").read_text())
        assert saved["server"]["public_url"] == "https://data.acme.com"

        import app.instance_config as ic

        ic.reset_cache()
        try:
            assert ic.get_public_url() == "https://data.acme.com"
        finally:
            ic.reset_cache()

    def test_clearing_public_url_is_accepted(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(yaml.dump({"server": {"public_url": "https://old.example.com"}}))
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"server": {"public_url": ""}}, "confirm_danger": True},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        saved = yaml.safe_load((state / "instance.yaml").read_text())
        assert saved["server"]["public_url"] == ""

    @pytest.mark.parametrize(
        "bad_url",
        [
            "not-a-url",
            "data.acme.com",
            "ftp://data.acme.com",
            "javascript:alert(1)",
            "https://data.acme.com/?tenant=one",
            "https://data.acme.com/#top",
            "https://data.acme.com/agnes",
            "https://user:pw@data.acme.com",
            "https://data.acme.com:99999",
            "https://data.acme.com:0",
            "https://data.acme.com?",
            "https://data.acme.com#",
            "https://data.acme.com/?",
            "https://data.acme.com\\@evil.example",
            "https://data.acme.com\\",
        ],
    )
    def test_a_malformed_public_url_is_refused_rather_than_stored(self, seeded_app, tmp_path, monkeypatch, bad_url):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"server": {"public_url": bad_url}}, "confirm_danger": True},
            headers=_auth(token),
        )
        assert resp.status_code == 422, resp.text
        assert "server.public_url" in resp.json()["detail"]
        assert not (tmp_path / "state" / "instance.yaml").exists()

    def test_a_private_host_public_url_is_accepted(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"server": {"public_url": "http://10.0.0.5:8000"}}, "confirm_danger": True},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text


class TestPostServerConfigAuditLog:
    def test_save_writes_audit_entry_with_sanitized_diff(self, seeded_app, tmp_path, monkeypatch):
        """Each save = one audit_log row tagged instance_config.update with
        a diff that mentions changed fields by path but masks any secret
        values."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)

        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        # Apply a patch that changes both a non-secret field and a secret.
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {
                    "email": {
                        "smtp_host": "smtp.example.com",
                        "smtp_password": "fresh-secret-value-1234",
                    }
                }
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        # Pull the audit row directly from the DB — bypasses the API
        # surface so we're verifying the actual persisted shape.
        from src.db import get_system_db

        conn = get_system_db()
        try:
            rows = conn.execute(
                "SELECT user_id, action, resource, params FROM audit_log "
                "WHERE action = 'instance_config.update' ORDER BY timestamp DESC LIMIT 1"
            ).fetchall()
        finally:
            conn.close()

        assert rows, "audit_log should contain at least one instance_config.update row"
        user_id, action, resource, params_raw = rows[0]
        assert action == "instance_config.update"
        assert resource == "instance.yaml"
        assert user_id == "admin1"  # seeded admin
        params = json.loads(params_raw) if isinstance(params_raw, str) else params_raw
        assert params["sections"] == ["email"]
        assert isinstance(params["diff"], list)
        # Diff includes the non-secret change verbatim.
        smtp_diff = next((d for d in params["diff"] if d["path"] == "email.smtp_host"), None)
        assert smtp_diff is not None
        assert smtp_diff["after"] == "smtp.example.com"
        # Secret diff path is present but value is MASKED — cleartext must
        # never land in audit_log.
        all_text = json.dumps(params)
        assert "fresh-secret-value-1234" not in all_text, f"secret leaked into audit log params: {all_text}"
        pwd_diff = next((d for d in params["diff"] if d["path"] == "email.smtp_password"), None)
        assert pwd_diff is not None
        assert pwd_diff["after"] == "***"

    def test_diff_records_dict_to_scalar_replacement(self):
        """Regression: when one side is a dict and the other is a non-None
        scalar, _diff_dicts used to recurse with the missing side coerced
        to {} — losing the scalar entirely. Now the shape change is
        recorded as a single replacement at the parent path."""
        from app.api.admin import _diff_dicts

        # dict → scalar
        diff = _diff_dicts(
            {"keboola": {"stack_url": "https://x", "token_env": "Y"}},
            {"keboola": "disabled"},
        )
        # The whole 'keboola' entry should appear as a single shape change,
        # not as per-field removals.
        keboola_rows = [d for d in diff if d["path"] == "keboola"]
        assert len(keboola_rows) == 1, f"missing dict→scalar row in {diff}"
        assert keboola_rows[0]["after"] == "disabled"

    def test_diff_records_scalar_to_dict_replacement(self):
        from app.api.admin import _diff_dicts

        diff = _diff_dicts(
            {"keboola": "disabled"},
            {"keboola": {"stack_url": "https://x"}},
        )
        keboola_rows = [d for d in diff if d["path"] == "keboola"]
        assert len(keboola_rows) == 1
        assert keboola_rows[0]["before"] == "disabled"
        assert keboola_rows[0]["after"] == {"stack_url": "https://x"}

    def test_diff_shape_change_redacts_secret_keyed_children(self):
        """Regression: when a section's shape flips between dict and scalar,
        the dict side may carry secret-keyed children (token_env →
        env-resolved cleartext). The shape-change branch used to log the
        raw dict verbatim because the parent key wasn't itself secret-named,
        so a wholesale replacement of `data_source.keboola: {...}` ->
        `data_source.keboola: "disabled"` would dump every cleartext token
        / password the dict contained into audit_log.params. The branch now
        runs `_redact` over the dict side so secret-keyed children are
        masked even when the parent isn't."""
        from app.api.admin import _diff_dicts

        # dict-with-secret-child → scalar
        diff = _diff_dicts(
            {"keboola": {"stack_url": "https://x", "token_env": "hunter2-cleartext"}},
            {"keboola": "disabled"},
        )
        row = next(d for d in diff if d["path"] == "keboola")
        assert row["before"]["stack_url"] == "https://x"  # non-secret stays
        assert row["before"]["token_env"] == "***"  # secret masked
        assert "hunter2-cleartext" not in str(row), f"cleartext leaked into audit row: {row}"

        # scalar → dict-with-secret-child (symmetric)
        diff = _diff_dicts(
            {"email": "disabled"},
            {"email": {"smtp_host": "smtp.example.com", "smtp_password": "supersecret"}},
        )
        row = next(d for d in diff if d["path"] == "email")
        assert row["after"]["smtp_host"] == "smtp.example.com"
        assert row["after"]["smtp_password"] == "***"
        assert "supersecret" not in str(row)

    def test_overlay_does_not_resolve_env_var_placeholders(self, seeded_app, tmp_path, monkeypatch):
        """Regression: prior fix wrote every editable section from the merged
        (env-resolved) config to the overlay. Static `smtp_password: ${SMTP_PASSWORD}`
        would get persisted as the actual cleartext password — turning a
        config-leak into a disk-leak. Now we write only the sections the
        user explicitly patched, deep-merged onto whatever was already in
        the overlay; static env-var placeholders never touch the overlay
        unless the admin types a literal value to replace them."""
        import yaml as _yaml

        static_dir = tmp_path / "static"
        static_dir.mkdir()
        (static_dir / "instance.yaml").write_text(
            _yaml.dump(
                {
                    "instance": {"name": "Old"},
                    "auth": {"allowed_domain": "example.com", "webapp_secret_key": "x"},
                    "server": {"host": "1.2.3.4", "hostname": "example.com"},
                    "email": {
                        "smtp_host": "smtp.example.com",
                        "smtp_password": "${SMTP_PASSWORD}",
                    },
                }
            )
        )
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("CONFIG_DIR", str(static_dir))
        monkeypatch.setenv("SMTP_PASSWORD", "hunter2-cleartext-secret")
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        from pathlib import Path as _Path

        import config.loader as _loader_mod

        monkeypatch.setattr(_loader_mod, "CONFIG_DIR", _Path(static_dir))
        from app.instance_config import reset_cache

        reset_cache()

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        # Admin patches `instance.name` only — does NOT touch `email`.
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "New"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        overlay_text = (tmp_path / "state" / "instance.yaml").read_text()
        # The cleartext secret value MUST NOT appear in the overlay because
        # the user didn't touch `email`. Only the patched section lands.
        assert "hunter2-cleartext-secret" not in overlay_text, (
            f"env-resolved secret leaked into overlay:\n{overlay_text}"
        )
        # And the email section shouldn't be there at all (user didn't patch it).
        overlay = _yaml.safe_load(overlay_text)
        assert "email" not in overlay, f"untouched section persisted to overlay: {overlay}"
        # And `instance` IS persisted with the user's value.
        assert overlay["instance"]["name"] == "New"

    def test_load_instance_config_still_returns_static_sections_after_editor_save(
        self, seeded_app, tmp_path, monkeypatch
    ):
        """End-to-end regression for the load_instance_config × narrow-overlay
        bug: pre-fix, load_instance_config() returned the overlay verbatim
        when it existed (no merge). Combined with the editor's narrow-write
        strategy, the first save deleted static-only sections (datasets,
        corporate_memory, openmetadata) from every runtime get_value() /
        get_value("datasets", ...) call. This test exercises the actual call path the
        rest of the app uses, not just the overlay's on-disk shape."""
        import yaml as _yaml

        static_dir = tmp_path / "static"
        static_dir.mkdir()
        # Required fields per config.loader's strict validation, plus the
        # static-only sections we want to assert flow through after a save.
        (static_dir / "instance.yaml").write_text(
            _yaml.dump(
                {
                    "instance": {"name": "Old"},
                    "auth": {"allowed_domain": "example.com", "webapp_secret_key": "x"},
                    "server": {"host": "1.2.3.4", "hostname": "example.com"},
                    "datasets": {"sales": {"primary_key": ["id"]}},
                    "corporate_memory": {"enabled": True, "retention_days": 90},
                }
            )
        )
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("CONFIG_DIR", str(static_dir))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)

        # config.loader caches CONFIG_DIR at module import time, so the
        # env-var override above doesn't propagate. Patch the module
        # attribute directly so the static base resolves to our fixture.
        from pathlib import Path as _Path

        import config.loader as _loader_mod

        monkeypatch.setattr(_loader_mod, "CONFIG_DIR", _Path(static_dir))

        from app.instance_config import reset_cache

        reset_cache()

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "New"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        # Now use the SAME function the rest of the app uses.
        from app.instance_config import get_value, load_instance_config

        reset_cache()  # make sure we're reading fresh post-save
        cfg = load_instance_config()
        assert cfg.get("instance", {}).get("name") == "New", "edit didn't land"
        assert "corporate_memory" in cfg, f"static-only section vanished after save: keys={list(cfg.keys())}"
        assert cfg["corporate_memory"]["enabled"] is True
        assert cfg["corporate_memory"]["retention_days"] == 90
        assert "datasets" in cfg
        assert cfg["datasets"]["sales"]["primary_key"] == ["id"]
        # And via get_value (the path admin.py / sync.py / catalog actually use):
        assert get_value("corporate_memory", "enabled") is True
        assert get_value("datasets", "sales", "primary_key") == ["id"]

    def test_overlay_does_not_shadow_static_non_editable_sections(self, seeded_app, tmp_path, monkeypatch):
        """Regression: writing the full merged config to the overlay would
        snapshot non-editable sections (e.g. `corporate_memory`, `datasets`)
        and silently shadow later updates to those sections in the static
        file. Overlay must persist ONLY the editable sections so the static
        file stays the source of truth for everything else."""
        import yaml as _yaml

        # Static config has both editable + non-editable sections.
        static_dir = tmp_path / "static"
        static_dir.mkdir()
        static_path = static_dir / "instance.yaml"
        static_path.write_text(
            _yaml.dump(
                {
                    "instance": {"name": "Old"},
                    "datasets": {"sales": {"primary_key": ["id"]}},
                    "corporate_memory": {"enabled": True, "retention_days": 90},
                }
            )
        )
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("CONFIG_DIR", str(static_dir))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        # Edit only an editable section.
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "New"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        # Overlay should contain ONLY editable sections, not corporate_memory
        # or datasets — those stay in the static file.
        overlay = _yaml.safe_load((tmp_path / "state" / "instance.yaml").read_text())
        assert "instance" in overlay
        assert overlay["instance"]["name"] == "New"
        assert "corporate_memory" not in overlay, f"non-editable section leaked into overlay: {overlay}"
        assert "datasets" not in overlay

    def test_secret_rotation_is_visible_in_audit_diff(self, seeded_app, tmp_path, monkeypatch):
        """Regression: pre-masking inputs to _diff_dicts collapses a
        secret-rotation (password A → password B) into 'no diff' because
        both sides redact to '***'. Compute diff on RAW values, redact
        per-row at emit time, so a rotation row IS recorded (with both
        sides masked but the path present)."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        # First save: set initial secret.
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"email": {"smtp_password": "OLD_secret_value"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        # Second save: rotate to a different secret.
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"email": {"smtp_password": "NEW_rotated_secret"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        from src.db import get_system_db

        conn = get_system_db()
        try:
            row = conn.execute(
                "SELECT params FROM audit_log WHERE action = 'instance_config.update' ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        params = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        # The rotation MUST appear as a diff row even though both sides
        # are secrets — pre-fix would have produced an empty diff.
        pwd_diffs = [d for d in params["diff"] if d["path"] == "email.smtp_password"]
        assert len(pwd_diffs) == 1, f"rotation lost from audit diff: {params['diff']}"
        assert pwd_diffs[0]["before"] == "***"
        assert pwd_diffs[0]["after"] == "***"
        # Neither cleartext leaks.
        all_text = json.dumps(params)
        assert "OLD_secret_value" not in all_text
        assert "NEW_rotated_secret" not in all_text

    def test_danger_save_records_danger_sections(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {"server": {"hostname": "data.example.com"}},
                "confirm_danger": True,
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        from src.db import get_system_db

        conn = get_system_db()
        try:
            row = conn.execute(
                "SELECT params FROM audit_log WHERE action = 'instance_config.update' ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        params = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        assert "server" in params["danger_sections"]


class TestDangerFields:
    """Field-level companion to the section-level danger zone.

    `instance` is mostly harmless branding config an admin edits routinely
    (name, subtitle, theme, ...), so it's NOT in `_DANGER_SECTIONS` — but
    `logo_svg` / `logo_mark_svg` / `support` / `overview` / `custom_scripts`
    render raw via Jinja `| safe` into every page that shows them
    (`logo_svg` and `support` reach the pre-auth /login and /privacy pages,
    live, no restart). These tests pin the field-level gate: it must fire on
    an actual change to one of those leaves, and must NOT fire on an
    unrelated instance-section save — even though the editor always resends
    every leaf of the section it's saving, including an unset field's
    rendered-blank default (empty string / empty array).
    """

    def test_get_exposes_danger_fields(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        assert resp.status_code == 200
        data = resp.json()
        assert data["danger_fields"] == {
            "instance": ["logo_svg", "logo_mark_svg", "support", "overview", "custom_scripts"]
        }

    @pytest.mark.parametrize(
        "field",
        ["logo_svg", "logo_mark_svg", "support", "overview", "custom_scripts"],
    )
    def test_every_gated_leaf_needs_confirmation_and_accepts_it(self, field, seeded_app, tmp_path, monkeypatch):
        """Each listed leaf, set for the first time, is refused without
        `confirm_danger` (naming the leaf) and accepted with it. Spelled out
        rather than derived from `_DANGER_FIELDS`, so a leaf silently dropped
        from that list fails here instead of shrinking the test with it."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        value = (
            [{"name": "x", "enabled": True, "placement": "body_end", "html": "<script>1</script>"}]
            if field == "custom_scripts"
            else "<b>payload</b>"
        )
        refused = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {field: value}}},
            headers=_auth(token),
        )
        assert refused.status_code == 400, refused.text
        assert f"instance.{field}" in refused.json()["detail"]
        accepted = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {field: value}}, "confirm_danger": True},
            headers=_auth(token),
        )
        assert accepted.status_code == 200, accepted.text

    def test_the_js_fallback_list_matches_the_server_list(self):
        """The page carries a hand-copied fallback for an API that does not send `danger_fields`. If it
        drifted from `_DANGER_FIELDS` the dialog and the server would disagree, so the copy is pinned."""
        import re
        from pathlib import Path

        from app.api.admin import _DANGER_FIELDS

        text = Path("app/web/templates/admin_server_config.html").read_text(encoding="utf-8")
        m = re.search(r"let DANGER_FIELDS = \{\s*instance: new Set\(\[(?P<items>[^\]]*)\]\)", text)
        assert m, "the DANGER_FIELDS fallback literal moved or changed shape; update this test"
        assert set(re.findall(r'"([a-z_]+)"', m.group("items"))) == set(_DANGER_FIELDS["instance"])

    def test_the_page_reads_danger_fields_from_the_api_payload(self, seeded_app):
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        try:
            body = c.get("/admin/server-config/classic").text
        finally:
            c.cookies.clear()
        assert "original.danger_fields" in body

    def test_post_harmless_instance_field_without_confirmation_accepted(self, seeded_app, tmp_path, monkeypatch):
        """A plain rename must not cost a danger-zone confirmation — this is
        the whole reason the gate is field-level rather than
        `_DANGER_SECTIONS`-wide."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Renamed", "subtitle": "New sub"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

    def test_post_unset_field_resent_as_blank_default_accepted(self, seeded_app, tmp_path, monkeypatch):
        """The real editor resends EVERY leaf of the section it's saving,
        including a never-set `support`/`custom_scripts` as their rendered
        blank default (`""` / `[]`). That must not read as "introduced a
        dangerous value" just because it differs from `None` — this is the
        exact false-positive a presence-only (or bare-inequality) check
        would produce, caught live against a real instance-config save."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Renamed", "support": "", "custom_scripts": []}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

    def test_post_new_logo_svg_without_confirmation_rejected(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"logo_svg": "<svg><script>alert(1)</script></svg>"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "instance.logo_svg" in resp.json()["detail"]

    def test_post_new_logo_svg_with_confirmation_accepted(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {"instance": {"logo_svg": "<svg><script>alert(1)</script></svg>"}},
                "confirm_danger": True,
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

    def test_post_resending_unchanged_logo_svg_without_confirmation_accepted(self, seeded_app, tmp_path, monkeypatch):
        """A save that resends the CURRENTLY-STORED logo_svg value verbatim
        (the editor's own behavior when only some other field changed) must
        not trip the gate a second time — only an actual value change
        should."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            yaml.dump({"instance": {"logo_svg": "<svg>existing</svg>"}}),
        )
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Renamed", "logo_svg": "<svg>existing</svg>"}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

    def test_post_clearing_logo_svg_without_confirmation_accepted(self, seeded_app, tmp_path, monkeypatch):
        """Clearing a dangerous field back out removes risk rather than
        adding it, so it isn't gated."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            yaml.dump({"instance": {"logo_svg": "<svg>existing</svg>"}}),
        )
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"logo_svg": ""}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

    def test_post_new_custom_scripts_without_confirmation_rejected(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {
                    "instance": {
                        "custom_scripts": [
                            {"name": "x", "enabled": True, "placement": "body_end", "html": "<script>1</script>"}
                        ]
                    }
                }
            },
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "instance.custom_scripts" in resp.json()["detail"]

    def test_danger_field_save_records_danger_fields_in_audit_log(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {"instance": {"logo_svg": "<svg>x</svg>"}},
                "confirm_danger": True,
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        from src.db import get_system_db

        conn = get_system_db()
        try:
            row = conn.execute(
                "SELECT params FROM audit_log WHERE action = 'instance_config.update' ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        params = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        assert "instance.logo_svg" in params["danger_fields"]
        assert resp.json()["danger_fields"] == params["danger_fields"] == ["instance.logo_svg"]
        # Not in danger_sections — `instance` itself is not gated.
        assert params["danger_sections"] == []

    def test_an_ordinary_save_records_no_danger_fields(self, seeded_app, tmp_path, monkeypatch):
        """The audit row of a plain rename (with the editor's resent blank defaults) must not claim a dangerous
        change."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Renamed", "support": "", "custom_scripts": []}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text

        from src.db import get_system_db

        conn = get_system_db()
        try:
            row = conn.execute(
                "SELECT params FROM audit_log WHERE action = 'instance_config.update' ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        params = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        assert params["danger_fields"] == []
        assert resp.json()["danger_fields"] == []

    def test_a_refused_field_save_writes_nothing_and_frees_the_lock(self, seeded_app, tmp_path, monkeypatch):
        """The gate runs inside the overlay write lock but before any write: a refused save leaves the overlay
        byte for byte as it was, and the next save is not blocked by a lock the refusal kept."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        overlay = state / "instance.yaml"
        overlay.write_text(yaml.dump({"instance": {"name": "Before"}}))
        before = overlay.read_bytes()
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        refused = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "After", "logo_svg": "<b>x</b>"}}},
            headers=_auth(token),
        )
        assert refused.status_code == 400, refused.text
        assert overlay.read_bytes() == before
        follow_up = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "After"}}},
            headers=_auth(token),
        )
        assert follow_up.status_code == 200, follow_up.text

    def test_the_gate_and_the_sink_checks_run_while_the_overlay_lock_is_held(self, seeded_app, tmp_path, monkeypatch):
        """Both read the STORED snapshot the merge and the audit diff are computed from. Read before the lock they
        could disagree with those under a concurrent save; this fails if either check moves back out."""
        import app.api.admin as admin_module

        seen: dict[str, bool] = {}

        def spy(name):
            real = getattr(admin_module, name)

            def wrapper(*args):
                seen[name] = admin_module._overlay_write_lock.locked()
                return real(*args)

            monkeypatch.setattr(admin_module, name, wrapper)

        spy("_danger_fields_touched")
        spy("_validate_sink_values_in_patch")
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Renamed"}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert seen == {"_danger_fields_touched": True, "_validate_sink_values_in_patch": True}

    def test_a_multiline_leaf_resent_verbatim_is_not_a_change_and_is_not_rewritten(
        self, seeded_app, tmp_path, monkeypatch
    ):
        """`config/instance.yaml.example` writes these leaves as `|` block scalars. The comparison is exact, so
        the editor must send such a value back as stored (its text input cannot carry line breaks, so the page
        keeps the stored text for an untouched field: tests/test_admin_server_config_danger_js.py). Resent that
        way it needs no confirmation and the stored value is byte for byte what it was."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        overlay = state / "instance.yaml"
        stored = "<svg>\n  <g/>\n</svg>\n"
        overlay.write_text(yaml.dump({"instance": {"logo_svg": stored}}))
        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": "Renamed", "logo_svg": stored}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        saved = yaml.safe_load(overlay.read_text())["instance"]
        assert saved["logo_svg"] == stored
        assert saved["name"] == "Renamed"

    def test_flattening_a_multiline_leaf_on_purpose_needs_confirmation_and_is_applied(
        self, seeded_app, tmp_path, monkeypatch
    ):
        """An API caller can mean exactly the bytes the editor used to send by accident. Nothing may guess: it is
        an edit, so it is refused without `confirm_danger` and applied, not silently dropped, with it."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        overlay = state / "instance.yaml"
        overlay.write_text(yaml.dump({"instance": {"support": "<p>First\nSecond</p>"}}))
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        refused = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"support": "<p>FirstSecond</p>"}}},
            headers=_auth(token),
        )
        assert refused.status_code == 400, refused.text
        assert "instance.support" in refused.json()["detail"]
        accepted = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"support": "<p>FirstSecond</p>"}}, "confirm_danger": True},
            headers=_auth(token),
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["diff_count"] == 1
        assert yaml.safe_load(overlay.read_text())["instance"]["support"] == "<p>FirstSecond</p>"

    def test_a_newline_only_edit_of_a_script_needs_confirmation(self, seeded_app, tmp_path, monkeypatch):
        """A newline ends a `//` comment, so moving one can change what runs: it is an edit, not formatting.
        `custom_scripts` is edited as a JSON textarea that keeps its newlines, so it gets no flatten tolerance."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        overlay = state / "instance.yaml"

        def entry(html):
            return {"name": "a", "enabled": True, "placement": "body_end", "html": html}

        overlay.write_text(
            yaml.dump({"instance": {"custom_scripts": [entry("<script>window.a = 1; // window.b = 2;</script>")]}})
        )
        edited = [entry("<script>window.a = 1; //\nwindow.b = 2;</script>")]
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        refused = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"custom_scripts": edited}}},
            headers=_auth(token),
        )
        assert refused.status_code == 400, refused.text
        assert "instance.custom_scripts" in refused.json()["detail"]
        accepted = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"custom_scripts": edited}}, "confirm_danger": True},
            headers=_auth(token),
        )
        assert accepted.status_code == 200, accepted.text
        assert yaml.safe_load(overlay.read_text())["instance"]["custom_scripts"] == edited

    @pytest.mark.parametrize(
        "stored, edited",
        [
            ("<svg><g/></svg>", "<svg>\n<g/>\n</svg>"),  # line breaks added to a one-line leaf
            ("<svg>\n  <g/>\n</svg>\n", "<svg>\n<g/>\n</svg>"),  # line breaks moved in a multi-line leaf
        ],
    )
    def test_changing_the_line_breaks_of_a_leaf_is_an_edit(self, stored, edited, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(yaml.dump({"instance": {"logo_svg": stored}}))
        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"logo_svg": edited}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert "instance.logo_svg" in resp.json()["detail"]


class TestSinkValueValidation:
    """Values that reach a page, or a shell command the page tells someone to paste, in a way HTML escaping cannot
    fix are validated, not confirmed: an `href` may not carry a script scheme, a folder name may not carry shell
    syntax, a CSS declaration may not be ended early. Only a value the save CHANGES is checked, so a stored one
    that predates the check never turns an unrelated save into a 422."""

    def _overlay(self, tmp_path, monkeypatch, **sections):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        path = state / "instance.yaml"
        path.write_text(yaml.dump(sections))
        return path

    def _post(self, seeded_app, tmp_path, monkeypatch, sections):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        return seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": sections},
            headers=_auth(seeded_app["admin_token"]),
        )

    @pytest.mark.parametrize(
        "value",
        [
            "javascript:alert(document.domain)",
            "JaVaScRiPt:alert(1)",
            " javascript:alert(1)",
            "java\tscript:alert(1)",
            "\x01javascript:alert(1)",
            "\u00a0javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            # `/privacy` REDIRECTS to this value, and a crawler cannot follow these:
            "mailto:privacy@example.com",
            "ftp://files.example/privacy",
            "tel:+420123456789",
            5,
        ],
    )
    def test_a_privacy_policy_url_that_is_not_http_or_relative_is_refused(
        self, value, seeded_app, tmp_path, monkeypatch
    ):
        resp = self._post(seeded_app, tmp_path, monkeypatch, {"instance": {"privacy_policy_url": value}})
        assert resp.status_code == 422, resp.text
        assert "privacy_policy_url" in resp.json()["detail"]

    @pytest.mark.parametrize(
        "value",
        [
            "https://example.com/legal/privacy",
            "http://intranet.example/policy",
            "//cdn.example.com/policy",
            "/legal/privacy",
            "www.example.com/privacy",
            "",
            None,
        ],
    )
    def test_an_http_or_relative_privacy_policy_url_is_saved(self, value, seeded_app, tmp_path, monkeypatch):
        resp = self._post(seeded_app, tmp_path, monkeypatch, {"instance": {"privacy_policy_url": value}})
        assert resp.status_code == 200, resp.text

    def test_a_stored_script_scheme_link_never_blocks_an_unrelated_save(self, seeded_app, tmp_path, monkeypatch):
        self._overlay(tmp_path, monkeypatch, instance={"name": "Old", "privacy_policy_url": "javascript:alert(1)"})
        resp = self._post(
            seeded_app,
            tmp_path,
            monkeypatch,
            {"instance": {"name": "New", "privacy_policy_url": "javascript:alert(1)"}},
        )
        assert resp.status_code == 200, resp.text

    @pytest.mark.parametrize(
        "value",
        [
            "x'; touch /tmp/pwned; echo '",
            "a;b",
            "a&b",
            "a|b",
            "a`id`",
            "a\nb",
            'a"b',
            "a b",
            "My Team AI",
            "Team (Prod)",
            # zsh runs code from a glob qualifier on a word like `.`: `(e<delim>code<delim>)`
            "a .(e0marker pwned0)",
            "a .(e:marker pwned:)",
            # ASCII only: the launcher word keeps ASCII alphanumerics, so these would leave it blank
            "東京",
            "Účetnictví",
            "_x",
            "../x",
            "x/y",
            "$(id)",
            "-rf",
            ".hidden",
            "x" * 65,
            5,
        ],
    )
    def test_a_workspace_dir_that_is_not_a_plain_folder_name_is_refused(self, value, seeded_app, tmp_path, monkeypatch):
        resp = self._post(seeded_app, tmp_path, monkeypatch, {"instance": {"workspace_dir": value}})
        assert resp.status_code == 422, resp.text
        assert "workspace_dir" in resp.json()["detail"]

    @pytest.mark.parametrize(
        "value",
        [
            "FoundryAI",
            "agnes-workspace",
            "a.b_c-d",
            "",
        ],
    )
    def test_a_plain_workspace_dir_is_saved(self, value, seeded_app, tmp_path, monkeypatch):
        resp = self._post(seeded_app, tmp_path, monkeypatch, {"instance": {"workspace_dir": value}})
        assert resp.status_code == 200, resp.text

    @pytest.mark.parametrize(
        "value",
        [
            "red;}body{background:url(https://evil.example/x)}:root{--a:b",
            "red; background:url(x)",
            "</style><script>alert(1)</script>",
            "x /* comment */",
            "expression(alert(1))",
            "@import 'x'",
            "a\\b",
            # An escaped quote is `&#39;` inside a <style> element, which does not decode entities: its `;` ends
            # the declaration and what follows it is a declaration of its own.
            "' display:none",
            '" visibility:hidden',
            "a &amp; b",
            "'Inter', system-ui, sans-serif",
            # Only a `;` that ends the value is dropped: a leading one, a second declaration behind it, or a
            # zero-width character after it (not whitespace, so the `;` is not trailing) is still refused.
            ";#0073D1",
            "#0073D1;;a",
            "#0073D1;\u200b",
        ],
    )
    def test_a_theme_value_that_can_end_its_declaration_is_refused(self, value, seeded_app, tmp_path, monkeypatch):
        resp = self._post(seeded_app, tmp_path, monkeypatch, {"theme": {"primary": value}})
        assert resp.status_code == 422, resp.text
        assert "theme.primary" in resp.json()["detail"]

    @pytest.mark.parametrize(
        "value",
        [
            "#0073D1",
            "#0073D1;",
            "#0073D1 ;",
            "#0073D1;;",
            "#0073D1;\n",
            "rgba(0, 115, 209, 0.1)",
            "Inter, system-ui, sans-serif",
            "calc(1px + 2px)",
            "6px",
            "",
        ],
    )
    def test_the_documented_theme_values_are_saved(self, value, seeded_app, tmp_path, monkeypatch):
        resp = self._post(seeded_app, tmp_path, monkeypatch, {"theme": {"primary": value}})
        assert resp.status_code == 200, resp.text

    def test_a_stored_theme_value_that_predates_the_check_never_blocks_an_unrelated_save(
        self, seeded_app, tmp_path, monkeypatch
    ):
        quoted = "'Inter', system-ui, sans-serif"
        self._overlay(tmp_path, monkeypatch, theme={"primary": "#0073D1", "font_primary": quoted})
        resent = self._post(
            seeded_app, tmp_path, monkeypatch, {"theme": {"primary": "#005BA3", "font_primary": quoted}}
        )
        assert resent.status_code == 200, resent.text
        changed = self._post(seeded_app, tmp_path, monkeypatch, {"theme": {"font_primary": "'Georgia', serif"}})
        assert changed.status_code == 422, changed.text

    def test_a_theme_key_that_reaches_no_declaration_is_not_held_to_the_css_rule(
        self, seeded_app, tmp_path, monkeypatch
    ):
        """`font_url` is a retired stylesheet URL (nothing renders it) that every overlay which ever set it
        still holds, and its `;` and `@` are legitimate. The editor resends every leaf, so refusing it would
        422 each later theme save."""
        resp = self._post(
            seeded_app,
            tmp_path,
            monkeypatch,
            {
                "theme": {
                    "primary": "#0073D1",
                    "font_url": "https://fonts.googleapis.com/css2?family=Inter:wght@400;600&display=swap",
                }
            },
        )
        assert resp.status_code == 200, resp.text

    def test_a_refused_value_writes_nothing(self, seeded_app, tmp_path, monkeypatch):
        """A 422 from a validator leaves the overlay exactly as it was."""
        overlay = self._overlay(tmp_path, monkeypatch, instance={"name": "Before"})
        before = overlay.read_bytes()
        resp = self._post(
            seeded_app,
            tmp_path,
            monkeypatch,
            {"instance": {"name": "After", "privacy_policy_url": "javascript:alert(1)"}},
        )
        assert resp.status_code == 422, resp.text
        assert overlay.read_bytes() == before


class TestRedactionHelpers:
    """Unit-level tests on the masking helpers — these run without the API
    so a regression in the redaction logic is easy to spot."""

    def test_is_secret_key_matches_common_patterns(self):
        from app.api.admin import _is_secret_key

        assert _is_secret_key("smtp_password")
        assert _is_secret_key("google_client_secret")
        assert _is_secret_key("api_token")
        assert _is_secret_key("WEBAPP_SECRET_KEY")
        assert _is_secret_key("anthropic_api_key")
        assert not _is_secret_key("smtp_host")
        assert not _is_secret_key("name")
        assert not _is_secret_key("allowed_domain")

    def test_bool_switch_leaves_are_not_masked_despite_secret_substrings(self):
        """A bool switch whose leaf name carries a redactor substring must not
        be masked to ``***`` on the settings screen — ``_mask(False)`` renders
        as truthy and would silently flip the switch back on (Devin #1183/#1288).
        Both registries feed the exemption: _KNOWN_FIELDS and SWITCHES."""
        from app.api.admin import _is_secret_key

        # keboola_token_header switch → auth.keboola.allow_token_header (has "token")
        assert not _is_secret_key("allow_token_header")
        # pre-existing sibling from the same failure mode
        assert not _is_secret_key("allow_query_param_token")
        # real secrets are still masked
        assert _is_secret_key("client_secret")
        assert _is_secret_key("bot_token")

    def test_redact_masks_nested_secrets(self):
        from app.api.admin import _redact

        before = {
            "email": {"smtp_host": "h", "smtp_password": "leak"},
            "auth": {"google_client_secret": "leak2", "allowed_domain": "example.com"},
        }
        after = _redact(before)
        assert after["email"]["smtp_host"] == "h"
        assert after["email"]["smtp_password"] == "***"
        assert after["auth"]["google_client_secret"] == "***"
        assert after["auth"]["allowed_domain"] == "example.com"


# --- Phase J: BQ fields exposure in /admin/server-config ---------------------


class TestServerConfigBigQueryFields:
    """Phase J — billing_project and max_bytes_per_materialize are surfaced
    in the UI/API so an operator can set them without SSH'ing to the VM.
    They were previously only addressable via direct YAML edits.

    legacy_wrap_views was removed in #160 — VIEW/MAT_VIEW are now always
    wrapped via bigquery_query() (the previous opt-in path)."""

    def test_get_surfaces_bq_fields_even_when_unset(self, seeded_app, tmp_path, monkeypatch):
        """GET response always includes the BQ optional fields under
        data_source.bigquery so the UI's JSON-textarea rendering shows them
        as editable keys even when YAML omits them. Without this, the
        operator has no UI hint that the knobs exist."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        # Plant a minimal instance.yaml that has data_source.bigquery but
        # none of the optional fields set.
        (state / "instance.yaml").write_text(
            yaml.dump(
                {
                    "data_source": {
                        "type": "bigquery",
                        "bigquery": {"project": "my-data-prj", "location": "US"},
                    },
                }
            )
        )
        import app.instance_config as ic

        ic._instance_config = None

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        assert resp.status_code == 200, resp.text
        bq = resp.json()["sections"]["data_source"]["bigquery"]
        # `billing_project` intentionally NOT auto-seeded into GET payload
        # — that would inject empty string and break the placeholder_from
        # render path. The field still appears in `known_fields` (so the
        # UI knows about it) and renders via the unset path with the
        # `(defaults to <project>)` placeholder. Devin Review iter #3.
        assert "billing_project" not in bq, f"billing_project should not be auto-seeded in sections; got: {bq}"
        assert "max_bytes_per_materialize" in bq, f"max_bytes_per_materialize missing from GET: {bq}"
        # legacy_wrap_views was removed in #160; UI must NOT surface it any
        # longer (the wrap behavior is now unconditional).
        assert "legacy_wrap_views" not in bq, f"legacy_wrap_views was removed in #160 but still present in GET: {bq}"

    def test_get_preserves_existing_bq_field_values(self, seeded_app, tmp_path, monkeypatch):
        """When the operator HAS set the fields, GET must surface their actual
        values, not the unset defaults."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            yaml.dump(
                {
                    "data_source": {
                        "type": "bigquery",
                        "bigquery": {
                            "project": "my-data-prj",
                            "billing_project": "my-billing-prj",
                            "max_bytes_per_materialize": 5368709120,  # 5 GiB
                        },
                    },
                }
            )
        )
        import app.instance_config as ic

        ic._instance_config = None

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        bq = resp.json()["sections"]["data_source"]["bigquery"]
        assert bq["billing_project"] == "my-billing-prj"
        assert bq["max_bytes_per_materialize"] == 5368709120

    def test_post_persists_billing_project(self, seeded_app, tmp_path, monkeypatch):
        """POST through the existing section-patch flow persists
        data_source.bigquery.billing_project to the overlay."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {
                    "data_source": {
                        "bigquery": {
                            "billing_project": "my-billing-prj",
                        }
                    }
                }
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        # Round-trip: GET should now reflect it.
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        bq = resp.json()["sections"]["data_source"]["bigquery"]
        assert bq["billing_project"] == "my-billing-prj"

    def test_post_persists_max_bytes_per_materialize(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={
                "sections": {
                    "data_source": {
                        "bigquery": {
                            "max_bytes_per_materialize": 21474836480,  # 20 GiB
                        }
                    }
                }
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        bq = resp.json()["sections"]["data_source"]["bigquery"]
        assert bq["max_bytes_per_materialize"] == 21474836480

    def test_template_documents_bq_optional_fields(self, seeded_app):
        """BQ optional fields are surfaced through the known-fields registry
        (GET /api/admin/server-config carries them in
        `known_fields.data_source.bigquery.fields`), not hardcoded into the
        template text. The renderer reads the registry at runtime and creates
        a structured form with hints for each leaf — so the test verifies
        operator-discoverability through the API channel rather than via
        static HTML inspection.
        """
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/server-config", headers=_auth(token))
        assert resp.status_code == 200, resp.text
        bq_fields = resp.json()["known_fields"]["data_source"]["bigquery"]["fields"]
        assert "billing_project" in bq_fields, "registry must expose billing_project as a known field"
        assert "max_bytes_per_materialize" in bq_fields, (
            "registry must expose max_bytes_per_materialize as a known field"
        )
        # legacy_wrap_views was removed in #160 (VIEW/MAT_VIEW always wrap).
        assert "legacy_wrap_views" not in bq_fields, (
            "legacy_wrap_views was removed in #160 but still present in known_fields"
        )
        # Each surviving field must carry a hint so the renderer can show
        # operator-facing help text — no anonymous knobs.
        for k in ("billing_project", "max_bytes_per_materialize"):
            assert "hint" in bq_fields[k] and bq_fields[k]["hint"], f"{k} must carry a non-empty hint"


# --- library.show_unverified_trust toggle ------------------------------------


class TestLibraryShowUnverifiedTrustToggle:
    """library is now a registered editable section so show_unverified_trust
    can be toggled from /admin/server-config without SSH access or a restart."""

    def test_post_library_section_accepted(self, seeded_app, tmp_path, monkeypatch):
        """POSTing library.show_unverified_trust must return 200 (section is
        editable) and persist the value to the overlay instance.yaml."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        # Clear any stale env-var so the yaml read is the source of truth.
        monkeypatch.delenv("AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST", raising=False)

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"library": {"show_unverified_trust": True}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["status"] == "ok"
        assert "library" in data["sections_updated"]

    def test_post_library_persists_to_overlay(self, seeded_app, tmp_path, monkeypatch):
        """The value written to the overlay yaml must survive a read-back."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        monkeypatch.delenv("AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST", raising=False)

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"library": {"show_unverified_trust": True}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        written = tmp_path / "state" / "instance.yaml"
        assert written.exists(), "overlay must be written to DATA_DIR/state/instance.yaml"
        loaded = yaml.safe_load(written.read_text())
        assert loaded["library"]["show_unverified_trust"] is True

    def test_post_library_feature_flag_reads_back_true(self, seeded_app, tmp_path, monkeypatch):
        """After writing the overlay, feature_enabled must return True when
        read back (and the env var is absent so it cannot mask the yaml)."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)
        monkeypatch.delenv("AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST", raising=False)

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"library": {"show_unverified_trust": True}}},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text

        # Bust the in-process config cache so the next read sees the overlay.
        import app.instance_config as ic

        ic._instance_config = None

        from app.instance_config import feature_enabled

        assert (
            feature_enabled(
                "library",
                "show_unverified_trust",
                env_var="AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
                default=False,
            )
            is True
        ), "feature_enabled must return True after POST writes overlay"


class TestInstanceYamlPermissions:
    """instance.yaml carries the Postgres URL (password inline) and any
    operator-set connector credentials, and lives on the data volume that
    several non-root containers mount. It was landing at the umask default
    (0644) while the equivalent /opt/agnes/.env is 0600 — observed live on a
    deployment whose file the server-config editor had last written."""

    def test_save_leaves_instance_yaml_owner_only(self, seeded_app, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)

        c = seeded_app["client"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"library": {"show_unverified_trust": True}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text

        written = tmp_path / "state" / "instance.yaml"
        assert written.exists(), "instance.yaml should be written to DATA_DIR/state/"
        mode = written.stat().st_mode & 0o777
        assert mode == 0o600, (
            f"instance.yaml must be owner-only (0600), got {mode:04o} — it holds "
            "the DB password and is readable by every non-root container that "
            "mounts the data volume"
        )

    def test_no_world_readable_window_during_save(self, seeded_app, tmp_path, monkeypatch):
        """The chmod must happen on the tmp file, BEFORE os.replace.

        Doing it after leaves a window in which the final path is readable at
        the umask default — short, but on a shared data volume that is exactly
        the window a co-tenant process needs.
        """
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "state").mkdir(parents=True, exist_ok=True)

        seen_modes = []
        real_replace = os.replace

        def spy(src, dst, *a, **kw):
            seen_modes.append(os.stat(src).st_mode & 0o777)
            return real_replace(src, dst, *a, **kw)

        monkeypatch.setattr(os, "replace", spy)

        c = seeded_app["client"]
        resp = c.post(
            "/api/admin/server-config",
            json={"sections": {"library": {"show_unverified_trust": True}}},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert seen_modes, "expected the overlay write to go through os.replace"
        assert all(m == 0o600 for m in seen_modes), (
            f"tmp file must already be 0600 at rename time, saw {[f'{m:04o}' for m in seen_modes]}"
        )


class TestSectionMetadataHasNoPhantomSections:
    """The page's client-side section lists must not outlive the server's.

    `SECTION_META` (labels) and `SECTION_GROUPS` (sidenav) are hand-written
    in the template, while the sections the API actually accepts come from
    `_EDITABLE_SECTIONS`. Deleting a config section server-side therefore
    leaves dead entries behind — invisible today only because `buildSidenav`
    filters against the GET response, which is exactly the kind of silent
    half-removal that resurfaces the moment that filter changes. That
    happened with the `desktop:` section; this guard is the ratchet.

    Both directions are asserted now. The reverse — a section the API serves
    that the template does not label — used to be exempt on the reasoning that
    switch-derived sections render with a generated label and deliberately
    carry no hand-written entry. That exemption cost five real sections
    (`access_policies`, `chat`, `features`, `mcp`, `studio`): with no
    `SECTION_GROUPS` membership they landed in the ungrouped tail, which
    renders BELOW Danger zone, so "Danger zone is last" was quietly untrue and
    five settings pages were unreachable from the sidenav. Coverage is 21/21
    as of that fix, and the reverse assertion is what keeps the next editable
    switch from repeating it.
    """

    @staticmethod
    def _template_text():
        import pathlib

        return pathlib.Path("app/web/templates/admin_server_config.html").read_text()

    @staticmethod
    def _section_meta_keys(tpl):
        import re

        m = re.search(r"const SECTION_META\s*=\s*\{", tpl)
        assert m, "SECTION_META map not found — did the template get restructured?"
        depth, i = 0, m.end() - 1
        while True:
            if tpl[i] == "{":
                depth += 1
            elif tpl[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        return set(re.findall(r"^\s{2}(\w+):", tpl[m.end() : i], re.MULTILINE))

    @staticmethod
    def _section_group_names(tpl):
        import re

        names = set()
        for group in re.findall(r"sections:\s*\[([^\]]*)\]", tpl):
            names |= set(re.findall(r'"([^"]+)"', group))
        assert names, "SECTION_GROUPS listed no sections — parser out of date?"
        return names

    def test_section_meta_has_no_entry_the_api_rejects(self):
        from app.api.admin import _EDITABLE_SECTIONS

        phantom = sorted(self._section_meta_keys(self._template_text()) - set(_EDITABLE_SECTIONS))
        assert not phantom, (
            f"SECTION_META labels sections the API no longer accepts: {phantom}. "
            "Remove them from admin_server_config.html together with the server-side section."
        )

    def test_every_editable_section_has_a_label_and_a_group(self):
        """The reverse direction. A section the API accepts but the template
        neither labels nor groups renders under a generated label in the
        ungrouped tail — which paints after Danger zone, i.e. off the bottom of
        the sidenav's intended order."""
        from app.api.admin import _EDITABLE_SECTIONS

        tpl = self._template_text()
        editable = set(_EDITABLE_SECTIONS)
        missing_meta = sorted(editable - self._section_meta_keys(tpl))
        missing_group = sorted(editable - self._section_group_names(tpl))
        assert not missing_meta and not missing_group, (
            f"sections with no SECTION_META label: {missing_meta}; "
            f"sections in no SECTION_GROUPS group: {missing_group}. "
            "An unlabelled section renders in the tail, below Danger zone."
        )

    def test_sidenav_groups_list_no_section_the_api_rejects(self):
        from app.api.admin import _EDITABLE_SECTIONS

        phantom = sorted(self._section_group_names(self._template_text()) - set(_EDITABLE_SECTIONS))
        assert not phantom, (
            f"SECTION_GROUPS lists sections the API no longer accepts: {phantom}. "
            "Remove them from admin_server_config.html together with the server-side section."
        )


def test_a_masked_name_is_never_also_declared_unmaskable_elsewhere():
    """`_is_secret_key` carves booleans and numbers out of masking by LEAF
    name, matched globally rather than per section.

    That is fine today — the only carve-out a secret pattern would otherwise
    catch is `max_session_tokens`, which carries "token" by naming
    coincidence. It stops being fine the moment two sections share a leaf
    name where one is a declared number or boolean and the other holds a
    credential: the credential is then unmasked everywhere, silently, because
    of a declaration made somewhere else entirely.

    Cheap to prevent, invisible to find afterwards — the value would simply
    start appearing in `GET /server-config`, the audit diff and
    `agnes admin config export`.
    """
    from app.api.admin import (
        _KNOWN_FIELDS,
        _declared_boolean_fields,
        _declared_numeric_fields,
    )

    unmaskable = _declared_numeric_fields() | _declared_boolean_fields()

    def walk(fields: dict):
        for name, spec in fields.items():
            yield name, spec.get("kind")
            if spec.get("kind") == "object" and isinstance(spec.get("fields"), dict):
                yield from walk(spec["fields"])

    declared: dict = {}
    for section, fields in _KNOWN_FIELDS.items():
        for name, kind in walk(fields):
            declared.setdefault(name, set()).add((section, kind))

    conflicts = {
        name: sorted(where)
        for name, where in declared.items()
        if name in unmaskable and any(kind not in ("int", "float", "bool") for _s, kind in where)
    }
    assert not conflicts, (
        "these leaf names are declared as a number/boolean in one section and as "
        "something else in another, so the numeric/boolean carve-out in "
        f"_is_secret_key unmasks BOTH: {conflicts}. Rename one, or make the "
        "carve-out section-aware."
    )


class TestServerConfigCopyMatchesReality:
    """TCRD-347 item 18: two settings hints on this page contradicted the
    code they describe."""

    def test_stack_auto_membership_hint_names_the_true_default(self, seeded_app):
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        try:
            resp = c.get("/admin/server-config/classic")
        finally:
            c.cookies.clear()
        assert resp.status_code == 200
        body = resp.text
        # `stack_auto_membership` has been on by default since Wave 0
        # (2026-08, see app/instance_config.py) — the copy used to call the
        # off/classic mode the default.
        assert "on (default since Wave 0" in body
        assert "off (default): the subscribe model" not in body

    def test_feature_flags_hint_does_not_undercount_editable_sections(self, seeded_app):
        from app.api.admin import _EDITABLE_SECTIONS

        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        try:
            resp = c.get("/admin/server-config/classic")
        finally:
            c.cookies.clear()
        assert resp.status_code == 200
        body = resp.text
        # ~20 sections are actually editable (app/api/admin.py
        # _EDITABLE_SECTIONS) — the copy used to claim only two
        # ("guardrails and library").
        assert len(_EDITABLE_SECTIONS) > 10
        assert "currently <strong>guardrails</strong> and <strong>library</strong>" not in body
        assert "_EDITABLE_SECTIONS" in body


def _js_function(source: str, signature: str) -> str:
    start = source.index(signature)
    depth = 0
    for i in range(source.index("{", start), len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start : i + 1]
    raise AssertionError(f"unbalanced braces extracting {signature!r}")


def test_mcp_redirect_allowlist_is_live_editable(seeded_app):
    from app.instance_config import get_mcp_oauth_redirect_uri_allowlist

    client = seeded_app["client"]
    auth = _auth(seeded_app["admin_token"])
    response = client.get("/api/admin/server-config", headers=auth)
    field = response.json()["known_fields"]["mcp"]["oauth_redirect_uri_allowlist"]
    assert field["kind"] == "array"
    assert field["item_kind"] == "string"
    assert "https://vscode.dev/redirect" in field["default"]
    for allowlist in (["https://client.example/cb"], []):
        response = client.post(
            "/api/admin/server-config",
            json={"sections": {"mcp": {"oauth_redirect_uri_allowlist": allowlist}}},
            headers=auth,
        )
        assert response.status_code == 200, response.text
        assert response.json()["restart_required"] is False
        assert get_mcp_oauth_redirect_uri_allowlist() == allowlist
        response = client.get("/api/admin/server-config", headers=auth)
        assert response.json()["sections"]["mcp"]["oauth_redirect_uri_allowlist"] == allowlist


def test_saving_the_default_redirect_allowlist_keeps_inheriting_it(seeded_app):
    from app.instance_config import MCP_OAUTH_REDIRECT_URI_DEFAULTS

    client = seeded_app["client"]
    auth = _auth(seeded_app["admin_token"])
    response = client.post(
        "/api/admin/server-config",
        json={"sections": {"mcp": {"oauth_redirect_uri_allowlist": list(MCP_OAUTH_REDIRECT_URI_DEFAULTS)}}},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    stored = yaml.safe_load((seeded_app["env"]["data_dir"] / "state" / "instance.yaml").read_text()) or {}
    assert (stored.get("mcp") or {}).get("oauth_redirect_uri_allowlist") is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("https://client.example/cb", []),
        ({"uri": "https://client.example/cb"}, []),
        (["https://client.example/cb", 1, None, "", "  "], ["https://client.example/cb"]),
        ([], []),
    ],
)
def test_mcp_redirect_allowlist_config_values(seeded_app, value, expected, caplog):
    from app.instance_config import get_mcp_oauth_redirect_uri_allowlist

    state = seeded_app["env"]["data_dir"] / "state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text(yaml.safe_dump({"mcp": {"oauth_redirect_uri_allowlist": value}}))
    result = get_mcp_oauth_redirect_uri_allowlist()
    if expected is None:
        assert "https://vscode.dev/redirect" in result
    else:
        assert result == expected
    if value is not None and not isinstance(value, list):
        assert "mcp.oauth_redirect_uri_allowlist" in caplog.text
        assert "WARNING" in caplog.text


def test_array_renderer_shows_default_for_null_value():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    body = (Path(__file__).resolve().parents[1] / "app/web/templates/admin_server_config.html").read_text()
    fns = "\n".join(_js_function(body, sig) for sig in ("function encodePath(", "function renderArrayField("))
    script = f"""
const escHtml = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;");
{fns}
const html = renderArrayField("sec", ["k"], "K", null, {{default: ["a", "b"]}}, 0);
console.log(JSON.stringify([...html.matchAll(/data-array-item="\\d+" value="([^"]*)"/g)].map((m) => m[1])));
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["a", "b"]


def test_sharepoint_read_model_document_is_refused_on_duckdb(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"sharepoint": {"read_model": "document"}}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "requires_postgres_backend"


def test_sharepoint_access_refresh_jitter_boundary_is_refused(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"sharepoint": {"access": {"refresh_interval_hours": 20, "max_age_hours": 24}}}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "sharepoint_access_invalid"


def test_sharepoint_unrelated_key_save_ignores_stored_invalid_access(monkeypatch):
    from app.api.admin import _validate_sharepoint_section

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *a, **k: {"refresh_interval_hours": 24, "max_age_hours": 24},
    )
    _validate_sharepoint_section({"sharepoint": {"read_model": "collection"}})


def test_sharepoint_access_refresh_not_below_max_age_is_refused(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"sharepoint": {"access": {"refresh_interval_hours": 24, "max_age_hours": 24}}}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "sharepoint_access_invalid"
