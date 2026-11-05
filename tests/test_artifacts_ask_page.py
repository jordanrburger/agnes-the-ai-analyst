# ruff: noqa: F811  (fixtures re-exported from tests/test_artifacts_web.py)

from __future__ import annotations

import pytest

from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    FakeDesignSystemsRepo,
    _make_pub,
    chat_on,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)


@pytest.fixture(autouse=True)
def _real_read_rule(monkeypatch, fake_repo):
    from app.artifacts.access import PRINCIPAL_TYPES
    from app.artifacts.access import human_id as _hid

    def _fake_effective_level(user, pub):
        if isinstance(user, PRINCIPAL_TYPES):
            return None
        if pub["owner_user_id"] == _hid(user):
            return "owner"
        if pub["visibility"] == "instance" and pub["instance_audience"] == "everyone":
            return "read"
        return None

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: fake_repo)
    monkeypatch.setattr("app.artifacts.access.effective_level", _fake_effective_level)


@pytest.fixture
def on_pg(monkeypatch):
    monkeypatch.setattr("app.web.route_helpers.bound_artifact_chat_supported", lambda: True)


@pytest.fixture
def artifacts_guard(monkeypatch):
    from app.web import spa

    monkeypatch.setitem(spa.GUARDS, "artifacts", lambda: True)


def _ask_pub(fake_service, title="Ask doc", *, visibility="instance", audience="everyone"):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title=title,
        content={"markdown": "# Hi"},
        visibility=visibility,
        instance_audience=audience,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    fake_service.repo.update_settings(pub["id"], chat_enabled=True)
    # The fake mints `share_id == id`; a rotation tells the two apart, which
    # the by-id / by-share-id matrix below depends on.
    fake_service.repo.rotate_share_id(pub["id"])
    return fake_service.repo.get(pub["id"])


def _publish(fake_service, pub, markdown="# v2"):
    return fake_service.submit_version(
        actor={"id": "analyst1"},
        artifact_id=pub["id"],
        content={"markdown": markdown},
        note=None,
        base_version=int(pub.get("head_version") or 1),
        title=None,
        design_system_ref=None,
    )


def _get(client, path, headers):
    return client.get(path, headers=headers, follow_redirects=False)


