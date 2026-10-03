from __future__ import annotations


def _page(seeded_app) -> str:
    client = seeded_app["client"]
    client.cookies.set("access_token", seeded_app["admin_token"])
    try:
        response = client.get("/admin/server-config", headers={"Accept": "text/html"})
    finally:
        client.cookies.clear()
    assert response.status_code == 200, response.text
    return response.text


def test_the_store_credentials_card_is_on_the_page(seeded_app):
    body = _page(seeded_app)
    assert 'id="artifacts-store-credentials-section"' in body
    assert 'id="store-access-key"' in body
    assert 'id="store-secret-key"' in body
    assert "/api/admin/artifacts/store-credentials" in body
    assert "/api/admin/artifacts/usage" in body


def test_the_key_fields_are_masked_and_never_prefilled(seeded_app):
    body = _page(seeded_app)
    for field_id in ("store-access-key", "store-secret-key"):
        start = body.index(f'id="{field_id}"')
        tag = body[body.rindex("<input", 0, start) : body.index(">", start)]
        assert 'type="password"' in tag
        assert 'autocomplete="off"' in tag
        assert "value=" not in tag


def test_the_card_is_listed_in_the_services_group(seeded_app):
    body = _page(seeded_app)
    assert '{ id: "artifacts-store-credentials-section"' in body


def test_keyless_sources_are_labelled_by_prefix(seeded_app):
    body = _page(seeded_app)
    assert 'source.startsWith("adc")' in body
    assert "Google identity (keyless)" in body
    assert "No keys needed (local disk)" in body


def test_an_unconfigured_store_is_labelled_and_keeps_the_key_form(seeded_app):
    body = _page(seeded_app)
    assert 'not_configured: "Store not configured"' in body
    assert 'source !== "not_configured" && (keyless' in body


def test_probe_errors_render_from_the_closed_code_set(seeded_app):
    body = _page(seeded_app)
    from src.artifacts.store_probe import ERROR_CODES

    for code in ERROR_CODES:
        assert f"  {code}: " in body
    assert "store.checked_at" in body
    assert "escHtml(store.error)" not in body


def test_the_card_has_a_write_test_outside_the_key_form_actions(seeded_app):
    body = _page(seeded_app)
    assert 'id="store-probe-write-btn"' in body
    assert "Test write access" in body
    assert '"/api/admin/artifacts/store-probe", { method: "POST"' in body
    actions = body.index('id="store-cred-actions"')
    assert body.index('id="store-probe-write-btn"') > body.index("</div>", actions)


def test_the_endpoint_is_shown_only_for_the_s3_backend(seeded_app):
    body = _page(seeded_app)
    start = body.index("function storeProbeLocation(store)")
    location = body[start : body.index("\n}\n", start)]
    assert 'if (backend === "s3") location += " · endpoint: ' in location
    assert 'if (backend !== "local") location += " · bucket: ' in location
    assert body.count('"S3 default"') == 1


def test_the_card_explains_that_gcs_and_local_need_no_keys(seeded_app):
    body = _page(seeded_app)
    start = body.index('id="artifacts-store-credentials-section"')
    help_text = body[start : body.index("</header>", start)]
    assert "signs in as the server's own Google identity" in help_text
    assert "neither needs" in help_text
