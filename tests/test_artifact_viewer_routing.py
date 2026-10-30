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


def _route_entry(text: str) -> str:
    head = '{"path":"/artifacts/{artifact_id}"'
    start = text.index(head)
    return text[start : text.index("}", start + len(head))]


def test_switch_on_opens_the_artifact_as_a_full_screen_viewer(
    web_client,  # noqa: F811
    owner_headers,  # noqa: F811
    fake_service,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr("app.web.spa.switched_on", lambda route: True)
    pub = _make_pub(fake_service, "Viewer doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="agnes-bootstrap"' in text
    assert '"app_screen":true' in _route_entry(text)


def test_switch_off_serves_the_artifact_page_inside_the_app(
    web_client,  # noqa: F811
    owner_headers,  # noqa: F811
    fake_service,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr("app.web.spa.switched_on", lambda route: False)
    pub = _make_pub(fake_service, "Old page doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="agnes-bootstrap"' in text
    assert "app_screen" not in _route_entry(text)
