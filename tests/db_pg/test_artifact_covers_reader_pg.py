from __future__ import annotations

import base64
import re
from io import BytesIO

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from PIL import Image

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg.test_issue_reports_pg import REPO_ROOT

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
OWNER = "covers-owner"
VIEWER = {"x-test-user": OWNER}


def _upgrade(pg_engine) -> None:
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)


def _image_url(color=(30, 90, 200)) -> str:
    buffer = BytesIO()
    Image.new("RGB", (900, 500), color).save(buffer, format="PNG")
    return f"data:image/png;base64,{base64.b64encode(buffer.getvalue()).decode()}"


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
def world(pg_engine, config, monkeypatch):
    from app.artifacts import reader_auth
    from app.instance_config import artifacts_limits
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES (:id, :e, :n, now()) ON CONFLICT DO NOTHING"
            ),
            {"id": OWNER, "e": "covers-owner@example.com", "n": "Dana Owner"},
        )

    repo = ArtifactsPgRepository(pg_engine)
    comments = ArtifactCommentsPgRepository(pg_engine)
    store = FakeObjectStore()
    svc = ArtifactsService(
        repo=repo,
        comments_repo=comments,
        store=store,
        limits=artifacts_limits(),
        config=config,
        design_systems_repo=DesignSystemsPgRepository(pg_engine),
    )

    def make(*, visibility="public", password=None, title=None, html=None) -> dict:
        content = {"html": html} if html else {"markdown": "# Quarterly report\n\nRevenue grew by eleven percent.\n"}
        return svc.create(
            actor={"id": OWNER},
            title=title,
            content=content,
            visibility=visibility,
            instance_audience="shared",
            comments_open=False,
            reader_menu=True,
            password=password,
            design_system_ref=None,
            summary="Revenue grew by eleven percent.",
        )

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.artifact_comments_repo", lambda: comments)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)
    monkeypatch.setattr(
        reader_auth,
        "_viewer_user",
        lambda request, host: {"id": OWNER, "name": "Dana"} if request.headers.get("x-test-user") == OWNER else None,
    )
    monkeypatch.setattr(reader_auth, "reader_level", lambda user, pub: "owner")
    return {"svc": svc, "repo": repo, "store": store, "make": make, "config": config}


@pytest.fixture
def client(shared_app, world, tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=BASE_URL)


def _set_author_cover(world, artifact) -> None:
    world["svc"].set_cover(
        artifact_id=artifact["id"], actor={"id": OWNER, "level": "owner"}, image_data_url=_image_url()
    )


def _meta(html: str, name: str) -> str | None:
    attribute = "name" if name.startswith("twitter:") else "property"
    match = re.search(rf'<meta {attribute}="{re.escape(name)}" content="([^"]*)">', html)
    return match.group(1) if match else None


