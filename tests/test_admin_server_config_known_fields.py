"""Tests for the known-fields registry exposure in /admin/server-config.

The /admin/server-config UI used to render only fields that already existed
in instance.yaml — operators couldn't discover optional knobs like
``data_source.bigquery.billing_project`` without reading the docs or hitting
runtime errors. The known-fields registry lets the backend declare "these
fields are valid for this section even when YAML omits them" so the UI can
render them as dashed placeholders alongside the populated values.

This test file proves the wiring at three layers:

1. GET response carries `known_fields`
2. The HTML shell ships the CSS class + JS hook the renderer needs
3. Registry entries surface when the YAML doesn't list the field
"""

import yaml


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_known_fields_covers_all_editable_sections(seeded_app):
    """The registry has an entry (even if empty) for every editable section
    so subagents 2-4 know where to add their entries without having to
    decide whether the section needs a new top-level key.
    """
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    body = r.json()
    editable = set(body["editable_sections"])
    known = set(body["known_fields"].keys())
    # Every editable section must have a (possibly empty) known_fields entry.
    missing = editable - known
    assert not missing, f"sections without a known_fields slot: {sorted(missing)}"


# ── Part A: structured nested-field rendering ───────────────────────────────


# ── Part B: registry population ─────────────────────────────────────────────


def test_bigquery_subfields_populated(seeded_app):
    """Every documented BigQuery optional knob is in the registry under
    data_source.bigquery.fields with the right kind."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    assert r.status_code == 200
    fields = r.json()["known_fields"]["data_source"]["bigquery"]["fields"]
    assert "billing_project" in fields
    assert fields["billing_project"]["hint"]
    assert "max_bytes_per_materialize" in fields
    # legacy_wrap_views was removed in #160 — VIEW/MATERIALIZED_VIEW are now
    # always wrapped via bigquery_query() (the previous opt-in path).
    assert "legacy_wrap_views" not in fields, (
        "legacy_wrap_views config knob was removed; #160 makes the wrap behavior unconditional"
    )
    assert fields["max_bytes_per_materialize"]["kind"] == "int"
    assert fields["max_bytes_per_materialize"]["default"] == 10737418240


def test_keboola_registry_entries_present(seeded_app):
    """Keboola subfields exposed for hint discoverability."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    fields = r.json()["known_fields"]["data_source"]["keboola"]["fields"]
    assert "stack_url" in fields
    # `project_id` was removed: nothing read `data_source.keboola.project_id`
    # (the login trust boundary is `auth.keboola.project_id`, a different key).
    assert "project_id" not in fields


def test_ai_base_url_populated(seeded_app):
    """AI section exposes base_url + structured_output."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    fields = r.json()["known_fields"]["ai"]
    assert "base_url" in fields
    assert "structured_output" in fields
    assert fields["structured_output"]["kind"] == "select"
    assert fields["structured_output"]["default"] == "auto"


def test_openmetadata_section_is_gone(seeded_app):
    """The OpenMetadata catalog-export job was deleted entirely (D6c,
    2026-08) — `src/catalog_export.py` had zero non-test runtime callers
    and `connectors/openmetadata/` was reachable only from it and tests.
    Its config section is no longer served or writable (unknown sections
    are rejected loudly, not merged into the YAML root)."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    body = r.json()
    assert "openmetadata" not in body["editable_sections"]
    assert "openmetadata" not in body["known_fields"]
    r = c.post(
        "/api/admin/server-config",
        headers=_auth(token),
        json={"sections": {"openmetadata": {"url": "https://om.example.com"}}},
    )
    assert r.status_code == 400
    assert "unknown section" in r.json()["detail"]


