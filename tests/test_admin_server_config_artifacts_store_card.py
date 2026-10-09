from __future__ import annotations

import json
import shutil
import subprocess

import pytest


def _page(seeded_app) -> str:
    client = seeded_app["client"]
    client.cookies.set("access_token", seeded_app["admin_token"])
    try:
        response = client.get("/admin/server-config/classic", headers={"Accept": "text/html"})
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


def _store_location(body: str, store: dict) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    start = body.index("function storeProbeLocation(store)")
    function = body[start : body.index("\n}\n", start) + 2]
    script = (
        "const escHtml = (value) => String(value).replace(/</g, '&lt;');\n"
        + function
        + f"\nconsole.log(JSON.stringify(storeProbeLocation({json.dumps(store)})));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize(
    ("store", "expected"),
    [
        (
            {"backend": "s3", "endpoint": "https://s3.example.com", "bucket": "pubs"},
            " · endpoint: <code>https://s3.example.com</code> · bucket: <code>pubs</code>",
        ),
        (
            {"backend": "s3", "endpoint": None, "bucket": "pubs"},
            " · endpoint: <code>S3 default</code> · bucket: <code>pubs</code>",
        ),
        ({"backend": "gcs", "endpoint": None, "bucket": "agnes-artifacts"}, " · bucket: <code>agnes-artifacts</code>"),
        ({"backend": "gcs", "endpoint": None, "bucket": None}, " · bucket: <code>—</code>"),
        ({"backend": "local", "endpoint": None, "bucket": None}, ""),
        ({"backend": None, "endpoint": None, "bucket": None}, ""),
    ],
)
def test_the_store_location_shows_an_endpoint_only_for_s3(seeded_app, store, expected):
    assert _store_location(_page(seeded_app), store) == expected


def test_the_store_location_escapes_what_it_shows(seeded_app):
    shown = _store_location(_page(seeded_app), {"backend": "s3", "endpoint": "<img>", "bucket": "<b>"})
    assert "<img>" not in shown and "<b>" not in shown


def test_the_card_explains_that_gcs_and_local_need_no_keys(seeded_app):
    body = _page(seeded_app)
    start = body.index('id="artifacts-store-credentials-section"')
    help_text = body[start : body.index("</header>", start)]
    assert "signs in as the server's own Google identity" in help_text
    assert "neither needs" in help_text