def test_public_cover_serves_the_generated_card(client, world):
    artifact = world["make"]()
    response = client.get(f"/p/{artifact['share_id']}/cover.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert Image.open(BytesIO(response.content)).size == (1200, 630)


def test_cover_serves_the_real_content_type_whatever_the_extension(client, world):
    artifact = world["make"]()
    _set_author_cover(world, artifact)
    for ext in ("jpg", "png"):
        response = client.get(f"/p/{artifact['share_id']}/cover.{ext}")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "no-store"


def test_unknown_extension_is_a_404(client, world):
    artifact = world["make"]()
    assert client.get(f"/p/{artifact['share_id']}/cover.gif").status_code == 404
    assert client.get(f"/p/{artifact['share_id']}/cover.svg").status_code == 404


def test_cover_of_an_unknown_link_is_a_404(client, world):
    assert client.get("/p/nosuchshare/cover.png").status_code == 404


def test_cover_of_an_instance_only_artifact_is_a_404_not_a_sign_in(client, world):
    artifact = world["make"](visibility="instance")
    response = client.get(f"/p/{artifact['share_id']}/cover.png", follow_redirects=False)
    assert response.status_code == 404
    assert "location" not in response.headers


def test_cover_of_a_password_artifact_is_a_404_for_a_stranger(client, world):
    artifact = world["make"](password="open-sesame")
    response = client.get(f"/p/{artifact['share_id']}/cover.png", follow_redirects=False)
    assert response.status_code == 404
    assert "location" not in response.headers


def test_cover_of_a_trashed_artifact_is_a_404(client, world):
    artifact = world["make"]()
    world["svc"].trash(actor={"id": OWNER, "level": "owner"}, artifact_id=artifact["id"])
    assert client.get(f"/p/{artifact['share_id']}/cover.png").status_code == 404


def test_cover_is_a_404_when_external_access_is_denied(client, world):
    artifact = world["make"]()
    world["config"]["external_access"] = "deny"
    assert client.get(f"/p/{artifact['share_id']}/cover.png", follow_redirects=False).status_code == 404


def test_signed_in_reader_gets_the_cover_of_an_instance_artifact(client, world):
    artifact = world["make"](visibility="instance")
    response = client.get(f"/p/{artifact['share_id']}/cover.png", headers=VIEWER)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


def test_editor_bypasses_the_password_for_the_cover(client, world):
    artifact = world["make"](password="open-sesame")
    assert client.get(f"/p/{artifact['share_id']}/cover.png", headers=VIEWER).status_code == 200


def test_preview_tags_on_a_public_document_without_a_password(client, world):
    artifact = world["make"]()
    share = artifact["share_id"]
    html = client.get(f"/p/{share}").text

    assert _meta(html, "og:title") == "Quarterly report"
    assert _meta(html, "og:description") == "Revenue grew by eleven percent."
    assert _meta(html, "og:url") == f"https://{HOST}/p/{share}"
    assert _meta(html, "og:type") == "article"
    assert _meta(html, "og:image:width") == "1200"
    assert _meta(html, "og:image:height") == "630"
    assert _meta(html, "og:image:type") == "image/png"
    assert _meta(html, "twitter:card") == "summary_large_image"
    image = _meta(html, "og:image")
    assert image is not None
    assert image.startswith(f"https://{HOST}/p/{share}/cover.png?h=")
    assert _meta(html, "twitter:image") == image
    assert _meta(html, "og:site_name")


def test_preview_tags_come_first_in_the_head(client, world):
    artifact = world["make"]()
    html = client.get(f"/p/{artifact['share_id']}").text
    head = html.index("<head>") if "<head>" in html else html.lower().index("<head")
    first_tag = html.index('<meta property="og:title"')
    assert first_tag > head
    title_at = html.find("<title")
    assert title_at == -1 or first_tag < title_at
    assert first_tag < html.index("agnes:artifact")


def test_preview_image_url_is_the_author_cover_when_there_is_one(client, world):
    artifact = world["make"]()
    _set_author_cover(world, artifact)
    html = client.get(f"/p/{artifact['share_id']}").text
    assert _meta(html, "og:image").startswith(f"https://{HOST}/p/{artifact['share_id']}/cover.jpg?h=")
    assert _meta(html, "og:image:type") == "image/jpeg"


def test_preview_values_are_html_escaped(client, world):
    artifact = world["make"](title='Tom & "Jerry" <b>x</b>')
    html = client.get(f"/p/{artifact['share_id']}").text
    assert 'content="Tom &amp; &quot;Jerry&quot; &lt;b&gt;x&lt;/b&gt;"' in html
    assert '<meta property="og:title" content="Tom & ' not in html


def test_preview_url_uses_the_configured_origin_not_the_request_host(client, world):
    artifact = world["make"]()
    html = client.get(f"/p/{artifact['share_id']}", headers={"x-forwarded-host": "evil.example.net"}).text
    assert "evil.example.net" not in html
    assert _meta(html, "og:url").startswith(f"https://{HOST}/")


def test_no_preview_tags_on_a_password_protected_document(client, world):
    artifact = world["make"](password="open-sesame")
    anonymous = client.get(f"/p/{artifact['share_id']}")
    assert "og:image" not in anonymous.text
    editor = client.get(f"/p/{artifact['share_id']}", headers=VIEWER)
    assert editor.status_code == 200
    assert "Quarterly report" in editor.text
    assert "og:image" not in editor.text


def test_no_preview_tags_on_an_instance_only_document(client, world):
    artifact = world["make"](visibility="instance")
    html = client.get(f"/p/{artifact['share_id']}", headers=VIEWER).text
    assert "Quarterly report" in html
    assert "og:image" not in html


def test_no_preview_tags_when_external_access_is_denied(client, world):
    artifact = world["make"]()
    world["config"]["external_access"] = "deny"
    html = client.get(f"/p/{artifact['share_id']}", headers=VIEWER).text
    assert "Quarterly report" in html
    assert "og:image" not in html


def test_no_preview_tags_on_the_challenge_pages(client, world):
    private = world["make"](visibility="instance")
    protected = world["make"](password="open-sesame")
    for artifact in (private, protected):
        response = client.get(f"/p/{artifact['share_id']}", follow_redirects=False)
        assert 'property="og:' not in response.text


def test_no_preview_tags_on_a_numbered_version_or_raw(client, world):
    artifact = world["make"]()
    share = artifact["share_id"]
    assert "og:image" not in client.get(f"/p/{share}/v/1").text
    assert "og:image" not in client.get(f"/p/{share}/raw").text


def test_anonymous_read_matrix():
    from app.api.artifacts_reader import _anonymous_may_read

    public = {"visibility": "public", "status": "draft", "head_version": 1, "password_hash": None}
    assert _anonymous_may_read(public) is True
    assert _anonymous_may_read({**public, "visibility": "instance"}) is False
    assert _anonymous_may_read({**public, "status": "trashed"}) is False
    assert _anonymous_may_read({**public, "head_version": None}) is False


def test_anonymous_read_needs_no_active_password(world):
    from app.api.artifacts_reader import _anonymous_may_read
    from src.artifacts.secrets import hash_secret

    public = {"visibility": "public", "status": "draft", "head_version": 1}
    assert _anonymous_may_read({**public, "password_hash": hash_secret("pw")}) is False
    assert _anonymous_may_read({**public, "password_hash": None}) is True


def test_anonymous_read_follows_external_access(world):
    from app.api.artifacts_reader import _anonymous_may_read

    public = {"visibility": "public", "status": "draft", "head_version": 1, "password_hash": None}
    world["config"]["external_access"] = "deny"
    assert _anonymous_may_read(public) is False


def test_extracted_cover_is_served_on_the_reader_host(client, world):
    html = (
        f'<!doctype html><html><head><title>Deck</title><meta property="og:image" content="{_image_url()}">'
        "</head><body><h1>Deck</h1></body></html>"
    )
    artifact = world["make"](html=html)
    response = client.get(f"/p/{artifact['share_id']}/cover.jpg")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert Image.open(BytesIO(response.content)).size == (1200, 630)
    page = client.get(f"/p/{artifact['share_id']}").text
    assert page.index('<meta property="og:image" content="https://') < page.index("data:image/png")