# ---------------------------------------------------------------------------
# Access matrix
# ---------------------------------------------------------------------------
def test_anonymous_is_sent_to_login(web_client, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", follow_redirects=False)
    assert r.status_code in (302, 303, 307)
    assert "/login" in r.headers["location"]


def test_a_non_reader_gets_the_normal_404(web_client, viewer_headers, fake_service, chat_on, on_pg, artifacts_guard):
    pub = _ask_pub(fake_service, visibility="instance", audience="shared")
    r = _get(web_client, f"/artifacts/{pub['id']}/ask", viewer_headers)
    assert r.status_code == 404
    unknown = _get(web_client, "/artifacts/no-such-artifact/ask", viewer_headers)
    assert unknown.status_code == 404


def test_a_public_link_opens_by_the_current_share_id_only(
    web_client, viewer_headers, fake_service, chat_on, on_pg, artifacts_guard
):
    pub = _ask_pub(fake_service, visibility="public")
    by_share = _get(web_client, f"/artifacts/{pub['share_id']}/ask", viewer_headers)
    assert by_share.status_code == 302, by_share.text
    assert by_share.headers["location"] == f"/chat?artifact={pub['share_id']}&ask=1"
    by_id = _get(web_client, f"/artifacts/{pub['id']}/ask", viewer_headers)
    assert by_id.status_code == 404


@pytest.mark.parametrize("v", ["9", "0", "abc", "-1", "2147483648", "99999999999999999999"])
def test_a_version_the_reader_cannot_read_is_a_404(
    web_client, owner_headers, fake_service, chat_on, on_pg, artifacts_guard, v
):
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask?v={v}", owner_headers)
    assert r.status_code == 404


def test_an_askable_artifact_redirects_into_the_chat(web_client, owner_headers, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers)
    assert r.status_code == 302
    assert r.headers["location"] == f"/chat?artifact={pub['share_id']}&ask=1"
    r = _get(web_client, f"/artifacts/{pub['id']}/ask", owner_headers)
    assert r.headers["location"] == f"/chat?artifact={pub['id']}&ask=1"


def test_the_requested_version_rides_along(web_client, owner_headers, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    _publish(fake_service, pub)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask?v=1", owner_headers)
    assert r.status_code == 302
    assert r.headers["location"] == f"/chat?artifact={pub['share_id']}&ask=1&v=1"


def test_the_ref_is_percent_encoded_in_the_redirect(web_client, owner_headers, fake_service, chat_on, on_pg):
    from app.web.artifact_page_state import bound_artifact_chat_url

    assert bound_artifact_chat_url("a&b=c/d", None) == "/chat?artifact=a%26b%3Dc%2Fd&ask=1"
    assert bound_artifact_chat_url("shr", 3) == "/chat?artifact=shr&ask=1&v=3"


def test_on_the_duckdb_backend_ask_opens_the_unbound_discuss_conversation(
    web_client, owner_headers, fake_service, chat_on, monkeypatch
):
    monkeypatch.setattr("app.web.route_helpers.bound_artifact_chat_supported", lambda: False)
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask?v=1", owner_headers)
    assert r.status_code == 302
    assert r.headers["location"] == f"/chat?artifact={pub['share_id']}"


def test_artifacts_off_goes_home(web_client, owner_headers, fake_service, fake_config, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    fake_config["enabled"] = False
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers)
    assert r.status_code == 302 and r.headers["location"] == "/"


# ---------------------------------------------------------------------------
# Refusal state — readable, but no chat here
# ---------------------------------------------------------------------------
def test_a_reader_who_may_not_chat_gets_the_refusal_without_a_discuss_link(
    web_client, owner_headers, fake_service, chat_on, on_pg, artifacts_guard, monkeypatch
):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: False)
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers)
    assert r.status_code == 200 and 'id="agnes-spa"' in r.text
    context = _get(web_client, f"/api/artifacts/{pub['share_id']}/ask-context", owner_headers)
    assert context.status_code == 200, context.text
    assert context.json()["back_url"] == f"/artifacts/{pub['id']}"
    assert context.json()["discuss_url"] is None


def test_a_public_link_readers_way_back_is_the_reader_host(web_client, viewer_headers, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service, visibility="public")
    fake_service.repo.update_settings(pub["id"], chat_enabled=False)
    reader_url = fake_service._decorated(pub)["url"]
    assert reader_url.startswith("https://")
    context = _get(web_client, f"/api/artifacts/{pub['share_id']}/ask-context", viewer_headers)
    assert context.status_code == 200, context.text
    assert context.json()["back_url"] == reader_url
    assert _get(web_client, f"/api/artifacts/{pub['id']}/ask-context", viewer_headers).status_code == 404


def test_the_version_bound_is_the_version_columns():
    from app.web.artifact_page_state import ARTIFACT_VERSION_MAX

    assert ARTIFACT_VERSION_MAX == 2**31 - 1


@pytest.mark.parametrize("bound", [True, False])
def test_the_ask_redirect_keeps_the_page_context_in_the_chat_prompt(
    web_client, owner_headers, fake_service, chat_on, monkeypatch, bound
):
    from urllib.parse import parse_qs, urlsplit

    monkeypatch.setattr("app.web.route_helpers.bound_artifact_chat_supported", lambda: bound)
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask?page=ap_notes&page_title=Field%20notes", owner_headers)
    assert r.status_code == 302
    query = parse_qs(urlsplit(r.headers["location"]).query)
    assert query["artifact"] == [pub["share_id"]] and query["page"] == ["ap_notes"]
    assert "Field notes" in query["q"][0] and "ap_notes" in query["q"][0]
    plain = _get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers)
    assert "page" not in parse_qs(urlsplit(plain.headers["location"]).query)
