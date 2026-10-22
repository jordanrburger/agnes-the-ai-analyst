from __future__ import annotations

import json

from tests.test_artifacts_web import (  # noqa: F401
    _make_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)


def _boot(text: str) -> dict:
    raw = text.split('id="pd-reading-boot">', 1)[1].split("</script>", 1)[0]
    return json.loads(raw)


def test_page_leads_with_the_reading_block_and_boots_it(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Reading doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    main = text.split('class="detail-main pd-main"', 1)[1]
    assert main.index('data-agnes-island="artifact-reading"') < main.index('id="pd-comments-section"')
    assert main.index('id="pd-comments-section"') < main.index('id="pd-versions"')
    boot = _boot(text)
    assert boot["id"] == pub["id"]
    assert boot["head"] == pub.get("head_version")
    assert [v["number"] for v in boot["versions"]] == sorted((v["number"] for v in boot["versions"]), reverse=True)
    assert boot["last_read"] is None


def test_settings_move_into_one_sheet_with_one_save(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Sheet doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    sheet = text.split('id="pd-sheet"', 1)[1]
    for section_id in ("pd-tags", "pd-access", "pd-settings", "pd-readers", "pd-data", "pd-notifications"):
        assert f'id="{section_id}"' in sheet, section_id
    assert 'id="pd-sheet-save"' in sheet
    assert "data-pd-sheet-open" in text.split('id="pd-sheet"', 1)[0]
    assert 'class="detail-aside' not in text


def test_reader_gets_the_sheet_without_a_save(web_client, viewer_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Reader doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text
    sheet = text.split('id="pd-sheet"', 1)[1]
    assert 'id="pd-sheet-save"' not in sheet
    assert 'id="pd-tags"' in sheet
