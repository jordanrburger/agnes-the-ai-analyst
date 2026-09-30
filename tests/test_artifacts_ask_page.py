# ruff: noqa: F811  (fixtures re-exported from tests/test_artifacts_web.py)
"""`GET /artifacts/{ref}/ask` — the "Ask Agnes" entry point (#2983).

Ask Agnes no longer has a page of its own: an askable artifact is answered
with a redirect into the ONE artifact conversation in the chat
(`/chat?artifact=<ref>&ask=1`, carrying `?v=N`), which continues the
reader's newest conversation about the artifact or starts one, with the
document docked beside it. What stays here is the gate and the refusal.

Same service-faked idiom as `tests/test_artifacts_web.py` (whose fixtures
this file imports), but the READ GATE runs for real: the route resolves
``ref`` with ``resolve_agent_artifact`` + ``agent_read_level`` — the same
rule "Discuss in Agnes" uses, under which a grantless signed-in reader opens
a public artifact by its CURRENT share id only — so that rule, not a fake of
it, is what the matrix below exercises.
"""

from __future__ import annotations

from pathlib import Path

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

TEMPLATE = Path("app/web/templates/artifact_ask.html")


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
    """The bound conversation is Postgres-only (its binding is a
    `chat_sessions.profile_context` row); most tests run on that backend."""
    monkeypatch.setattr("app.web.router._bound_artifact_chat_supported", lambda: True)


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


def test_a_non_reader_gets_the_normal_404(web_client, viewer_headers, fake_service, chat_on, on_pg):
    """Existence non-leak: the same 404 page an unknown ref gets — never a
    redirect that would confirm the artifact exists."""
    pub = _ask_pub(fake_service, visibility="instance", audience="shared")
    r = _get(web_client, f"/artifacts/{pub['id']}/ask", viewer_headers)
    assert r.status_code == 404
    unknown = _get(web_client, "/artifacts/no-such-artifact/ask", viewer_headers)
    assert unknown.status_code == 404


def test_a_public_link_opens_by_the_current_share_id_only(web_client, viewer_headers, fake_service, chat_on, on_pg):
    """The discuss rule: a grantless signed-in reader reaches a public
    artifact by its share id — never by the internal id, which outlives a
    link rotation. The redirect carries the ref AS GIVEN, so the chat
    resolves it under the same rule."""
    pub = _ask_pub(fake_service, visibility="public")
    by_share = _get(web_client, f"/artifacts/{pub['share_id']}/ask", viewer_headers)
    assert by_share.status_code == 302, by_share.text
    assert by_share.headers["location"] == f"/chat?artifact={pub['share_id']}&ask=1"
    by_id = _get(web_client, f"/artifacts/{pub['id']}/ask", viewer_headers)
    assert by_id.status_code == 404


@pytest.mark.parametrize("v", ["9", "0", "abc"])
def test_a_version_the_reader_cannot_read_is_a_404(web_client, owner_headers, fake_service, chat_on, on_pg, v):
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask?v={v}", owner_headers)
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Askable → the one conversation in the chat
# ---------------------------------------------------------------------------
def test_an_askable_artifact_redirects_into_the_chat(web_client, owner_headers, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers)
    assert r.status_code == 302
    assert r.headers["location"] == f"/chat?artifact={pub['share_id']}&ask=1"
    # By internal id too, for a reader with a level of their own.
    r = _get(web_client, f"/artifacts/{pub['id']}/ask", owner_headers)
    assert r.headers["location"] == f"/chat?artifact={pub['id']}&ask=1"