def test_desktop_section_is_gone(seeded_app):
    """The desktop pairing flow was removed with the legacy webapp; its
    config section configured nothing and is no longer served or writable
    (unknown sections are rejected loudly, not merged into the YAML root)."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    body = r.json()
    assert "desktop" not in body["editable_sections"]
    assert "desktop" not in body["known_fields"]
    r = c.post(
        "/api/admin/server-config",
        headers=_auth(token),
        json={"sections": {"desktop": {"jwt_issuer": "data-analyst"}}},
    )
    assert r.status_code == 400
    assert "unknown section" in r.json()["detail"]


def test_post_connectors_section_persists(seeded_app, tmp_path, monkeypatch):
    """POST flow accepts the connectors overlay and lands it on disk."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    import app.instance_config as ic

    ic._instance_config = None
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        r = c.post(
            "/api/admin/server-config",
            headers=_auth(token),
            json={
                "sections": {
                    "connectors": {
                        "globals": {"AGNES_INSTANCE_BRAND": "Acme Analytics"},
                        "connector-atlassian": {
                            "ATLASSIAN_BASE_URL": "https://acme.atlassian.net",
                        },
                    },
                },
            },
        )
        assert r.status_code in (200, 204), r.text
        import yaml as _yaml

        loaded = _yaml.safe_load((state / "instance.yaml").read_text())
        assert loaded["connectors"]["globals"]["AGNES_INSTANCE_BRAND"] == "Acme Analytics"
        assert loaded["connectors"]["connector-atlassian"]["ATLASSIAN_BASE_URL"] == "https://acme.atlassian.net"
    finally:
        ic._instance_config = None


def test_save_section_with_nested_field_merges_correctly(seeded_app, tmp_path, monkeypatch):
    """When the renderer ships a dotted-path patch (e.g. bigquery.billing_project=X),
    the API merges it into the existing data_source.bigquery dict without wiping
    the other keys (project, location, type)."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    import yaml as _yaml

    (state / "instance.yaml").write_text(
        _yaml.dump(
            {
                "data_source": {
                    "type": "bigquery",
                    "bigquery": {"project": "data-proj", "location": "us-central1"},
                },
            }
        )
    )
    import app.instance_config as ic

    ic._instance_config = None
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        # Patch only billing_project nested under bigquery — type/project/location
        # must survive the merge.
        r = c.post(
            "/api/admin/server-config",
            headers=_auth(token),
            json={
                "sections": {
                    "data_source": {
                        "bigquery": {
                            "billing_project": "billing-proj",
                        },
                    },
                },
            },
        )
        assert r.status_code in (200, 204), r.text

        # Re-read from disk to verify the deep-merge preserved siblings.
        loaded = _yaml.safe_load((state / "instance.yaml").read_text())
        bq = loaded["data_source"]["bigquery"]
        assert bq.get("project") == "data-proj", bq
        assert bq.get("location") == "us-central1", bq
        assert bq.get("billing_project") == "billing-proj", bq
        assert loaded["data_source"]["type"] == "bigquery"
    finally:
        ic._instance_config = None


def test_chat_concurrency_is_offered_as_a_known_field(seeded_app):
    """The per-user session cap used to be reachable only by hand-editing
    instance.yaml on the data disk — the one number an operator needs when
    somebody is being refused a conversation."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    assert r.status_code == 200, r.text
    spec = r.json()["known_fields"].get("chat", {}).get("concurrency_per_user")
    assert spec, r.json()["known_fields"].get("chat")
    assert spec["kind"] == "int"
    # The panel's own copy has to say the one thing that separates this knob
    # from its restart-only neighbours in the same section.
    assert "no restart" in spec["hint"]


