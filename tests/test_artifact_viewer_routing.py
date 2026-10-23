from __future__ import annotations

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


def test_switch_on_serves_the_react_viewer(
    web_client,  # noqa: F811
    owner_headers,  # noqa: F811
    fake_service,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr("app.web.spa.switched_on", lambda route: True)
    pub = _make_pub(fake_service, "Viewer doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="agnes-bootstrap"' in text
    assert 'id="pd-people-add-input"' not in text


def test_switch_off_keeps_the_previous_page(web_client, owner_headers, fake_service, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.web.spa.switched_on", lambda route: False)
    pub = _make_pub(fake_service, "Old page doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="agnes-bootstrap"' not in text
    assert 'id="pd-people-add-input"' in text