def test_the_requested_version_rides_along(web_client, owner_headers, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    _publish(fake_service, pub)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask?v=1", owner_headers)
    assert r.status_code == 302
    assert r.headers["location"] == f"/chat?artifact={pub['share_id']}&ask=1&v=1"


def test_the_ref_is_percent_encoded_in_the_redirect(web_client, owner_headers, fake_service, chat_on, on_pg):
    from app.web.router import _bound_artifact_chat_url

    assert _bound_artifact_chat_url("a&b=c/d", None) == "/chat?artifact=a%26b%3Dc%2Fd&ask=1"
    assert _bound_artifact_chat_url("shr", 3) == "/chat?artifact=shr&ask=1&v=3"


def test_on_the_duckdb_backend_ask_opens_the_unbound_discuss_conversation(
    web_client, owner_headers, fake_service, chat_on, monkeypatch
):
    """A bound conversation needs the Postgres app-state backend; on the
    frozen DuckDB backend Ask Agnes still lands in a working chat about the
    artifact — today's unbound Discuss — instead of a create that answers
    501."""
    monkeypatch.setattr("app.web.router._bound_artifact_chat_supported", lambda: False)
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
def _assert_refusal(r, pub: dict):
    assert r.status_code == 200, r.text
    assert "is not enabled for this artifact" in r.text
    assert f'href="/artifacts/{pub["id"]}"' in r.text
    # No chat on this page any more, not even its scripts.
    for gone in ("ask-frame", "ask-chat", "artifact_ask.js", "builder_preview.js"):
        assert gone not in r.text, gone


def test_switch_off_renders_the_refusal_with_a_discuss_link(
    web_client, owner_headers, fake_service, monkeypatch, on_pg
):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers)
    _assert_refusal(r, pub)
    # The reader could still discuss it in a full chat: offer that door.
    assert f'href="/chat?artifact={pub["share_id"]}"' in r.text
    assert "Discuss in" in r.text


def test_chat_off_on_the_artifact_renders_the_refusal(web_client, owner_headers, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    fake_service.repo.update_settings(pub["id"], chat_enabled=False)
    _assert_refusal(_get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers), pub)


def test_a_reader_who_may_not_chat_gets_the_refusal_without_a_discuss_link(
    web_client, owner_headers, fake_service, chat_on, on_pg, monkeypatch
):
    """Restricted principals and users without the chat grant: the same
    predicate the reader menu uses says no, and no "Discuss" door either."""
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: False)
    pub = _ask_pub(fake_service)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask", owner_headers)
    _assert_refusal(r, pub)
    assert "/chat?artifact=" not in r.text


def test_a_public_link_readers_way_back_is_the_reader_host(web_client, viewer_headers, fake_service, chat_on, on_pg):
    """`/artifacts/{id}` answers a grantless public-link reader 404, so the
    refusal's back links point at the reader-host URL instead."""
    pub = _ask_pub(fake_service, visibility="public")
    fake_service.repo.update_settings(pub["id"], chat_enabled=False)
    r = _get(web_client, f"/artifacts/{pub['share_id']}/ask", viewer_headers)
    assert r.status_code == 200 and "is not enabled for this artifact" in r.text
    reader_url = fake_service._decorated(pub)["url"]
    assert reader_url.startswith("https://") and f'href="{reader_url}"' in r.text
    assert f'href="/artifacts/{pub["id"]}"' not in r.text


def test_the_refusal_template_loads_no_script():
    """The page is a sentence and two links now: nothing on it needs a
    script, and the chat half it used to carry is gone with its module."""
    text = TEMPLATE.read_text()
    assert "<script" not in text
    assert not Path("app/web/static/js/artifact_ask.js").exists()


def test_the_page_is_declared_in_read_posture_and_smoke_inventory():
    from src.audit_posture import READ_POSTURE

    assert READ_POSTURE.get("GET /artifacts/{artifact_id}/ask") == "exempt:ui_support"
    smoke = Path("tests/db_pg/test_endpoints_smoke.py").read_text()
    assert '"GET /artifacts/{artifact_id}/ask"' in smoke


# ---------------------------------------------------------------------------
# The entry points still point here
# ---------------------------------------------------------------------------
def test_the_detail_page_ask_entry_points_at_the_ask_route(web_client, owner_headers, fake_service, chat_on, on_pg):
    pub = _ask_pub(fake_service)
    r = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers)
    assert r.status_code == 200, r.text
    assert f'href="/artifacts/{pub["share_id"]}/ask"' in r.text


def test_the_reader_menu_ask_entry_points_at_the_ask_route():
    from app.artifacts import pages

    assert pages.ask_page_path("shr_1") == "/artifacts/shr_1/ask"