def test_chat_concurrency_default_is_the_value_in_force(seeded_app, monkeypatch, tmp_path):
    """`collectSection` posts every rendered leaf, so the default rendered for
    an unset field is what a routine section save PERSISTS.

    This cap resolves from the MERGED config, so an instance can be enforcing
    a value that lives in the static `config/instance.yaml` base — a file this
    panel never lists. Rendering the dataclass default there would offer 3 for
    an instance running 5, and one unrelated chat-section save would silently
    lower the cap for everyone.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text("chat:\n  concurrency_per_user: 5\n")

    import app.instance_config as ic

    ic.reset_cache()
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        r = c.get("/api/admin/server-config", headers=_auth(token))
        assert r.status_code == 200, r.text
        spec = r.json()["known_fields"]["chat"]["concurrency_per_user"]
        assert spec["default"] == 5, "the panel would offer a cap the instance is not running"
    finally:
        ic.reset_cache()


def test_session_analysis_exposes_every_knob_not_just_the_toggle(seeded_app):
    """Declaring ANY known field for a section suppresses the panel's generic
    JSON-bootstrap textarea (`populatedKeys.length === 0 && knownUnsetKeys
    .length === 0` in the settings page).

    So a section that declares only `enabled` is strictly worse than one that
    declares nothing: the toggle becomes the ONLY reachable field, and the
    keys the section's own help text tells an operator to set — above all
    `model`, which is the cost control for a feature billed per conversation —
    lose their last UI path on exactly the fresh instance where setting them
    before the first charged pass matters most.
    """
    c = seeded_app["client"]
    r = c.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    fields = r.json()["known_fields"].get("session_analysis") or {}

    assert set(fields) >= {
        "enabled",
        "model",
        "corpora",
        "interval_minutes",
        "max_conversations_per_run",
        "max_concurrent",
    }, f"session_analysis knobs missing from the panel: {sorted(fields)}"


def test_session_analysis_numeric_defaults_match_the_resolver(seeded_app):
    """The panel must not advertise a default the runtime does not apply.

    `_flag_default`'s docstring records what hand-copying one costs:
    `chat.approvals_enabled` shipped documented as off-by-default while the
    registry and the runtime had it on.
    """
    from app.instance_config import SESSION_ANALYSIS_BOUNDS

    c = seeded_app["client"]
    r = c.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    fields = r.json()["known_fields"]["session_analysis"]

    for key, (default, _lo, _hi) in SESSION_ANALYSIS_BOUNDS.items():
        assert fields[key]["default"] == default, (
            f"{key}: panel advertises {fields[key]['default']!r}, resolver applies {default!r}"
        )


def test_session_analysis_offers_the_duration_cadence_key(seeded_app):
    """`interval` is the cadence knob an operator should reach for — it is
    the only one that can say "1 week", since `interval_minutes` predates the
    duration vocabulary and reads as a bare number.

    It has to be in the panel: declaring known fields for a section
    suppresses the generic JSON textarea, so a key missing here has no UI
    path at all.
    """
    c = seeded_app["client"]
    r = c.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    fields = r.json()["known_fields"]["session_analysis"]

    assert "interval" in fields, f"session_analysis.interval missing from the panel: {sorted(fields)}"
    assert fields["interval"]["kind"] == "string"
    # The hint is the only place the panel can teach the vocabulary.
    assert "1 week" in fields["interval"]["hint"]


def test_saving_an_unreadable_interval_is_refused(seeded_app, tmp_path, monkeypatch):
    """The resolver is forgiving on purpose — it runs on a scheduler tick and
    must not raise on a typo. That leaves the save path as the only place a
    typo can be caught while the operator is still looking at it, so this
    rejects rather than silently accepting a value that will read back as the
    default an hour later.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    import app.instance_config as ic

    ic._instance_config = None
    try:
        r = seeded_app["client"].post(
            "/api/admin/server-config",
            headers=_auth(seeded_app["admin_token"]),
            json={"sections": {"session_analysis": {"interval": "1 fortnight"}}},
        )
        assert r.status_code == 422, r.text
        assert "interval" in str(r.json()).lower()
    finally:
        ic._instance_config = None


