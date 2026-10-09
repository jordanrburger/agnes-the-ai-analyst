"""Tests for the corporate_memory governance section in /admin/server-config.

corporate_memory is the deepest-nested schema in instance.yaml — the
canonical reference is `config/instance.yaml.example` lines 224-317.
The whole section is optional; when omitted the system runs in legacy
democratic-wiki mode with no admin review. The registry must still
expose the full schema so admins can opt in via the editor without
hand-editing YAML.

Coverage:
- editable section + registry exposure
- top-level scalar fields (distribution_mode, approval_mode, …)
- map shapes with dotted-string data keys
- POST flow merges nested edits into the on-disk YAML.
"""


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_corporate_memory_in_editable_sections(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert "corporate_memory" in body["editable_sections"]


def test_corp_memory_top_level_fields_present(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    fields = r.json()["known_fields"]["corporate_memory"]
    for k in [
        "distribution_mode",
        "approval_mode",
        "auto_publish_min_confidence",
        "review_period_months",
        "notify_on_new_items",
    ]:
        assert k in fields, f"missing top-level field {k!r}"
    assert fields["distribution_mode"]["kind"] == "select"
    assert "hybrid" in fields["distribution_mode"]["options"]
    assert fields["distribution_mode"]["default"] == "hybrid"
    assert fields["approval_mode"]["kind"] == "select"
    assert "review_queue" in fields["approval_mode"]["options"]
    assert "threshold" in fields["approval_mode"]["options"]
    # #1573: approval_mode="threshold" needs a cutoff to compare confidence
    # against — this is the knob that makes it actually differ from
    # review_queue (see services/corporate_memory/governance.py).
    assert fields["auto_publish_min_confidence"]["kind"] == "float"
    assert fields["auto_publish_min_confidence"]["default"] == 0.80
    assert fields["review_period_months"]["kind"] == "int"
    assert fields["review_period_months"]["default"] == 6
    assert fields["notify_on_new_items"]["kind"] == "bool"
    assert fields["notify_on_new_items"]["default"] is True


def test_corp_memory_distribution_mode_hint_describes_real_enforcement(seeded_app):
    """The hint used to say distribution_mode was NOT YET ENFORCED (#1573).
    It has been enforced since select_distributable_items landed — the hint
    must describe the real three-mode behavior, not the stale caveat."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    hint = r.json()["known_fields"]["corporate_memory"]["distribution_mode"]["hint"]
    assert "NOT YET ENFORCED" not in hint
    assert "select_distributable_items" in hint


def test_corp_memory_review_period_still_marked_not_wired(seeded_app):
    """The remaining known-inert corporate_memory knob (#1971) must say so
    rather than silently implying it already takes effect."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    fields = r.json()["known_fields"]["corporate_memory"]
    assert "Not yet wired" in fields["review_period_months"]["hint"]


def test_corp_memory_extraction_model_is_the_only_extraction_field(seeded_app):
    """extraction.model still overrides the NER model; the collector-only
    extraction knobs are gone with the collector."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    extraction = r.json()["known_fields"]["corporate_memory"]["extraction"]
    assert extraction["kind"] == "object"
    assert set(extraction["fields"]) == {"model"}
    assert "NER" in extraction["fields"]["model"]["hint"]


def test_corp_memory_domain_owners_map_of_email_arrays(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    fields = r.json()["known_fields"]["corporate_memory"]
    do = fields["domain_owners"]
    assert do["kind"] == "map"
    assert do["value_kind"] == "array"
    assert do["value_item_kind"] == "string"


def test_corp_memory_domains_array_of_strings(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/api/admin/server-config", headers=_auth(token))
    fields = r.json()["known_fields"]["corporate_memory"]
    domains = fields["domains"]
    assert domains["kind"] == "array"
    assert domains["item_kind"] == "string"
    assert "finance" in domains["default"]
    assert "engineering" in domains["default"]


def test_corp_memory_section_renders_in_html(seeded_app, monkeypatch, tmp_path):
    """SECTION_META must include corporate_memory so the section header
    has a friendly title + help instead of falling back to the raw key."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    import yaml as _yaml

    (state / "instance.yaml").write_text(
        _yaml.dump(
            {
                "data_source": {"type": "bigquery", "bigquery": {"project": "p"}},
            }
        )
    )
    import app.instance_config as ic

    ic._instance_config = None
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        c.cookies.set("access_token", token)
        try:
            r = c.get("/admin/server-config/classic", headers={"Accept": "text/html"})
        finally:
            c.cookies.clear()
        assert r.status_code == 200, r.text
        body = r.text
        # SECTION_META entry — title is operator-friendly.
        assert "corporate_memory" in body, "section name not exposed in template JS"
        assert "Corporate memory" in body, "SECTION_META entry missing"
    finally:
        ic._instance_config = None


def test_post_corp_memory_section_persists(seeded_app, monkeypatch, tmp_path):
    """POST corporate_memory section: distribution_mode + nested model +
    array of domains all merge into instance.yaml."""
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
                    "corporate_memory": {
                        "distribution_mode": "admin_curated",
                        "review_period_months": 12,
                        "extraction": {"model": "claude-sonnet-4-6"},
                        "domains": ["finance", "engineering", "product"],
                    },
                },
            },
        )
        assert r.status_code in (200, 204), r.text
        # Re-read from disk to verify persistence + merge.
        import yaml as _yaml

        loaded = _yaml.safe_load((state / "instance.yaml").read_text())
        cm = loaded.get("corporate_memory", {})
        assert cm.get("distribution_mode") == "admin_curated"
        assert cm.get("review_period_months") == 12
        assert cm.get("extraction", {}).get("model") == "claude-sonnet-4-6"
        assert cm.get("domains") == ["finance", "engineering", "product"]
    finally:
        ic._instance_config = None


def test_post_corp_memory_with_dotted_map_keys_persists(seeded_app, monkeypatch, tmp_path):
    """The renderer's data-path encoding must let an admin save a
    confidence.base entry whose KEY contains a literal dot (e.g.
    user_verification.correction). Server-side this is just a dict; we
    verify by POSTing the patch directly and reading it back."""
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
                    "corporate_memory": {
                        "confidence": {
                            "base": {
                                "user_verification.correction": 0.95,
                                "admin_mandate": 1.0,
                            },
                        },
                    },
                },
            },
        )
        assert r.status_code in (200, 204), r.text
        import yaml as _yaml

        loaded = _yaml.safe_load((state / "instance.yaml").read_text())
        base = loaded["corporate_memory"]["confidence"]["base"]
        # Dotted key survives literally — not split into nested objects.
        assert base["user_verification.correction"] == 0.95
        assert base["admin_mandate"] == 1.0
    finally:
        ic._instance_config = None
