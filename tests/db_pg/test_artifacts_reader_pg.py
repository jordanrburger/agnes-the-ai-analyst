"""One PG-backed round trip through the reader host.

Why it exists: the other four reader-host files fake the service so they can
exercise routing, headers and the handoff chain cheaply. That leaves one thing
unproven — that the seams they fake MATCH reality. This file publishes a real
artifact through the real ``ArtifactsService`` against Postgres (with a
``FakeObjectStore`` for the blobs, as every artifacts test does) and then
reads it back over HTTP: head document, ``/raw`` byte-exactness, metadata,
versions, the diff, the review frame and a comment whose anchor the service
verifies server-side.

If the fakes drift from the repository or the service signature, this is the
test that says so.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from tests.artifacts.fakes import FakeObjectStore

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
OWNER = "pubreader-owner"
COMMENTER = "pubreader-commenter"

MARKDOWN = "# Quarterly report\n\nRevenue grew by eleven percent this quarter.\n"
QUOTE = "Revenue grew by eleven percent this quarter."


@pytest.fixture
def config() -> dict:
    return {
        "enabled": True,
        "host": HOST,
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }


@pytest.fixture
def published(pg_engine_at_head, config, monkeypatch):
    """A real artifact, in Postgres, readable over the reader host."""
    from app.instance_config import artifacts_limits
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
            {"id": OWNER, "e": "owner@example.com"},
        )

    repo = ArtifactsPgRepository(pg_engine_at_head)
    comments = ArtifactCommentsPgRepository(pg_engine_at_head)
    store = FakeObjectStore()
    svc = ArtifactsService(
        repo=repo,
        comments_repo=comments,
        store=store,
        limits=artifacts_limits(),
        config=config,
        design_systems_repo=DesignSystemsPgRepository(pg_engine_at_head),
    )
    artifact = svc.create(
        actor={"id": OWNER},
        title=None,
        content={"markdown": MARKDOWN},
        visibility="public",
        instance_audience="shared",
        comments_open=False,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    svc.submit_version(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=artifact["id"],
        content={"markdown": MARKDOWN + "\nAnd a second paragraph.\n"},
        note="added a paragraph",
        base_version=1,
        title=None,
        design_system_ref=None,
    )

    # The routes resolve these lazily, so patching the factories is what puts
    # the PG-backed objects in front of the reader.
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.artifact_comments_repo", lambda: comments)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)

    # A signed-in Commenter. The reader host's identity resolution (viewer
    # cookie / PAT) is proven elsewhere; here the seam is narrowed to one
    # header so the comment writes go through the real service and Postgres.
    # An ANONYMOUS link holder may not comment at all (spec §7) -- which is
    # itself asserted below.
    from app.artifacts import reader_auth

    def _viewer(request, host):
        return {"id": COMMENTER, "name": "Dana"} if request.headers.get("x-test-user") == COMMENTER else None

    monkeypatch.setattr(reader_auth, "_viewer_user", _viewer)
    monkeypatch.setattr(
        reader_auth, "reader_level", lambda user, pub: "contribute" if user.get("id") == COMMENTER else "read"
    )
    return {
        "service": svc,
        "repo": repo,
        "artifact": artifact,
        "store": store,
        "commenter": {"x-test-user": COMMENTER},
    }


@pytest.fixture
def client(shared_app, published, tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=BASE_URL)


@pytest.fixture
def reader_space(published, pg_engine_at_head, monkeypatch):
    from app import switches
    from src.repositories.artifact_spaces_pg import ArtifactSpacesPgRepository

    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name in {"artifact_knowledge_spaces", "artifact_space_reader"} else real_switch(name),
    )
    repo = ArtifactSpacesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_spaces_repo", lambda: repo)
    parent = published["service"].create(
        actor={"id": OWNER},
        title="Space with independent authority",
        content={"markdown": "# Overview"},
        visibility="public",
        instance_audience="shared",
        comments_open=False,
        reader_menu=False,
        password=None,
        design_system_ref=None,
    )
    repo.enable(parent["id"], OWNER)
    repo.put_member(parent["id"], published["artifact"]["id"], position=0, created_by=OWNER)
    published["repo"].update_settings(published["artifact"]["id"], reader_menu=False)
    return parent, repo


def test_space_return_rechecks_direct_membership_without_changing_document_bytes(
    client, published, reader_space, monkeypatch
):
    from bs4 import BeautifulSoup

    parent, memberships = reader_space
    member = published["artifact"]
    for suffix in ("", "/v/1"):
        response = client.get(f"/p/{member['share_id']}{suffix}", params={"space": parent["share_id"]})
        assert response.status_code == 200
        page = BeautifulSoup(response.text, "html.parser")
        back = page.select_one('nav[aria-label="Breadcrumb"] a')
        assert back is not None and back["href"] == f"/p/{parent['share_id']}"
        assert back.get_text() == "Space with independent authority"
        assert client.get(back["href"]).status_code == 200
        assert response.headers["content-security-policy"].startswith("sandbox allow-scripts")
    raw = client.get(f"/p/{member['share_id']}/v/1?raw=1&space={parent['share_id']}")
    assert raw.content == b"".join(published["service"].read_html(member["id"], 1))
    assert parent["title"] not in client.get(f"/p/{member['share_id']}").text
    memberships.remove_member(parent["id"], member["id"])
    standalone = client.get(f"/p/{member['share_id']}", params={"space": parent["share_id"]})
    assert standalone.status_code == 200
    assert parent["title"] not in standalone.text
    memberships.put_member(parent["id"], member["id"], position=0, created_by=OWNER)
    from app import switches

    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: False if name == "artifact_space_reader" else real_switch(name)
    )
    disabled = client.get(f"/p/{member['share_id']}", params={"space": parent["share_id"]})
    assert disabled.status_code == 200
    assert parent["title"] not in disabled.text


def test_optional_space_never_challenges_or_grants_member_authority(client, published, reader_space, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    parent, _ = reader_space
    member = published["artifact"]
    published["repo"].update_settings(member["id"], reader_menu=True)
    path = f"/p/{member['share_id']}?space={parent['share_id']}"
    for query in (
        "space=https%3A%2F%2Funtrusted.invalid",
        "space=" + "x" * 129,
        f"space={parent['share_id']}&space={parent['share_id']}",
    ):
        invalid = client.get(f"/p/{member['share_id']}?{query}")
        assert invalid.status_code == 200
        assert parent["title"] not in invalid.text
    published["service"].set_password(actor={"id": OWNER}, artifact_id=parent["id"], password="parent-secret")
    locked_parent = client.get(path)
    assert locked_parent.status_code == 200
    assert parent["title"] not in locked_parent.text
    published["service"].set_password(actor={"id": OWNER}, artifact_id=parent["id"], password=None)
    published["service"].set_visibility(actor={"id": OWNER}, artifact_id=parent["id"], visibility="instance")
    denied_parent = client.get(path)
    assert denied_parent.status_code == 200
    assert parent["title"] not in denied_parent.text
    published["service"].set_visibility(actor={"id": OWNER}, artifact_id=parent["id"], visibility="public")
    published["service"].set_visibility(actor={"id": OWNER}, artifact_id=member["id"], visibility="instance")
    denied_member = client.get(path, headers={"Accept": "application/json"})
    assert denied_member.status_code == 401, denied_member.text
    assert denied_member.json()["error"] == "authentication_required"


@pytest.mark.parametrize(
    "query",
    [
        "view=reading",
        urlencode(
            {
                "q": "漢" * 200,
                "space_q": "🌍" * 200,
                "space_offset": 100000,
                "space_limit": 100,
                "space_position": 10000000,
            }
        ),
    ],
)
def test_password_retry_preserves_only_safe_member_version_context(client, published, reader_space, query):
    from bs4 import BeautifulSoup

    parent, _ = reader_space
    member = published["artifact"]
    published["service"].set_password(actor={"id": OWNER}, artifact_id=member["id"], password="member-secret")
    destination = f"/p/{member['share_id']}/v/1?space={parent['share_id']}&{query}"
    headers = {"Accept": "text/html", "Origin": BASE_URL}
    gate = client.get(destination, headers=headers)
    assert gate.status_code == 401
    form = BeautifulSoup(gate.text, "html.parser").find("form")
    action = form["action"]
    hidden = {field["name"]: field["value"] for field in form.select('input[type="hidden"]')}
    assert len(action) < 2048
    wrong = client.post(
        action,
        data={**hidden, "password": "wrong", "csrf_token": client.cookies["__Host-pub_csrf"]},
        headers=headers,
    )
    assert wrong.status_code == 401
    retry = BeautifulSoup(wrong.text, "html.parser").find("form")
    retry_action = retry["action"]
    hidden = {field["name"]: field["value"] for field in retry.select('input[type="hidden"]')}
    assert retry_action == action
    unlocked = client.post(
        retry_action,
        data={**hidden, "password": "member-secret", "csrf_token": client.cookies["__Host-pub_csrf"]},
        headers=headers,
        follow_redirects=False,
    )
    assert unlocked.status_code == 303 and unlocked.headers["location"] == destination
    assert client.get(destination).status_code == 200
    unsafe = client.post(
        f"/p/{member['share_id']}/unlock?" + urlencode({"next": "https://untrusted.invalid/"}),
        data={"password": "member-secret", "csrf_token": client.cookies["__Host-pub_csrf"]},
        headers=headers,
        follow_redirects=False,
    )
    assert unsafe.status_code == 303 and unsafe.headers["location"] == f"/p/{member['share_id']}"


@pytest.mark.parametrize("layout", ["cards", "list", "compact"])
def test_reader_index_and_markdown_share_filtered_groups_and_continuation(client, published, reader_space, layout):
    from bs4 import BeautifulSoup

    parent, memberships = reader_space
    service = published["service"]

    def create(title, visibility):
        return service.create(
            actor={"id": OWNER},
            title=title,
            content={"markdown": "# Retained authored body"},
            visibility=visibility,
            instance_audience="shared",
            comments_open=False,
            reader_menu=False,
            password=None,
            design_system_ref=None,
        )

    private = create("Private member must remain hidden", "instance")
    other = create("Second readable document", "public")
    member = published["artifact"]
    with memberships.engine.begin() as conn:
        memberships.replace_curation(
            parent["id"],
            home_mode="index",
            index_layout=layout,
            created_by=OWNER,
            conn=conn,
            members=[
                {"id": private["id"], "group_label": "Private group must remain hidden"},
                {"id": other["id"], "group_label": "First visible group"},
                {"id": member["id"], "group_label": None},
            ],
        )
    path = f"/p/{parent['share_id']}"
    response = client.get(path, params={"limit": 1})
    assert response.status_code == 200
    page = BeautifulSoup(response.text, "html.parser")
    documents = page.select("[data-index-item] a")
    assert [urlsplit(link["href"]).path for link in documents] == [f"/p/{other['share_id']}"]
    member_path = urlsplit(documents[0]["href"])
    assert member_path.path == f"/p/{other['share_id']}"
    assert parse_qs(member_path.query) == {
        "space": [parent["share_id"]],
        "space_path": [parent["share_id"]],
        "space_offset": ["0"],
        "space_limit": ["1"],
    }
    markdown_path = page.find("link", rel="alternate", type="text/markdown")["href"]
    markdown = client.get(markdown_path)
    assert markdown.status_code == 200
    assert markdown.headers["content-type"].startswith("text/markdown")
    assert other["title"] in markdown.text and member["title"] not in markdown.text
    for body in (response.text, markdown.text):
        assert private["title"] not in body
        assert private["share_id"] not in body
        assert "Private group must remain hidden" not in body
        assert "Retained authored body" not in body
    following = page.select_one('a[rel="next"]')["href"]
    next_page = BeautifulSoup(client.get(following).text, "html.parser")
    assert [urlsplit(link["href"]).path for link in next_page.select("[data-index-item] a")] == [
        f"/p/{member['share_id']}"
    ]
    historical = client.get(path + "/v/1")
    assert historical.status_code == 200
    stored = BeautifulSoup(b"".join(service.read_html(parent["id"], 1)), "html.parser")
    assert BeautifulSoup(historical.text, "html.parser").body.get_text(" ", strip=True) == stored.body.get_text(
        " ", strip=True
    )
    assert other["title"] not in historical.text
    source = client.get(path + "/raw")
    assert source.content == b"".join(service.read_html(parent["id"], 1))
    metadata = client.get(path + "/meta").json()
    assert metadata["space"]["effective_markdown_url"] == path + "?representation=markdown"
    filtered = client.get(path, params={"limit": 1, "q": "quarterly"})
    filtered_page = BeautifulSoup(filtered.text, "html.parser")
    assert [urlsplit(link["href"]).path for link in filtered_page.select("[data-index-item] a")] == [
        f"/p/{member['share_id']}"
    ]
    filtered_markdown = client.get(filtered_page.find("link", rel="alternate", type="text/markdown")["href"])
    assert member["title"] in filtered_markdown.text and other["title"] not in filtered_markdown.text
    filtered_member = filtered_page.select_one("[data-index-item] a")["href"]
    assert parse_qs(urlsplit(filtered_member).query)["space_q"] == ["quarterly"]
    return_page = BeautifulSoup(client.get(filtered_member).text, "html.parser")
    return_url = return_page.select_one('nav[aria-label="Breadcrumb"] a')["href"]
    assert parse_qs(urlsplit(return_url).query)["q"] == ["quarterly"]
    published["repo"].update_settings(parent["id"], reader_menu=True, presentation="available")
    overview = BeautifulSoup(client.get(path).text, "html.parser")
    overview_menu = overview.select_one('script[src="/_static/reader-menu.js"]')
    assert overview_menu["data-presentation"] == "off"
    authored = BeautifulSoup(client.get(path + "/v/1").text, "html.parser")
    authored_menu = authored.select_one('script[src="/_static/reader-menu.js"]')
    assert authored_menu["data-presentation"] == "available"


def test_reader_cover_variants_are_real_and_reauthorize_before_cache(client, published, reader_space, monkeypatch):
    from io import BytesIO

    from PIL import Image

    member = published["artifact"]
    path = f"/p/{member['share_id']}/cover.png"
    original = client.get(path)
    assert original.status_code == 200
    for width, height in ((480, 252), (960, 504)):
        variant = client.get(path, params={"w": width})
        assert variant.status_code == 200 and variant.headers["content-type"] == "image/webp"
        with Image.open(BytesIO(variant.content)) as image:
            assert image.size == (width, height)
        assert variant.content != original.content
    assert client.get(path, params={"w": 700}).content == original.content
    published["service"].set_visibility(actor={"id": OWNER}, artifact_id=member["id"], visibility="instance")
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    denied = client.get(path, params={"w": 480})
    assert denied.status_code == 404
    published["service"].set_visibility(actor={"id": OWNER}, artifact_id=member["id"], visibility="public")
    from app import switches

    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: False if name == "artifact_space_reader" else real_switch(name)
    )
    assert client.get(path, params={"w": 480}).content == original.content


@pytest.mark.parametrize("suffix", ["", "/v/1"])
def test_space_return_position_and_page_are_bounded_presentation_hints(client, published, reader_space, suffix):
    from bs4 import BeautifulSoup

    parent, _ = reader_space
    member = published["artifact"]
    published["repo"].update_settings(member["id"], reader_menu=True)
    path = f"/p/{member['share_id']}{suffix}"
    response = client.get(
        path,
        params={
            "space": parent["share_id"],
            "space_position": 420,
            "space_offset": 50,
            "space_limit": 25,
            "space_q": "Pracovní cesty",
            "secret": "must-not-be-copied",
        },
    )
    anchor = BeautifulSoup(response.text, "html.parser").select_one('nav[aria-label="Breadcrumb"] a')
    destination = urlsplit(anchor["href"])
    assert destination.path == f"/p/{parent['share_id']}"
    assert parse_qs(destination.query) == {
        "offset": ["50"],
        "limit": ["25"],
        "q": ["Pracovní cesty"],
        "space_position": ["420"],
    }
    menu = BeautifulSoup(response.text, "html.parser").select_one('script[src="/_static/reader-menu.js"]')
    assert menu["data-space-title"] == parent["title"]
    assert menu["data-space-return"] == anchor["href"]
    copied = urlsplit(menu["data-copy-path"])
    assert copied.path == f"/p/{member['share_id']}"
    assert parse_qs(copied.query) == {
        "latest": ["1"],
        "space": [parent["share_id"]],
        "space_path": [parent["share_id"]],
        "space_offset": ["50"],
        "space_limit": ["25"],
        "space_q": ["Pracovní cesty"],
        "space_position": ["420"],
    }
    invalid = client.get(
        path,
        params={
            "space": parent["share_id"],
            "space_position": "10000001",
            "space_offset": "https://untrusted.invalid",
            "space_limit": 101,
        },
    )
    fallback = BeautifulSoup(invalid.text, "html.parser").select_one('nav[aria-label="Breadcrumb"] a')
    assert fallback["href"] == f"/p/{parent['share_id']}"


def test_head_document_streams_with_the_menu_appended(client, published):
    share = published["artifact"]["share_id"]
    response = client.get(f"/p/{share}")
    assert response.status_code == 200
    assert "Quarterly report" in response.text
    assert QUOTE in response.text
    assert 'src="/_static/reader-menu.js"' in response.text
    assert response.headers["content-security-policy"].startswith("sandbox allow-scripts")


def test_copy_link_opens_the_latest_and_keeps_the_readable_link(client, published, monkeypatch):
    from bs4 import BeautifulSoup

    from app.api import artifacts_reader

    share = published["artifact"]["share_id"]
    monkeypatch.setattr(artifacts_reader, "_share_url", lambda pub: "https://agnes.example.com/a/spot-trek-slab-shaft")
    menu = BeautifulSoup(client.get(f"/p/{share}").text, "html.parser").select_one(
        'script[src="/_static/reader-menu.js"]'
    )
    assert menu["data-copy-path"] == f"/p/{share}?latest=1"
    assert menu["data-share-url"] == "https://agnes.example.com/a/spot-trek-slab-shaft"


def test_direct_grant_new_badge_clears_on_open_even_with_readership_off(client, published, monkeypatch):
    """End to end (fix round 1, CRITICAL 1): a direct grantee's "New" badge
    clears the first time they open the artifact through the reader host,
    even though this artifact never turned `readership_enabled` on — the
    badge must not depend on `artifact_reads`."""
    from app.artifacts import reader_auth

    repo = published["repo"]
    artifact_id = published["artifact"]["id"]
    share = published["artifact"]["share_id"]
    assert published["artifact"].get("readership_enabled") in (None, False)

    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES ('grantee1', 'g1@example.com', now()) "
                "ON CONFLICT DO NOTHING"
            )
        )
        repo.replace_user_grants(conn, artifact_id, {"grantee1": "read"}, actor_id=OWNER)

    rows, _total = repo.list_view("grantee1", group_ids=[], view="shared", include_everyone=True)
    assert next(r for r in rows if r["id"] == artifact_id)["new_for_me"] is True

    monkeypatch.setattr(
        reader_auth,
        "_viewer_user",
        lambda request, host: (
            {"id": "grantee1", "name": "Grantee"} if request.headers.get("x-test-user") == "grantee1" else None
        ),
    )
    monkeypatch.setattr(reader_auth, "reader_level", lambda user, pub: "read")

    response = client.get(f"/p/{share}", headers={"x-test-user": "grantee1"})
    assert response.status_code == 200

    rows, _total = repo.list_view("grantee1", group_ids=[], view="shared", include_everyone=True)
    assert next(r for r in rows if r["id"] == artifact_id)["new_for_me"] is False
    # Never wrote a readership row -- the marker is entirely independent.
    with repo.engine.begin() as conn:
        reads = conn.execute(
            sa.text("SELECT count(*) FROM artifact_reads WHERE artifact_id = :pid"), {"pid": artifact_id}
        ).scalar()
    assert reads == 0


def test_a_signed_in_open_is_audited_once_per_window_and_an_anonymous_one_never(
    client, published, pg_engine_at_head, monkeypatch
):
    from app.api import artifacts_reader
    from src.audit_helpers import WindowedAuditGate
    from src.repositories.audit_pg import AuditPgRepository

    monkeypatch.setattr(artifacts_reader, "_VIEW_AUDIT_GATE", WindowedAuditGate(window_s=900))
    monkeypatch.setattr("src.repositories.audit_repo", lambda: AuditPgRepository(pg_engine_at_head))
    share = published["artifact"]["share_id"]
    signed_in = {**published["commenter"], "x-forwarded-for": "203.0.113.7"}

    assert client.get(f"/p/{share}").status_code == 200
    assert client.get(f"/p/{share}", headers=signed_in).status_code == 200
    assert client.get(f"/p/{share}/raw", headers=signed_in).status_code == 200

    with pg_engine_at_head.connect() as conn:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT user_id, params, client_ip FROM audit_log "
                    "WHERE action = 'artifact.view' AND resource = :resource"
                ),
                {"resource": f"artifact:{published['artifact']['id']}"},
            )
            .mappings()
            .all()
        )
    assert [(r["user_id"], r["client_ip"], r["params"]) for r in rows] == [
        (COMMENTER, "203.0.113.7", {"version": 2, "route": "page"})
    ]


def test_raw_is_byte_identical_to_the_stored_object(client, published):
    share = published["artifact"]["share_id"]
    version = published["repo"].get_version(published["artifact"]["id"], 2)
    assert client.get(f"/p/{share}/raw").content == published["store"].objects[version["html_key"]]


def test_meta_and_versions_report_the_real_rows(client, published):
    share = published["artifact"]["share_id"]
    meta = client.get(f"/p/{share}/meta").json()
    assert meta["head_version"] == 2
    assert meta["protected"] is False
    assert meta["title"] == "Quarterly report"
    assert meta["expires_at"] is None

    versions = client.get(f"/p/{share}/versions").json()
    assert [row["number"] for row in versions["versions"]] == [2, 1]
    assert versions["versions"][0]["is_head"] is True
    assert versions["versions"][0]["note"] == "added a paragraph"
    head = published["repo"].get_version(published["artifact"]["id"], 2)
    assert datetime.fromisoformat(versions["versions"][0]["created_at"]) == head["finalized_at"]


def test_meta_exposes_expires_at(client, published):
    """Task 10: the status bar's expiry, when the artifact is final.

    Task 11: T-separated (``.isoformat()``), never space-separated (``str()``
    on a ``datetime``) -- the status bar's JS ``Date`` parses the former in
    every engine, including Safari, and mis-parses the latter.
    """
    from datetime import UTC, datetime

    svc, artifact_id = published["service"], published["artifact"]["id"]
    svc.update_settings(actor={"id": OWNER}, artifact_id=artifact_id, status="final", expires_at="2026-12-31")
    share = published["artifact"]["share_id"]
    meta = client.get(f"/p/{share}/meta").json()
    assert meta["status"] == "final"
    assert "T" in meta["expires_at"], meta["expires_at"]
    assert " " not in meta["expires_at"], meta["expires_at"]
    assert datetime.fromisoformat(meta["expires_at"]).astimezone(UTC).isoformat() == "2027-01-01T00:00:00+00:00"


def test_diff_and_source_and_export_come_from_the_service(client, published):
    share = published["artifact"]["share_id"]
    diff = client.get(f"/p/{share}/diff/1..2")
    assert diff.status_code == 200
    assert "second paragraph" in diff.text

    source = client.get(f"/p/{share}/source")
    assert source.status_code == 200
    assert source.text.startswith("# Quarterly report")

    export = client.get(f"/p/{share}/export/markdown")
    assert export.status_code == 200
    # The author's own Markdown was retained, so it comes back verbatim.
    assert export.headers["x-artifact-markdown-source"] == "original"
    assert "second paragraph" in export.text


def test_review_frame_serves_a_specific_version_with_the_helper(client, published):
    share = published["artifact"]["share_id"]
    response = client.get(f"/p/{share}/review/frame?v=1")
    assert response.status_code == 200
    assert "second paragraph" not in response.text
    assert 'src="/_static/review-helper.js"' in response.text
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]


def test_a_comment_anchors_only_to_a_quote_the_version_really_contains(client, published):
    """The server-side anchor check (spec §8.4), over the real version text.

    This is the step that makes a forged selection from author script
    harmless, and it cannot be proven against a fake service.
    """
    share = published["artifact"]["share_id"]
    good = client.get(f"/p/{share}/comments")
    assert good.status_code == 200
    assert good.json()["threads"] == []
    # An anonymous link holder reads and does not write (spec §7).
    assert good.json()["may_comment"] is False
    assert client.post(f"/p/{share}/comments", json={"version": 2, "exact": QUOTE, "body": "x"}).status_code == 403

    created = client.post(
        f"/p/{share}/comments",
        headers=published["commenter"],
        json={"version": 2, "exact": QUOTE, "body": "which segment?"},
    )
    assert created.status_code == 201, created.text

    forged = client.post(
        f"/p/{share}/comments",
        headers=published["commenter"],
        json={"version": 2, "exact": "Revenue fell by ninety percent.", "body": "gotcha"},
    )
    assert forged.status_code == 422
    assert forged.json()["error"] == "anchor_not_found"

    listed = client.get(f"/p/{share}/comments").json()
    assert len(listed["threads"]) == 1
    assert listed["threads"][0]["selector"]["exact"] == QUOTE
    # The author label is a display name, never the raw user id: a share link
    # is not permission to enumerate the instance's users.
    assert listed["threads"][0]["author_name"] != COMMENTER
    assert listed["threads"][0]["kind"] == "passage" and listed["threads"][0]["status"] == "open"
    assert "author_guest_id" not in listed["threads"][0]


def test_a_document_comment_needs_no_anchor_and_a_reader_cannot_comment_while_limited(client, published):
    share = published["artifact"]["share_id"]
    doc = client.post(
        f"/p/{share}/comments",
        headers=published["commenter"],
        json={"body": "## Suggested text\n\nRevenue grew by 11%.", "title": "Round 1"},
    )
    assert doc.status_code == 201, doc.text
    assert doc.json()["kind"] == "document" and doc.json()["version_number"] == 2
    # "Anyone who can open it may comment" is off: a plain reader is refused.
    refused = published["service"].list_comments(
        actor={"id": "someone", "level": "read"}, artifact_id=published["artifact"]["id"]
    )
    assert refused["may_comment"] is False
    listed = client.get(f"/p/{share}/comments").json()
    assert [t["kind"] for t in listed["threads"]] == ["document"]
    assert listed["threads"][0]["title"] == "Round 1"


def test_a_reply_and_a_status_go_through_the_same_service(client, published):
    share = published["artifact"]["share_id"]
    commenter = published["commenter"]
    thread = client.post(
        f"/p/{share}/comments", headers=commenter, json={"version": 2, "exact": QUOTE, "body": "q"}
    ).json()["id"]

    reply = client.post(f"/p/{share}/comments/{thread}/replies", headers=commenter, json={"body": "answer"})
    assert reply.status_code == 201, reply.text
    # A Commenter may not decide on a comment ...
    refused = client.post(
        f"/p/{share}/comments/{thread}/status",
        headers=commenter,
        json={"status": "addressed", "addressed_in_version": 2},
    )
    assert refused.status_code == 403
    # ... but may withdraw their own open one.
    withdrawn = client.post(f"/p/{share}/comments/{thread}/status", headers=commenter, json={"status": "dismissed"})
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "dismissed"

    listed = client.get(f"/p/{share}/comments").json()["threads"][0]
    assert listed["status"] == "dismissed" and listed["status_note"] == "withdrawn by the author"
    assert [reply["body"] for reply in listed["replies"]] == ["answer"]

    assert client.delete(f"/p/{share}/comments/{thread}", headers=commenter).status_code == 204
    assert client.get(f"/p/{share}/comments").json()["threads"] == []


def test_an_unknown_share_id_is_404(client):
    assert client.get("/p/not-a-real-share-id").status_code == 404


def test_a_trashed_artifact_reads_as_gone(client, published):
    share = published["artifact"]["share_id"]
    published["service"].trash(actor={"id": OWNER, "level": "owner"}, artifact_id=published["artifact"]["id"])
    assert client.get(f"/p/{share}").status_code == 404
    assert client.get(f"/p/{share}/meta").status_code == 404


def test_nested_space_context_retains_only_authorized_direct_suffix(client, published, reader_space):
    from bs4 import BeautifulSoup

    parent, memberships = reader_space
    service = published["service"]
    member = published["artifact"]

    def space(title):
        row = service.create(
            actor={"id": OWNER},
            title=title,
            content={"markdown": "# Overview"},
            visibility="public",
            instance_audience="shared",
            comments_open=False,
            reader_menu=False,
            password=None,
            design_system_ref=None,
        )
        memberships.enable(row["id"], OWNER)
        return row

    root = space("Readable root")
    alternate = space("Another journey")
    memberships.put_member(root["id"], parent["id"], position=0, created_by=OWNER)
    memberships.put_member(alternate["id"], parent["id"], position=0, created_by=OWNER)
    published["repo"].update_settings(member["id"], reader_menu=True)
    query = {"space": parent["share_id"], "space_path": root["share_id"] + "," + parent["share_id"]}
    path = f"/p/{member['share_id']}"
    response = client.get(path, params=query)
    assert response.status_code == 200
    document = BeautifulSoup(response.text, "html.parser")
    links = document.select('nav[aria-label="Breadcrumb"] a')
    assert [link.get_text() for link in links] == [root["title"], parent["title"]]
    assert links[0]["href"] == f"/p/{root['share_id']}"
    assert parse_qs(urlsplit(links[1]["href"]).query) == {
        "space": [root["share_id"]],
        "space_path": [root["share_id"]],
    }
    assert alternate["title"] not in response.text
    another_journey = client.get(path, params={**query, "space_path": alternate["share_id"] + "," + parent["share_id"]})
    assert alternate["title"] in another_journey.text and root["title"] not in another_journey.text
    memberships.put_member(parent["id"], root["id"], position=1, created_by=OWNER)
    with memberships.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_spaces SET navigation_enabled = false WHERE artifact_id = :id"),
            {"id": root["id"]},
        )
    disabled_root = client.get(path, params=query)
    assert not BeautifulSoup(disabled_root.text, "html.parser").select('nav[aria-label="Breadcrumb"]')
    for malformed in (
        query["space_path"] + "," + parent["share_id"],
        member["share_id"] + "," + parent["share_id"],
        ",".join([f"ancestor_{index}" for index in range(8)] + [parent["share_id"]]),
        "x" * 1032,
    ):
        fallback = client.get(path, params={**query, "space_path": malformed})
        assert parent["title"] in fallback.text and root["title"] not in fallback.text
    duplicated = client.get(
        path,
        params=[
            ("space", parent["share_id"]),
            ("space_path", query["space_path"]),
            ("space_path", query["space_path"]),
        ],
    )
    assert root["title"] not in duplicated.text and parent["title"] in duplicated.text
    service.set_visibility(actor={"id": OWNER}, artifact_id=root["id"], visibility="instance")
    denied_root = client.get(path, params=query)
    assert root["title"] not in denied_root.text and parent["title"] in denied_root.text
    assert BeautifulSoup(denied_root.text, "html.parser").select_one('nav[aria-label="Breadcrumb"]') is not None
    menu = BeautifulSoup(denied_root.text, "html.parser").select_one('script[src="/_static/reader-menu.js"]')
    assert parse_qs(urlsplit(menu["data-copy-path"]).query)["space_path"] == [parent["share_id"]]
    service.set_visibility(actor={"id": OWNER}, artifact_id=root["id"], visibility="public")
    memberships.remove_member(root["id"], parent["id"])
    revoked_edge = client.get(path, params=query)
    assert root["title"] not in revoked_edge.text and parent["title"] in revoked_edge.text
    memberships.remove_member(parent["id"], member["id"])
    denied_parent = client.get(path, params=query)
    assert root["title"] not in denied_parent.text and parent["title"] not in denied_parent.text


@pytest.mark.parametrize("navigation,menu", [(True, True), (True, False), (False, True), (False, False)])
def test_space_root_navigation_and_document_menu_are_independent(
    client, published, reader_space, pg_engine_at_head, monkeypatch, navigation, menu
):
    from bs4 import BeautifulSoup

    from src.artifacts.pages import ArtifactPagesService
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    parent, memberships = reader_space
    with memberships.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_spaces SET navigation_enabled = :enabled WHERE artifact_id = :id"),
            {"enabled": navigation, "id": parent["id"]},
        )
    member = published["artifact"]
    published["repo"].update_settings(member["id"], reader_menu=menu, readership_enabled=True)
    response = client.get(f"/p/{member['share_id']}", params={"space": parent["share_id"]})
    document = BeautifulSoup(response.text, "html.parser")
    assert bool(document.select('nav[aria-label="Breadcrumb"]')) == navigation
    assert bool(document.select('script[src="/_static/reader-menu.js"]')) == menu
    notice = document.select_one('script[src="/_static/read-notice.js"]')
    if menu:
        assert document.select_one('script[src="/_static/reader-menu.js"]')["data-readership"] == "1"
    else:
        assert notice is not None
    pages_repo = ArtifactPagesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: pages_repo)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: pages_repo)
    page = ArtifactPagesService(published["service"], pages_repo).create(
        actor={"id": OWNER}, artifact_id=member["id"], title="Navigation Page", markdown="# Page body"
    )
    page_path = f"/p/{member['share_id']}/pages/{page['id']}"
    ordinary = BeautifulSoup(client.get(page_path).text, "html.parser")
    assert bool(ordinary.select('nav[aria-label="Breadcrumb"]')) == menu
    assert bool(ordinary.select('script[src="/_static/reader-menu.js"]')) == menu
    memberships.enable(member["id"], OWNER)
    with memberships.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_spaces SET navigation_enabled = :enabled WHERE artifact_id = :id"),
            {"enabled": navigation, "id": member["id"]},
        )
        conn.execute(
            sa.text("UPDATE artifact_spaces SET navigation_enabled = :enabled WHERE artifact_id = :id"),
            {"enabled": not navigation, "id": parent["id"]},
        )
    direct = BeautifulSoup(client.get(page_path).text, "html.parser")
    assert bool(direct.select('nav[aria-label="Breadcrumb"]')) == navigation
    assert bool(direct.select('script[src="/_static/reader-menu.js"]')) == menu
    contextual = BeautifulSoup(client.get(page_path, params={"space": parent["share_id"]}).text, "html.parser")
    assert bool(contextual.select('nav[aria-label="Breadcrumb"]')) == (not navigation)
    assert bool(contextual.select('script[src="/_static/reader-menu.js"]')) == menu


def test_a_reader_passage_comment_with_a_page_and_no_version_anchors_on_that_pages_head(
    client, published, reader_space, pg_engine_at_head, monkeypatch
):
    from src.artifacts.pages import ArtifactPagesService
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    member = published["artifact"]
    pages_repo = ArtifactPagesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: pages_repo)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: pages_repo)
    page = ArtifactPagesService(published["service"], pages_repo).create(
        actor={"id": OWNER}, artifact_id=member["id"], title="Appendix", markdown=f"# Appendix\n\n{QUOTE}"
    )
    assert member["head_version"] is not None
    created = client.post(
        f"/p/{member['share_id']}/comments",
        headers=published["commenter"],
        json={"page_id": page["id"], "exact": QUOTE, "body": "which segment?"},
    )
    assert created.status_code == 201, created.text
    with pg_engine_at_head.connect() as conn:
        row = conn.execute(
            sa.text("SELECT page_id, version_number FROM artifact_comment_threads WHERE artifact_id = :id"),
            {"id": member["id"]},
        ).one()
    assert tuple(row) == (page["id"], 1)


def test_html_page_reader_uses_page_versions_and_never_parent_capabilities(
    client, published, reader_space, pg_engine_at_head, monkeypatch
):
    _flow_switch(monkeypatch, True)
    from bs4 import BeautifulSoup

    from src.artifacts.pages import ArtifactPagesService
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    repo = ArtifactPagesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: repo)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: repo)
    service = published["service"]
    pages_service = ArtifactPagesService(service, repo)
    member = published["artifact"]
    published["repo"].update_settings(member["id"], reader_menu=True)
    html_one = "<!doctype html><html><body><h1>Page unique one</h1><script>window.pageProof=1</script></body></html>"
    html_two = "<!doctype html><html><body><h1>Page unique two</h1><script>window.pageProof=2</script></body></html>"
    page = pages_service.create(
        actor={"id": OWNER},
        artifact_id=member["id"],
        title="Visual Page",
        html=html_one,
        markdown_source="# Companion one",
    )
    pages_service.publish(
        actor={"id": OWNER},
        artifact_id=member["id"],
        page_id=page["id"],
        html=html_two,
        markdown_source="# Companion two",
        base_version=1,
    )
    base = f"/p/{member['share_id']}/pages/{page['id']}"
    service.update_settings(actor={"id": OWNER}, artifact_id=member["id"], form_responses=True)
    parent_document = BeautifulSoup(client.get(f"/p/{member['share_id']}").text, "html.parser")
    assert parent_document.select_one('script[src="/_static/agnes-artifact.js"][data-form-responses="1"]') is not None
    response = client.get(base + "/v/1")
    assert response.status_code == 200 and "Page unique one" in response.text and "Page unique two" not in response.text
    assert "sandbox allow-scripts" in response.headers["content-security-policy"]
    assert "allow-same-origin" not in response.headers["content-security-policy"]
    document = BeautifulSoup(response.text, "html.parser")
    menu = document.select_one('script[src="/_static/reader-menu.js"]')
    assert menu["data-page"] == page["id"] and menu["data-version"] == "1"
    assert menu["data-copy-path"] == base
    assert not any(menu.has_attr(name) for name in ("data-ask", "data-discuss", "data-numbers", "data-edit"))
    assert menu["data-may-comment"] == "0"
    assert not menu.has_attr("data-open-comments")
    assert not document.select(
        'script[src="/_static/agnes-artifact.js"],script[data-token],script[data-public-snapshot],script[data-form-responses]'
    )
    assert client.get(base + "/raw?version=1").content == html_one.encode()
    assert client.get(base + "/v/1/raw").content == html_one.encode()
    assert client.get(base + "/export/markdown?version=1").content == b"# Companion one"
    assert client.get(base + "/export/markdown").content == b"# Companion two"
    from tests.test_artifacts_headers import PAGE_CONTENT_ROUTES

    for path in PAGE_CONTENT_ROUTES.values():
        content = client.get(path.format(s=member["share_id"], page=page["id"]))
        assert content.status_code == 200
        assert content.headers["content-security-policy"].startswith("sandbox allow-scripts")
        assert "allow-same-origin" not in content.headers["content-security-policy"]
        if "/export/markdown" in path:
            assert content.content == b"# Companion two"
        else:
            assert ("Page unique one" if "/v/1" in path else "Page unique two") in content.text
    history = client.get(base + "/versions?format=json").json()
    assert [row["number"] for row in history["versions"]] == [2, 1]
    assert history["versions"][1]["url"] == base + "/v/1"
    assert history["versions"][1]["source_type"] == "html"
    index = client.get(f"/p/{member['share_id']}/pages")
    assert base in index.text
    from app.artifacts import reader_auth

    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    previous_viewer = reader_auth._viewer_user
    previous_level = reader_auth.reader_level
    monkeypatch.setattr(
        reader_auth,
        "_viewer_user",
        lambda request, host: (
            {"id": OWNER} if request.headers.get("x-test-user") == OWNER else previous_viewer(request, host)
        ),
    )
    monkeypatch.setattr(
        reader_auth,
        "reader_level",
        lambda user, artifact: "owner" if user.get("id") == OWNER else previous_level(user, artifact),
    )
    managed = client.get(base + "/v/1", headers={"x-test-user": OWNER})
    manage_menu = BeautifulSoup(managed.text, "html.parser").select_one('script[src="/_static/reader-menu.js"]')
    assert parse_qs(urlsplit(manage_menu["data-manage"]).query) == {"page": [page["id"]], "page_version": ["1"]}
    parent, _ = reader_space
    nested = client.get(base, params={"space": parent["share_id"]})
    trail = BeautifulSoup(nested.text, "html.parser").select('nav[aria-label="Breadcrumb"] a')
    assert [link.get_text() for link in trail] == [parent["title"], member["title"]]
    home = client.get(f"/p/{member['share_id']}/pages/home/v/1", follow_redirects=False)
    assert home.headers["location"] == f"/p/{member['share_id']}/v/1"
    from src.artifacts.pages import home_page_id

    canonical_home = client.get(
        f"/p/{member['share_id']}/pages/{home_page_id(member['id'])}/v/1", follow_redirects=False
    )
    assert (
        canonical_home.status_code == home.status_code
        and canonical_home.headers["location"] == home.headers["location"]
    )
    canonical_raw = client.get(
        f"/p/{member['share_id']}/pages/{home_page_id(member['id'])}/raw", follow_redirects=False
    )
    assert canonical_raw.headers["location"] == f"/p/{member['share_id']}/raw"
    alias = "ap_" + "c" * 32
    with repo.engine.begin() as conn:
        repo.add_aliases(conn, member["id"], page["id"], [alias])
    share = member["share_id"]
    for tail, query in (
        ("", ""),
        ("/v/1", ""),
        ("/raw", "?version=1"),
        ("/v/1/raw", ""),
        ("/export/markdown", "?version=1"),
        ("/versions", "?format=json"),
    ):
        moved = client.get(f"/p/{share}/pages/{alias}{tail}{query}", follow_redirects=False)
        assert moved.status_code == 302, tail
        assert moved.headers["location"] == f"/p/{share}/pages/{page['id']}{tail}{query}"
    assert client.get(f"/p/{share}/pages/{alias}/v/1", follow_redirects=True).status_code == 200
    assert moved.headers["cache-control"] == "private, no-store"
    for missing in ("/v/999", "/v/999/raw", "/raw?version=999", "/export/markdown?version=999"):
        assert client.get(f"/p/{share}/pages/{alias}{missing}", follow_redirects=False).status_code == 404, missing
        assert client.get(f"/p/{share}/pages/{page['id']}{missing}", follow_redirects=False).status_code == 404
    repo.trash(member["id"], page["id"], trashed=True)
    assert client.get(f"/p/{share}/pages/{alias}", follow_redirects=False).status_code == 404
    repo.trash(member["id"], page["id"], trashed=False)
    assert client.get(f"/p/{share}/pages/{alias}", follow_redirects=False).status_code == 302
    with monkeypatch.context() as off:
        off.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: False)
        assert client.get(f"/p/{share}/pages/{alias}", follow_redirects=False).status_code == 404
    assert client.get(f"/p/{share}/pages/{alias}", follow_redirects=False).status_code == 302
    other = service.create(
        actor={"id": OWNER},
        title="Other",
        content={"markdown": "# Other"},
        visibility="public",
        instance_audience="shared",
        comments_open=False,
        reader_menu=False,
        password=None,
        design_system_ref=None,
    )
    foreign = client.get(f"/p/{other['share_id']}/pages/{page['id']}", headers={"Accept": "application/json"})
    assert foreign.status_code == 404
    assert client.get(base + "/v/999", headers={"Accept": "application/json"}).status_code == 404
    repo.trash(member["id"], page["id"], trashed=True)
    assert client.get(base, headers={"Accept": "application/json"}).status_code == 404
    repo.trash(member["id"], page["id"], trashed=False)
    service.set_visibility(actor={"id": OWNER}, artifact_id=member["id"], visibility="instance")
    assert client.get(base, headers={"Accept": "application/json"}).status_code == 401
    assert (
        client.get(
            f"/p/{member['share_id']}/pages/{home_page_id(member['id'])}", headers={"Accept": "application/json"}
        ).status_code
        == 401
    )
    monkeypatch.setattr(
        reader_auth,
        "_viewer_user",
        lambda request, host: (
            {"id": "revoked"} if request.headers.get("x-test-user") == "revoked" else previous_viewer(request, host)
        ),
    )
    monkeypatch.setattr(
        reader_auth,
        "reader_level",
        lambda user, artifact: None if user.get("id") == "revoked" else previous_level(user, artifact),
    )
    revoked = {"x-test-user": "revoked", "Accept": "application/json"}
    document = client.get(f"/p/{member['share_id']}", headers=revoked)
    canonical = client.get(f"/p/{member['share_id']}/pages/{home_page_id(member['id'])}", headers=revoked)
    assert document.status_code == 404
    assert canonical.status_code == 404


def _flow_switch(monkeypatch, on: bool) -> None:
    from app import switches

    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: on if name == "artifact_comment_flow" else real_switch(name)
    )


def _passage(client, published, body: str) -> str:
    share = published["artifact"]["share_id"]
    created = client.post(
        f"/p/{share}/comments",
        headers=published["commenter"],
        json={"version": 2, "exact": QUOTE, "body": body},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _menu_tag(client, published, headers=None) -> str:
    share = published["artifact"]["share_id"]
    text = client.get(f"/p/{share}", headers=headers or {}).text
    return text[text.index('<script src="/_static/reader-menu.js"') :]


def test_menu_counts_open_comments(client, published, monkeypatch):
    _flow_switch(monkeypatch, True)
    share = published["artifact"]["share_id"]
    _passage(client, published, "one")
    _passage(client, published, "two")
    closed = _passage(client, published, "three")
    published["service"].set_comment_status(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=published["artifact"]["id"],
        thread_id=closed,
        status="dismissed",
    )
    assert client.get(f"/p/{share}/comments").status_code == 200
    assert 'data-open-comments="2"' in _menu_tag(client, published)


def test_a_failing_comment_read_still_serves_the_document(client, published, monkeypatch):
    from app.api import artifacts_reader

    _flow_switch(monkeypatch, True)
    monkeypatch.setattr(artifacts_reader, "_visible_threads", lambda ctx: (_ for _ in ()).throw(RuntimeError("boom")))
    share = published["artifact"]["share_id"]
    response = client.get(f"/p/{share}")
    assert response.status_code == 200
    assert "data-open-comments" not in _menu_tag(client, published)


def test_menu_count_respects_hidden_comments(client, published, monkeypatch):
    _flow_switch(monkeypatch, True)
    _passage(client, published, "someone else's")
    published["service"].update_settings(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=published["artifact"]["id"],
        comments_visible=False,
    )
    assert 'data-open-comments="0"' in _menu_tag(client, published)


def test_menu_count_leaves_out_form_answers(client, published, monkeypatch):
    _flow_switch(monkeypatch, True)
    published["service"].create_comment(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=published["artifact"]["id"],
        body="answer",
        origin="form",
    )
    assert 'data-open-comments="0"' in _menu_tag(client, published)


def test_page_review_carries_the_comment_flow(client, published, reader_space, pg_engine_at_head, monkeypatch):
    from src.artifacts.pages import ArtifactPagesService
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    member = published["artifact"]
    pages_repo = ArtifactPagesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: pages_repo)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: pages_repo)
    page = ArtifactPagesService(published["service"], pages_repo).create(
        actor={"id": OWNER}, artifact_id=member["id"], title="Appendix", markdown=f"# Appendix\n\n{QUOTE}"
    )
    _flow_switch(monkeypatch, True)
    review = client.get(f"/p/{member['share_id']}/pages/{page['id']}/review", headers=published["commenter"])
    assert review.status_code == 200, review.text
    assert 'data-comment-flow="1"' in review.text
    assert f'data-page="{page["id"]}"' in review.text


def test_menu_count_absent_when_switch_off(client, published, monkeypatch):
    _flow_switch(monkeypatch, False)
    _passage(client, published, "one")
    assert "data-open-comments" not in _menu_tag(client, published)


def test_menu_count_absent_when_comment_row_is_hidden(client, published, monkeypatch):
    _flow_switch(monkeypatch, True)
    _passage(client, published, "one")
    published["service"].update_settings(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=published["artifact"]["id"],
        reader_menu_hidden=["comment"],
    )
    tag = _menu_tag(client, published)
    assert 'data-hide="comment"' in tag
    assert "data-open-comments" not in tag


WORKBOOK_V1 = b"PK\x03\x04 first workbook"
WORKBOOK_V2 = b"PK\x03\x04 second workbook"
SHEET_HTML = "<!DOCTYPE html><html><body><table><tr><td>42</td></tr></table></body></html>"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
JSON = {"accept": "application/json"}


@pytest.fixture
def sheet(published):
    svc = published["service"]
    created = svc.create(
        actor={"id": OWNER},
        title="Budget 2027",
        content={"sheet": {"workbook": WORKBOOK_V1, "html": SHEET_HTML}},
        content_kind="sheet",
        visibility="public",
        instance_audience="shared",
        comments_open=False,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    svc.submit_version(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=created["id"],
        content={"sheet": {"workbook": WORKBOOK_V2, "html": SHEET_HTML}},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    return published["repo"].get(created["id"])


@pytest.fixture
def stream_mode(monkeypatch):
    monkeypatch.setattr("app.instance_config.effective_download_mode", lambda store=None: "stream")


def test_a_reader_downloads_the_workbook_of_the_head_version(client, published, sheet, stream_mode):
    response = client.get(f"/p/{sheet['share_id']}/sheet.xlsx")
    assert response.status_code == 200
    assert response.content == WORKBOOK_V2 == published["service"].read_workbook(sheet["id"], 2)
    assert response.headers["content-type"] == XLSX
    assert response.headers["content-disposition"] == 'attachment; filename="Budget-2027-v2.xlsx"'
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_the_redirect_mode_presigns_the_workbook_of_the_served_version(client, published, sheet):
    from src.artifacts.service import PRESIGN_TTL_SECONDS

    response = client.get(f"/p/{sheet['share_id']}/sheet.xlsx", follow_redirects=False)
    assert response.status_code == 302
    version = published["repo"].get_version(sheet["id"], 2)
    assert response.headers["location"] == published["store"].presign_get(version["workbook_key"], PRESIGN_TTL_SECONDS)


def test_the_download_follows_a_pin_and_a_named_version(client, published, sheet, stream_mode):
    share = sheet["share_id"]
    published["service"].set_head(
        actor={"id": OWNER, "level": "owner"}, artifact_id=sheet["id"], mode="pinned", number=1
    )
    assert client.get(f"/p/{share}/sheet.xlsx").content == WORKBOOK_V1
    named = client.get(f"/p/{share}/sheet.xlsx?v=2")
    assert named.content == WORKBOOK_V2
    assert named.headers["content-disposition"].endswith('-v2.xlsx"')
    missing = client.get(f"/p/{share}/sheet.xlsx?v=99", headers=JSON)
    assert missing.status_code == 404
    assert missing.json() == client.get(f"/p/{share}/export/markdown?v=99", headers=JSON).json()


def test_a_document_has_no_workbook_and_a_sheet_has_no_source(client, published, sheet, stream_mode):
    document = client.get(f"/p/{published['artifact']['share_id']}/sheet.xlsx", headers=JSON)
    assert (document.status_code, document.json()["error"]) == (404, "no_workbook")
    source = client.get(f"/p/{sheet['share_id']}/source", headers=JSON)
    assert (source.status_code, source.json()["error"]) == (404, "no_source")
    markdown = client.get(f"/p/{sheet['share_id']}/export/markdown")
    assert markdown.status_code == 200 and "42" in markdown.text


@pytest.mark.parametrize("mode", ["stream", "redirect"])
def test_a_locked_sheet_refuses_the_download_exactly_as_raw(client, published, sheet, monkeypatch, mode):
    monkeypatch.setattr("app.instance_config.effective_download_mode", lambda store=None: mode)
    published["service"].set_password(actor={"id": OWNER}, artifact_id=sheet["id"], password="sheet-secret")
    share = sheet["share_id"]
    raw = client.get(f"/p/{share}/raw?download=1", headers=JSON, follow_redirects=False)
    xlsx = client.get(f"/p/{share}/sheet.xlsx", headers=JSON, follow_redirects=False)
    assert raw.status_code in (401, 403)
    assert (xlsx.status_code, xlsx.json()) == (raw.status_code, raw.json())


def test_the_download_never_reads_past_the_published_version(client, published, sheet, stream_mode, monkeypatch):
    real = published["service"].stream_workbook
    served: list[tuple[str, int]] = []

    def _spy(artifact_id, version_number):
        served.append((artifact_id, version_number))
        return real(artifact_id, version_number)

    monkeypatch.setattr(published["service"], "stream_workbook", _spy)
    response = client.get(f"/p/{sheet['share_id']}/sheet.xlsx")
    assert served == [(sheet["id"], 2)]
    assert response.content == published["service"].read_workbook(sheet["id"], 2)


def test_the_workbook_is_read_from_the_store_only_once_the_download_is_admitted(
    client, published, sheet, stream_mode, monkeypatch
):
    """Security (R15, R34): waiting downloads hold at most one chunk each, like /raw."""
    from app.api import artifacts_reader
    from src.artifacts import service as service_module

    store = published["store"]
    state = {"admitted": False, "early": 0}

    class Gate:
        async def acquire(self) -> None:
            state["admitted"] = True

        def release(self) -> None:
            state["admitted"] = False

    real_get, real_iter = store.get_bytes, store.iter_bytes

    def get_bytes(key):
        data = real_get(key)
        if not state["admitted"]:
            state["early"] += len(data or b"")
        return data

    def iter_bytes(key, chunk_size=1 << 20):
        for chunk in real_iter(key, chunk_size):
            if not state["admitted"]:
                state["early"] += len(chunk)
            yield chunk

    monkeypatch.setattr(service_module, "STREAM_CHUNK_BYTES", 4)
    monkeypatch.setattr(artifacts_reader, "_stream_semaphore", lambda: Gate())
    monkeypatch.setattr(store, "get_bytes", get_bytes)
    monkeypatch.setattr(store, "iter_bytes", iter_bytes)
    response = client.get(f"/p/{sheet['share_id']}/sheet.xlsx")
    assert response.content == WORKBOOK_V2
    assert state["early"] <= 4 < len(WORKBOOK_V2)


def test_the_download_keeps_working_with_the_sheets_switch_off(client, sheet, stream_mode, monkeypatch):
    from app import switches

    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: False if name == "artifact_sheets" else real_switch(name)
    )
    assert client.get(f"/p/{sheet['share_id']}/sheet.xlsx").content == WORKBOOK_V2


def _tag_of(client, share: str, path: str = "", headers=None) -> str:
    text = client.get(f"/p/{share}{path}", headers=headers or {}).text
    return text[text.index('<script src="/_static/reader-menu.js"') :].split("</script>", 1)[0]


def test_the_menu_offers_the_xlsx_download_only_on_a_sheet(client, published, sheet):
    assert 'data-xlsx="1"' in _tag_of(client, sheet["share_id"])
    assert 'data-xlsx="1"' in _tag_of(client, sheet["share_id"], "/v/1")
    assert "data-xlsx" not in _tag_of(client, published["artifact"]["share_id"])


@pytest.mark.parametrize("on", [True, False])
def test_a_manager_edits_a_sheet_in_the_sheet_editor_only_while_the_switch_is_on(
    client, published, sheet, monkeypatch, on
):
    from app import switches
    from app.artifacts import reader_auth

    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    monkeypatch.setattr(reader_auth, "reader_level", lambda user, pub: "manage")
    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: on if name == "artifact_sheets" else False if name == "artifact_web_editor" else real_switch(name),
    )
    tag = _tag_of(client, sheet["share_id"], headers=published["commenter"])
    if on:
        assert f'data-edit="https://agnes.example.com/artifacts/sheet/{sheet["id"]}"' in tag
    else:
        assert "data-edit=" not in tag


@pytest.mark.parametrize(
    ("on", "status", "redesign", "expected"),
    [
        (True, "draft", False, ("edit", "sheet")),
        (True, "final", False, ("final", "sheet")),
        (True, "final", True, ("edit", "sheet")),
        (False, "draft", False, None),
    ],
)
def test_edit_entry_routes_a_sheet_to_the_sheet_editor(monkeypatch, on, status, redesign, expected):
    from app import switches
    from app.artifacts.edit_entry import edit_entry, sheet_editor_path

    flags = {"artifact_sheets": on, "artifact_settings_redesign": redesign, "artifact_status": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags.get(name, False))
    artifact = {"id": "art_1", "share_id": "art_1", "title": "Budget", "status": status, "content_kind": "sheet"}
    entry = edit_entry(None, {"id": OWNER}, artifact, "manage")
    assert (None if entry is None else (entry.state, entry.route)) == expected
    assert entry is None or entry.agnes_url is None
    assert edit_entry(None, {"id": OWNER}, artifact, "read") is None
    assert sheet_editor_path("art_1") == "/artifacts/sheet/art_1"