def test_saving_a_readable_interval_persists(seeded_app, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    import app.instance_config as ic

    ic._instance_config = None
    try:
        r = seeded_app["client"].post(
            "/api/admin/server-config",
            headers=_auth(seeded_app["admin_token"]),
            json={"sections": {"session_analysis": {"interval": "1 week"}}},
        )
        assert r.status_code in (200, 204), r.text
        import yaml as _yaml

        loaded = _yaml.safe_load((state / "instance.yaml").read_text())
        assert loaded["session_analysis"]["interval"] == "1 week"
    finally:
        ic._instance_config = None


def test_saving_a_dotted_model_id_warns_but_still_saves(seeded_app, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    import app.instance_config as ic

    ic._instance_config = None
    try:

        def _save(model):
            return seeded_app["client"].post(
                "/api/admin/server-config",
                headers=_auth(seeded_app["admin_token"]),
                json={"sections": {"session_analysis": {"model": model}}},
            )

        r = _save("claude-haiku-5.5")
        assert r.status_code == 200, r.text
        [warning] = r.json()["warnings"]
        assert "session_analysis.model" in warning and "claude-haiku-5-5" in warning
        import yaml as _yaml

        assert _yaml.safe_load((state / "instance.yaml").read_text())["session_analysis"]["model"] == "claude-haiku-5.5"

        assert _save("claude-haiku-5-5").json()["warnings"] == []
    finally:
        ic._instance_config = None


def test_the_approvals_switch_hint_says_off_denies():
    """Off denies a gated call instantly (runner gate and the engine handle
    both); the hint once claimed it auto-allows, the opposite."""
    from app.api.admin import _KNOWN_FIELDS

    hint = _KNOWN_FIELDS["chat"]["approvals_enabled"]["hint"]
    assert "denies" in hint
    assert "auto-allow" not in hint


def test_teag_902_numeric_settings_reject_atomically_and_preserve_boundaries(seeded_app, tmp_path, monkeypatch):
    import app.instance_config as ic

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(exist_ok=True)
    ic._instance_config = None
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    path = tmp_path / "state" / "instance.yaml"
    shares = ("rules_share_organisation", "rules_share_personal", "rules_share_agent", "rules_share_repository")

    def save(sections):
        return client.post("/api/admin/server-config", headers=headers, json={"sections": sections})

    try:
        initial = {"mcp": {"passthrough_max_chars": 1200}, "memory": {"rules_budget_tokens": 12345}}
        initial["memory"].update(dict.fromkeys(shares, 0.25))
        assert save(initial).status_code == 200
        before = path.read_bytes()
        cases = [("mcp", "passthrough_max_chars", value) for value in (999, 5, "abc", True, 1000.5)]
        cases += [("memory", "rules_budget_tokens", value) for value in (-1, "abc", 1.5e12, True, 0.5)]
        cases += [("memory", key, value) for key in shares for value in (5, -0.5, "abc", True)]
        for section, key, value in cases:
            patch = {"mcp": {"passthrough_max_chars": 1400}, "memory": {"rules_budget_tokens": 23456}}
            patch[section][key] = value
            response = save(patch)
            assert response.status_code == 422, (section, key, value, response.text)
            assert f"{section}.{key}" in response.json()["detail"]
            assert path.read_bytes() == before
        for budget, share in ((0, 0), (200000, 1), (15000, 0.375)):
            patch = {"mcp": {"passthrough_max_chars": 1000}, "memory": {"rules_budget_tokens": budget}}
            patch["memory"].update(dict.fromkeys(shares, share))
            assert save(patch).status_code == 200
            stored = yaml.safe_load(path.read_text())
            assert stored["mcp"]["passthrough_max_chars"] == 1000
            assert stored["memory"] == patch["memory"]
        reset = {"mcp": {"passthrough_max_chars": None}, "memory": {"rules_budget_tokens": None}}
        reset["memory"].update(dict.fromkeys(shares))
        assert save(reset).status_code == 200
        stored = yaml.safe_load(path.read_text()) or {}
        assert "passthrough_max_chars" not in stored.get("mcp", {})
        assert not set(reset["memory"]) & set(stored.get("memory", {}))
    finally:
        ic._instance_config = None


def test_computers_section_offers_every_key_the_settings_read_with_their_defaults(seeded_app, monkeypatch):
    import dataclasses

    from src.computers import config

    c = seeded_app["client"]
    body = c.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"])).json()
    assert "computers" in body["editable_sections"]
    fields = body["known_fields"]["computers"]
    read = {f.name for f in dataclasses.fields(config.ComputerSettings)} - {"image_pinned"}
    assert set(fields) == read
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    applied = dataclasses.asdict(config.settings())
    for key in read - {"image"}:
        assert fields[key]["default"] == applied[key], key


def test_render_section_saves_live_from_the_panel(seeded_app, tmp_path, monkeypatch):
    import app.instance_config as ic
    from app.render.settings import preview_settings

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(exist_ok=True)
    ic._instance_config = None
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    try:
        body = client.get("/api/admin/server-config", headers=headers).json()
        assert "render" in body["editable_sections"]
        saved = client.post(
            "/api/admin/server-config",
            headers=headers,
            json={"sections": {"render": {"previews": {"backfill_per_hour": 30}}}},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["sections_effect"] == {"render": "live"}
        stored = yaml.safe_load((tmp_path / "state" / "instance.yaml").read_text())
        assert stored["render"]["previews"]["backfill_per_hour"] == 30
        assert preview_settings().backfill_per_hour == 30
    finally:
        ic._instance_config = None
