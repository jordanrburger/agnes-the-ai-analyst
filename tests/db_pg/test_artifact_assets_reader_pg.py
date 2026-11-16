from __future__ import annotations

import re
import threading
import time
import types
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from src.artifacts import assets as asset_service
from src.artifacts.errors import UnknownAsset
from src.artifacts.pages import home_page_id
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
OWNER = "assets-reader-owner"
READER = "assets-reader-viewer"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 2
HTML_AS_PNG = b"<!doctype html><script>alert(document.domain)</script>"
SVG = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"
GIF_JS = b"GIF89a/*" + b"\x00" * 8 + b"*/=1;alert(document.domain);//"
OWNER_ACTOR = {"id": OWNER, "level": "owner"}
EDITOR_ACTOR = {"id": OWNER, "level": "manage"}


def _png(seed: int) -> bytes:
    return PNG + seed.to_bytes(4, "big")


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
def world(pg_engine_at_head, config, monkeypatch):
    from app import switches
    from app.artifacts import asset_delivery, reader_auth
    from app.instance_config import artifacts_limits
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_assets_pg import ArtifactAssetsPgRepository
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from src.repositories.artifact_access_ends_pg import ArtifactAccessEndsPgRepository
    from src.repositories.artifact_guests_pg import ArtifactGuestsPgRepository
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository
    from src.repositories.artifact_spaces_pg import ArtifactSpacesPgRepository
    from src.repositories.artifact_working_copies_pg import ArtifactWorkingCopiesPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    state = {"knowledge": True, "alive": True, "guests": False, "levels": {OWNER: "owner", READER: "read"}}
    real_switch = switches.switch_value

    def switch(name):
        if name == "artifact_knowledge_spaces":
            return state["knowledge"]
        if name in ("artifact_guests", "artifact_guests_enabled"):
            return state["guests"]
        if name == "artifact_space_reader":
            return True
        return real_switch(name)

    monkeypatch.setattr(switches, "switch_value", switch)
    with pg_engine_at_head.begin() as conn:
        for uid in (OWNER, READER):
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, name, created_at) VALUES (:id, :e, :n, now()) ON CONFLICT DO NOTHING"
                ),
                {"id": uid, "e": f"{uid}@example.com", "n": uid},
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
    assets = ArtifactAssetsPgRepository(pg_engine_at_head)
    pages_repo = ArtifactPagesPgRepository(pg_engine_at_head)
    working_copies = ArtifactWorkingCopiesPgRepository(pg_engine_at_head)
    spaces = ArtifactSpacesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_spaces_repo", lambda: spaces)
    guest_repo = ArtifactGuestsPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_guests_repo", lambda: guest_repo)
    access_ends = ArtifactAccessEndsPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_access_ends_repo", lambda: access_ends)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.artifact_comments_repo", lambda: comments)
    monkeypatch.setattr("src.repositories.artifact_assets_repo", lambda: assets)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: pages_repo)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: pages_repo)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)
    session = types.SimpleNamespace(view_as=False, issued_ms=1, expires_s=0, reader_session_id="rs", origin=None)
    monkeypatch.setattr(
        reader_auth,
        "_viewer_user",
        lambda request, host: (
            {"id": request.headers["x-test-user"], "name": "Reader"}
            if request.headers.get("x-test-user") in state["levels"]
            else None
        ),
    )
    monkeypatch.setattr(
        reader_auth, "_current_session", lambda request, host: session if request.headers.get("x-test-user") else None
    )
    monkeypatch.setattr(reader_auth, "_session_admin", lambda current: "")
    monkeypatch.setattr(reader_auth, "reader_level", lambda user, pub: state["levels"].get(user["id"]))
    monkeypatch.setattr(reader_auth, "_binding_holds", lambda claims, subject: state["alive"])
    monkeypatch.setattr(
        asset_delivery, "_account", lambda subject: {"id": subject} if subject in state["levels"] else None
    )

    def make(*, visibility="public") -> dict:
        return svc.create(
            actor={"id": OWNER},
            title=None,
            content={"markdown": "# Report\n\nRevenue grew.\n"},
            visibility=visibility,
            instance_audience="shared",
            comments_open=False,
            reader_menu=True,
            password=None,
            design_system_ref=None,
            summary="Revenue grew.",
        )

    return {
        "svc": svc,
        "repo": repo,
        "assets": assets,
        "store": store,
        "make": make,
        "state": state,
        "engine": pg_engine_at_head,
        "pages": ArtifactPagesService(svc, pages_repo),
        "working_copies": working_copies,
    }


@pytest.fixture
def client(shared_app, world, tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=BASE_URL)


def put(world, artifact_id: str, data: bytes, name: str | None = None) -> str:
    spool = asset_service.AssetSpool(10**9)
    spool.write(data)
    try:
        row, _ = asset_service.upload(
            artifact_id=artifact_id,
            actor_id=OWNER,
            spool=spool,
            filename=name,
            authorize=lambda *_: None,
            store=world["store"],
            assets=world["assets"],
        )
    finally:
        spool.discard()
    return row["sha256"]


def publish(world, artifact_id: str, markdown: str, base: int, **extra) -> dict:
    return world["svc"].submit_version(
        actor=OWNER_ACTOR,
        artifact_id=artifact_id,
        content={"markdown": markdown},
        note=None,
        base_version=base,
        title=None,
        design_system_ref=None,
        **extra,
    )


def sql(world, statement: str, **params):
    with world["engine"].begin() as conn:
        result = conn.execute(sa.text(statement), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def asset_row(world, artifact_id: str, sha256: str) -> dict:
    return world["assets"].get(artifact_id, sha256)


def refs_of(world, artifact_id: str, sha256: str) -> list[dict]:
    return sql(
        world,
        "SELECT holder_kind, holder_id, revision FROM artifact_asset_refs WHERE artifact_id = :a AND sha256 = :s",
        a=artifact_id,
        s=sha256,
    )


def stable(response) -> tuple:
    headers = {k: v for k, v in response.headers.items() if k != "x-request-id"}
    return response.status_code, headers, response.content


def urls_in(html: str) -> dict[str, str]:
    return {
        sha: f"/p/{share}/assets/{sha}?t={token}"
        for share, sha, token in re.findall(r"/p/([^/\"'?]+)/assets/([0-9a-f]{64})\?t=([^\"'&<>\s]+)", html)
    }


def published(world, data: bytes = PNG, *, visibility="public", name: str | None = None) -> tuple[dict, str]:
    artifact = world["make"](visibility=visibility)
    sha = put(world, artifact["id"], data, name)
    publish(world, artifact["id"], f"# Report\n\n![chart](agnes-asset:{sha})\n", 1)
    return world["repo"].get(artifact["id"]), sha


def signed(world, client, artifact: dict, sha: str, **headers) -> str:
    response = client.get(f"/p/{artifact['share_id']}", headers=headers)
    assert response.status_code == 200, response.text
    found = urls_in(response.text)
    assert sha in found, response.text
    return found[sha]


def test_publishing_records_refs_and_refuses_what_is_not_a_stored_ready_asset(world):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    version = publish(world, aid, f"# Report\n\n![chart](agnes-asset:{sha})\n", 1)
    assert refs_of(world, aid, sha) == [
        {"holder_kind": "revision", "holder_id": home_page_id(aid), "revision": version["number"]}
    ]
    assert asset_row(world, aid, sha)["unused_since"] is None
    world["assets"].reserve(
        aid,
        "7" * 64,
        size=3,
        media_type="image/png",
        media_class="image",
        filename=None,
        actor=OWNER,
        holder="upload:x",
        max_bytes=10**9,
        max_count=100,
        pending_ttl_s=1800,
        lease_ttl_s=60,
    )
    for marker in ("9" * 64, "7" * 64, "XYZ", sha[:-1]):
        with pytest.raises(UnknownAsset) as refused:
            publish(world, aid, f"![x](agnes-asset:{marker})", version["number"])
        assert refused.value.code == "unknown_asset" and refused.value.status == 422
    assert len(world["repo"].list_versions(aid)) == 2
    world["state"]["knowledge"] = False
    off = publish(world, aid, f"![x](agnes-asset:{'9' * 64})", version["number"])
    assert refs_of(world, aid, "9" * 64) == [] and off["state"] == "live"


def test_every_reading_surface_gets_signed_urls_and_every_source_surface_keeps_markers(world, client):
    artifact, sha = published(world)
    share = artifact["share_id"]
    for path in (f"/p/{share}", f"/p/{share}/v/2", f"/p/{share}/review/frame?v=2"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert sha in urls_in(response.text), path
        assert "agnes-asset:" not in response.text, path
    source = f"{BASE_URL}/p/{share}/assets/"
    for path in (f"/p/{share}", f"/p/{share}/v/2", f"/p/{share}/review/frame?v=2"):
        policy = client.get(path).headers["content-security-policy"]
        assert f"img-src data: blob: {source};" in policy and f"media-src data: blob: {source};" in policy, path
        assert f"img-src data: blob: {BASE_URL};" not in policy
    for path in (f"/p/{share}/raw", f"/p/{share}/v/2?raw=1", f"/p/{share}/source", f"/p/{share}/export/markdown"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert f"agnes-asset:{sha}" in response.text and "?t=" not in response.text, path
    untouched = client.get(f"/p/{share}/v/1")
    assert "/assets/" not in untouched.text


def test_a_signed_url_serves_the_stored_bytes_with_the_pinned_headers(world, client):
    artifact, sha = published(world)
    url = signed(world, client, artifact, sha)
    got = client.get(url)
    assert got.status_code == 200 and got.content == PNG
    assert got.headers["content-type"] == "image/png"
    assert got.headers["content-length"] == str(len(PNG))
    assert got.headers["accept-ranges"] == "bytes"
    assert got.headers["etag"] == f'"{sha}"'
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["referrer-policy"] == "no-referrer"
    assert got.headers["cache-control"] == "private, no-store"
    assert got.headers["content-security-policy"].startswith("sandbox;")
    assert "content-disposition" not in got.headers
    head = client.head(url)
    assert head.status_code == 200 and head.content == b""
    assert head.headers["content-length"] == str(len(PNG)) and head.headers["content-type"] == "image/png"


def test_range_requests_follow_rfc_9110(world, client):
    artifact, sha = published(world)
    url = signed(world, client, artifact, sha)
    total = len(PNG)
    first = client.get(url, headers={"range": "bytes=0-0"})
    assert first.status_code == 206 and first.content == PNG[:1]
    assert first.headers["content-range"] == f"bytes 0-0/{total}" and first.headers["content-length"] == "1"
    opened = client.get(url, headers={"range": "bytes=100-"})
    assert opened.status_code == 206 and opened.content == PNG[100:]
    assert opened.headers["content-range"] == f"bytes 100-{total - 1}/{total}"
    suffix = client.get(url, headers={"range": "bytes=-50"})
    assert suffix.status_code == 206 and suffix.content == PNG[-50:]
    past = client.get(url, headers={"range": f"bytes={total}-"})
    assert past.status_code == 416 and past.headers["content-range"] == f"bytes */{total}"
    assert past.headers["cache-control"] == "private, no-store"
    many = client.get(url, headers={"range": "bytes=0-1,5-9"})
    assert many.status_code == 200 and many.content == PNG
    stale = client.get(url, headers={"range": "bytes=0-9", "if-range": '"' + "0" * 64 + '"'})
    assert stale.status_code == 200 and stale.content == PNG
    fresh = client.get(url, headers={"range": "bytes=0-9", "if-range": f'"{sha}"'})
    assert fresh.status_code == 206 and fresh.content == PNG[:10]
    probe = client.head(url, headers={"range": "bytes=10-19"})
    assert probe.status_code == 200 and probe.content == b"" and "content-range" not in probe.headers
    assert probe.headers["content-length"] == str(total)
    ignored = client.head(url, headers={"range": f"bytes={total}-", "if-range": '"x"'})
    assert ignored.status_code == 200 and ignored.headers["content-length"] == str(total)


def test_polyglot_and_html_typed_as_files_never_render_inline(world, client):
    artifact = world["make"]()
    aid = artifact["id"]
    html_sha = put(world, aid, HTML_AS_PNG, "photo.png")
    svg_sha = put(world, aid, SVG, 'a"b.svg')
    gif_sha = put(world, aid, GIF_JS, "poly.gif")
    publish(
        world,
        aid,
        f"![a](agnes-asset:{html_sha})\n\n![b](agnes-asset:{svg_sha})\n\n![c](agnes-asset:{gif_sha})\n\n"
        f"[d](agnes-asset:{html_sha})\n",
        1,
    )
    found = urls_in(client.get(f"/p/{artifact['share_id']}").text)
    for sha in (html_sha, svg_sha):
        response = client.get(found[sha])
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.headers["content-disposition"].startswith("attachment; filename=")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-security-policy"].startswith("sandbox;")
    assert 'filename="a_b.svg"' in client.get(found[svg_sha]).headers["content-disposition"]
    poly = client.get(found[gif_sha])
    assert poly.headers["content-type"] == "image/gif" and poly.headers["x-content-type-options"] == "nosniff"
    inside = client.get(found[gif_sha], headers={"range": "bytes=8-"})
    assert inside.status_code == 206 and inside.headers["content-type"] == "image/gif"
    assert "content-disposition" not in inside.headers


def test_a_token_for_another_hash_or_garbage_is_the_same_empty_404_as_an_unknown_hash(world, client):
    artifact = world["make"]()
    aid = artifact["id"]
    first, second = put(world, aid, _png(1)), put(world, aid, _png(2))
    publish(world, aid, f"![a](agnes-asset:{first})\n\n![b](agnes-asset:{second})\n", 1)
    share = artifact["share_id"]
    found = urls_in(client.get(f"/p/{share}").text)
    token = found[first].split("?t=")[1]
    swapped = client.get(f"/p/{share}/assets/{second}?t={token}")
    garbage = client.get(f"/p/{share}/assets/{second}?t=not-a-token")
    unknown = client.get(f"/p/{share}/assets/{'9' * 64}?t={token}")
    malformed = client.get(f"/p/{share}/assets/{'Z' * 64}?t={token}")
    for refused in (swapped, garbage, unknown, malformed):
        assert refused.status_code == 404 and refused.content == b""
        assert stable(refused) == stable(swapped)
    assert client.get(found[first]).status_code == 200


def test_direct_open_needs_a_reference_and_only_editors_read_unreferenced_ready_assets(world, client):
    artifact = world["make"]()
    aid, share = artifact["id"], artifact["share_id"]
    sha = put(world, aid, PNG)
    path = f"/p/{share}/assets/{sha}"
    owner, reader = {"x-test-user": OWNER}, {"x-test-user": READER}
    assert client.get(path).status_code == 404
    assert client.get(path, headers=reader).status_code == 404
    editor = client.get(path, headers=owner)
    assert editor.status_code == 200 and editor.content == PNG
    pending = world["assets"].reserve(
        aid,
        "8" * 64,
        size=3,
        media_type="image/png",
        media_class="image",
        filename=None,
        actor=OWNER,
        holder="upload:x",
        max_bytes=10**9,
        max_count=100,
        pending_ttl_s=1800,
        lease_ttl_s=60,
    )
    assert pending[0] == "created"
    assert client.get(f"/p/{share}/assets/{'8' * 64}", headers=owner).status_code == 404
    publish(world, aid, f"![chart](agnes-asset:{sha})\n", 1)
    assert client.get(path, headers=reader).content == PNG
    assert client.get(path).content == PNG


def test_head_range_and_416_answer_unknown_and_known_unreferenced_hashes_alike(world, client):
    artifact = world["make"]()
    aid, share = artifact["id"], artifact["share_id"]
    known = put(world, aid, PNG)
    reader = {"x-test-user": READER}
    outcomes = []
    for sha in (known, "9" * 64):
        for method, headers in (
            ("GET", {}),
            ("HEAD", {}),
            ("GET", {"range": "bytes=999999-"}),
            ("GET", {"range": "bytes=0-0"}),
            ("HEAD", {"range": "bytes=999999-"}),
        ):
            response = client.request(method, f"/p/{share}/assets/{sha}", headers={**reader, **headers})
            outcomes.append(stable(response))
    assert len({repr(item) for item in outcomes}) == 1
    assert outcomes[0][0] == 404 and outcomes[0][2] == b""


def test_a_password_set_after_minting_ends_every_token(world, client):
    artifact, sha = published(world)
    url = signed(world, client, artifact, sha)
    assert client.get(url).status_code == 200
    world["svc"].set_password(actor=OWNER_ACTOR, artifact_id=artifact["id"], password="correct horse battery")
    refused = client.get(url)
    assert refused.status_code == 404 and refused.content == b""
    assert client.get(f"/p/{artifact['share_id']}/assets/{sha}").status_code == 404


def test_revoked_access_ends_tokens_before_they_expire(world, client):
    artifact, sha = published(world)
    reader = {"x-test-user": READER}
    signed_in = signed(world, client, artifact, sha, **reader)
    anonymous = signed(world, client, artifact, sha)
    assert client.get(signed_in).status_code == 200 and client.get(anonymous).status_code == 200
    world["state"]["alive"] = False
    assert client.get(signed_in).status_code == 404
    assert client.get(anonymous).status_code == 200
    world["state"]["alive"] = True
    world["state"]["levels"][READER] = None
    assert client.get(signed_in).status_code == 404
    world["state"]["levels"][READER] = "read"
    assert client.get(signed_in).status_code == 200
    world["svc"].set_visibility(actor=OWNER_ACTOR, artifact_id=artifact["id"], visibility="instance")
    assert client.get(anonymous).status_code == 404
    assert client.get(signed_in).status_code == 404
    world["svc"].trash(actor=OWNER_ACTOR, artifact_id=artifact["id"])
    assert client.get(signed_in).status_code == 404


def _guest_cookie(artifact: dict, email: str) -> tuple[dict, str]:
    from src.artifacts import guests
    from src.artifacts.secrets import mint_guest_cookie

    row = guests.invite_guest(
        artifact,
        email=email,
        display_name="Ada",
        level="read",
        expires_at=datetime.now(UTC) + timedelta(days=30),
        actor_user_id=OWNER,
    )
    cookie = mint_guest_cookie(
        guest_id=str(row["id"]),
        artifact_id=str(artifact["id"]),
        generation=int(row["generation"]),
        epoch=int(guests.admit() or 0),
        host=HOST,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    return row, cookie


def test_a_guest_of_an_instance_artifact_reads_its_assets_only_while_invited(world, client):
    from src.artifacts import guests

    world["state"]["guests"] = True
    artifact, sha = published(world, visibility="instance")
    ada, ada_cookie = _guest_cookie(artifact, "ada@example.org")
    _bob, bob_cookie = _guest_cookie(artifact, "bob@example.org")
    client.cookies.set("__Host-pub_guest", ada_cookie, domain=HOST)
    url = signed(world, client, artifact, sha)
    assert client.get(url).status_code == 200
    client.cookies.set("__Host-pub_guest", bob_cookie, domain=HOST)
    assert client.get(url).status_code == 404
    client.cookies.set("__Host-pub_guest", ada_cookie, domain=HOST)
    guests.revoke_guest(str(ada["id"]), actor_user_id=OWNER)
    assert client.get(url).status_code == 404


def test_a_guest_address_of_a_public_artifact_holds_while_the_guest_or_the_public_link_does(world, client, config):
    from app.artifacts import reader_auth
    from src.artifacts.secrets import read_asset_token, read_guest_claims
    from src.repositories import artifact_access_ends_repo

    world["state"]["guests"] = True
    artifact, sha = published(world, visibility="public")
    ada, ada_cookie = _guest_cookie(artifact, "ada@example.org")
    client.cookies.set("__Host-pub_guest", ada_cookie, domain=HOST)
    url = signed(world, client, artifact, sha)
    held = read_asset_token(url.split("?t=", 1)[1], HOST)
    assert held is not None and held["gst"]["gid"] == str(ada["id"])
    assert client.get(url).status_code == 200
    ends = artifact_access_ends_repo()
    ends.set(str(artifact["id"]), "public_link", "", datetime.now(UTC) - timedelta(minutes=1), set_by=OWNER)
    ended = world["repo"].get_by_share_id(artifact["share_id"])
    assert ended["public_link_ended"] is True
    assert ended["share_generation"] == artifact["share_generation"]
    assert client.get(url).status_code == 200
    ends.delete(str(artifact["id"]), "public_link")
    client.cookies.clear()
    assert reader_auth.end_reader_session(read_guest_claims(ada_cookie, HOST).session_id, int(held["exp"]))
    assert client.get(url).status_code == 200
    config["external_access"] = "deny"
    assert client.get(url).status_code == 404


def _waits_on_artifact_row_lock(world, seconds=10.0) -> bool:
    give_up = time.monotonic() + seconds
    while time.monotonic() < give_up:
        if sql(
            world,
            "SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
            "AND query ILIKE '%FROM artifacts WHERE id%FOR UPDATE%'",
        ):
            return True
        time.sleep(0.05)
    return False


def test_publish_and_gc_claim_serialize_on_the_artifact_row(world):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    sql(
        world,
        "UPDATE artifact_assets SET unused_since = :t WHERE artifact_id = :a AND sha256 = :s",
        t=datetime.now(UTC) - timedelta(days=30),
        a=aid,
        s=sha,
    )
    sql(world, "DELETE FROM artifact_asset_leases WHERE artifact_id = :a", a=aid)
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=7)
    outcome: dict = {}

    def claim() -> None:
        outcome["claim"] = world["assets"].claim_for_delete(aid, sha, cutoff, now)

    thread = threading.Thread(target=claim)
    with world["engine"].begin() as conn:
        world["assets"].sync_holder(conn, aid, "revision", home_page_id(aid), 77, [sha], strict=True)
        thread.start()
        assert _waits_on_artifact_row_lock(world) and thread.is_alive()
    thread.join(15)
    assert outcome["claim"] is None
    row = asset_row(world, aid, sha)
    assert row["state"] == "ready" and row["unused_since"] is None

    other = put(world, aid, _png(5))
    sql(
        world,
        "UPDATE artifact_assets SET unused_since = :t WHERE artifact_id = :a AND sha256 = :s",
        t=datetime.now(UTC) - timedelta(days=30),
        a=aid,
        s=other,
    )
    sql(world, "DELETE FROM artifact_asset_leases WHERE artifact_id = :a AND sha256 = :s", a=aid, s=other)
    assert world["assets"].claim_for_delete(aid, other, cutoff, now) is not None
    with pytest.raises(UnknownAsset), world["engine"].begin() as conn:
        world["assets"].sync_holder(conn, aid, "revision", home_page_id(aid), 78, [other], strict=True)
    assert refs_of(world, aid, other) == []
    with pytest.raises(UnknownAsset):
        publish(world, aid, f"![x](agnes-asset:{other})", 1)


def test_retries_and_dedupe_never_duplicate_refs_or_leave_a_reused_asset_to_be_deleted(world):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    page = world["pages"].create(
        actor=OWNER_ACTOR, artifact_id=aid, title="Appendix", markdown=f"# Appendix\n\n![x](agnes-asset:{sha})\n"
    )
    first = world["pages"].publish(
        actor=OWNER_ACTOR,
        artifact_id=aid,
        page_id=page["id"],
        markdown=f"# Appendix\n\nsecond ![x](agnes-asset:{sha})\n",
        base_version=1,
        publish_token="wc:retry:1",
    )
    again = world["pages"].publish(
        actor=OWNER_ACTOR,
        artifact_id=aid,
        page_id=page["id"],
        markdown=f"# Appendix\n\nsecond ![x](agnes-asset:{sha})\n",
        base_version=1,
        publish_token="wc:retry:1",
    )
    assert again["number"] == first["number"]
    rows = refs_of(world, aid, sha)
    assert sorted((r["holder_id"], r["revision"]) for r in rows) == [(page["id"], 1), (page["id"], first["number"])]
    with world["engine"].begin() as conn:
        world["assets"].sync_holder(conn, aid, "revision", page["id"], first["number"], [sha], strict=True)
    assert len(refs_of(world, aid, sha)) == 2

    lone = put(world, aid, _png(9))
    old = datetime.now(UTC) - timedelta(days=30)
    sql(
        world,
        "UPDATE artifact_assets SET unused_since = :t WHERE artifact_id = :a AND sha256 = :s",
        t=old,
        a=aid,
        s=lone,
    )
    sql(world, "DELETE FROM artifact_asset_leases WHERE artifact_id = :a AND sha256 = :s", a=aid, s=lone)
    assert put(world, aid, _png(9)) == lone
    now = datetime.now(UTC)
    refreshed = asset_row(world, aid, lone)["unused_since"]
    assert refreshed > now - timedelta(minutes=5)
    assert world["assets"].candidates(now - timedelta(days=7), now, 50) == []


def test_the_last_reference_going_starts_the_grace_period_and_a_new_one_stops_it(world):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    sql(world, "DELETE FROM artifact_asset_leases WHERE artifact_id = :a", a=aid)
    with_marker = publish(world, aid, f"![x](agnes-asset:{sha})\n", 1)
    publish(world, aid, "# plain\n", with_marker["number"])
    assert asset_row(world, aid, sha)["unused_since"] is None
    world["svc"].delete_live_version(actor=EDITOR_ACTOR, artifact_id=aid, number=with_marker["number"])
    assert refs_of(world, aid, sha) == []
    assert asset_row(world, aid, sha)["unused_since"] is not None
    publish(world, aid, f"![again](agnes-asset:{sha})\n", 3)
    assert asset_row(world, aid, sha)["unused_since"] is None
    assert len(refs_of(world, aid, sha)) == 1


def test_a_working_copy_holds_its_assets_until_it_is_discarded(world):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    copies = world["working_copies"]
    draft = copies.create(
        working_copy_id="wc-assets-1",
        owner_user_id=OWNER,
        artifact_id=aid,
        title="Draft",
        markdown=f"# Draft\n\n![x](agnes-asset:{sha})\n",
        mode="document",
        base_version=1,
    )
    assert draft is not None
    assert [r["holder_kind"] for r in refs_of(world, aid, sha)] == ["working_copy"]
    world["state"]["knowledge"] = False
    switched = copies.update_if_revision(
        "wc-assets-1", OWNER, expected_revision=1, title="Draft", markdown="# Draft\n", mode="document"
    )
    assert switched is not None and len(refs_of(world, aid, sha)) == 1
    world["state"]["knowledge"] = True
    cleared = copies.update_if_revision(
        "wc-assets-1", OWNER, expected_revision=2, title="Draft", markdown="# Draft\n", mode="document"
    )
    assert cleared is not None and refs_of(world, aid, sha) == []
    assert asset_row(world, aid, sha)["unused_since"] is not None
    copies.update_if_revision(
        "wc-assets-1",
        OWNER,
        expected_revision=3,
        title="Draft",
        markdown=f"# Draft\n\n[file](agnes-asset:{sha})\n",
        mode="document",
    )
    assert len(refs_of(world, aid, sha)) == 1 and asset_row(world, aid, sha)["unused_since"] is None
    assert copies.delete("wc-assets-1", OWNER) is True
    assert refs_of(world, aid, sha) == [] and asset_row(world, aid, sha)["unused_since"] is not None

    copies.create(
        working_copy_id="wc-assets-2",
        owner_user_id=OWNER,
        artifact_id=aid,
        title="Draft",
        markdown=f"![x](agnes-asset:{sha})",
        mode="document",
        base_version=1,
    )
    sql(world, "DELETE FROM artifact_working_copies WHERE id = 'wc-assets-2'")
    assert len(refs_of(world, aid, sha)) == 1
    assert world["assets"].prune_dangling(datetime.now(UTC), 10) == 1
    assert refs_of(world, aid, sha) == []


def test_subpages_hold_refs_and_deliver_through_their_own_route(world, client):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    page = world["pages"].create(
        actor=OWNER_ACTOR, artifact_id=aid, title="Appendix", markdown=f"# Appendix\n\n![x](agnes-asset:{sha})\n"
    )
    assert refs_of(world, aid, sha) == [{"holder_kind": "revision", "holder_id": page["id"], "revision": 1}]
    share = artifact["share_id"]
    response = client.get(f"/p/{share}/pages/{page['id']}")
    assert response.status_code == 200 and sha in urls_in(response.text)
    assert client.get(urls_in(response.text)[sha]).content == PNG
    other = world["make"]()
    assert client.get(f"/p/{other['share_id']}/assets/{sha}").status_code == 404


def test_a_switch_turned_off_mid_publish_keeps_the_refs_and_darkens_the_reader(world, client):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    original = world["store"].put_bytes

    def flip(key, data, md5):
        world["state"]["knowledge"] = False
        original(key, data, md5)

    world["store"].put_bytes = flip
    version = publish(world, aid, f"![x](agnes-asset:{sha})\n", 1)
    world["store"].put_bytes = original
    assert version["state"] == "live"
    assert len(refs_of(world, aid, sha)) == 1
    fresh = world["repo"].get(aid)
    unrewritten = client.get(f"/p/{fresh['share_id']}")
    assert unrewritten.status_code == 200 and f"agnes-asset:{sha}" in unrewritten.text
    assert client.get(f"/p/{fresh['share_id']}/assets/{sha}", headers={"x-test-user": OWNER}).status_code == 404
    world["state"]["knowledge"] = True
    url = signed(world, client, fresh, sha)
    assert client.get(url).status_code == 200
    world["state"]["knowledge"] = False
    assert client.get(url).status_code == 404


def test_agents_reading_the_text_get_the_markers_and_how_to_look_them_up(world):
    from src.artifacts.agent_access import read_content

    artifact, sha = published(world, name="chart.png")
    result = read_content(world["svc"], artifact, "read", version=None)
    assert f"agnes-asset:{sha}" in result["content"]
    assert result["assets"][0]["sha256"] == sha and result["assets"][0]["filename"] == "chart.png"
    assert result["assets"][0]["url"].endswith(f"/assets/{sha}")
    assert "agnes artifact asset show" in result["assets_note"]


def test_a_cookie_session_opens_an_asset_only_as_a_document_never_as_a_subresource(world, client):
    artifact, sha = published(world)
    path = f"/p/{artifact['share_id']}/assets/{sha}"
    owner = {"x-test-user": OWNER}
    assert client.get(path, headers=owner).status_code == 200
    assert client.get(path, headers={**owner, "sec-fetch-dest": "document"}).status_code == 200
    for dest in ("image", "video", "audio", "iframe", "empty", "script"):
        refused = client.get(path, headers={**owner, "sec-fetch-dest": dest})
        assert refused.status_code == 404 and refused.content == b"", dest
    assert client.get(signed(world, client, artifact, sha), headers={"sec-fetch-dest": "image"}).status_code == 200


def test_a_page_csp_names_only_its_own_asset_path(world, client):
    artifact = world["make"]()
    sha = put(world, artifact["id"], PNG)
    page = world["pages"].create(
        actor=OWNER_ACTOR, artifact_id=artifact["id"], title="Appendix", markdown=f"![x](agnes-asset:{sha})\n"
    )
    response = client.get(f"/p/{artifact['share_id']}/pages/{page['id']}")
    source = f"{BASE_URL}/p/{artifact['share_id']}/assets/"
    assert f"img-src data: blob: {source};" in response.headers["content-security-policy"]


def test_a_missing_backend_object_answers_head_and_416_like_get(world, client):
    artifact, sha = published(world)
    url = signed(world, client, artifact, sha)
    for key in [k for k in world["store"].objects if "/assets/" in k]:
        del world["store"].objects[key]
    outcomes = [
        stable(client.get(url)),
        stable(client.head(url)),
        stable(client.get(url, headers={"range": "bytes=999999-"})),
    ]
    assert len({repr(item) for item in outcomes}) == 1 and outcomes[0][0] == 404


def test_clearing_a_password_does_not_revive_a_token_minted_under_another_epoch(world, client):
    artifact, sha = published(world)
    url = signed(world, client, artifact, sha)
    world["svc"].set_password(actor=OWNER_ACTOR, artifact_id=artifact["id"], password="correct horse battery")
    world["svc"].set_password(actor=OWNER_ACTOR, artifact_id=artifact["id"], password=None)
    assert client.get(url).status_code == 404
    assert client.get(signed(world, client, artifact, sha)).status_code == 200


def test_an_editor_by_content_grant_reads_unreferenced_ready_assets(world, client, monkeypatch):
    from src.artifacts.content_access import ArtifactContentAccess

    artifact = world["make"]()
    sha = put(world, artifact["id"], PNG)
    path = f"/p/{artifact['share_id']}/assets/{sha}"
    reader = {"x-test-user": READER}
    assert client.get(path, headers=reader).status_code == 404
    monkeypatch.setattr(ArtifactContentAccess, "may_edit", lambda self, actor, art: actor["id"] == READER)
    assert client.get(path, headers=reader).content == PNG


def test_a_saturated_stream_limit_answers_503_at_once_and_never_queues(world, client, monkeypatch):
    import asyncio

    artifact, sha = published(world)
    url = signed(world, client, artifact, sha)
    monkeypatch.setattr("app.api.artifacts_reader._stream_semaphore", lambda: asyncio.Semaphore(0))
    busy = client.get(url)
    assert busy.status_code == 503 and busy.headers["retry-after"] == "2"
    assert client.head(url).status_code == 200


def test_a_pending_page_that_attaches_brings_its_saved_asset_refs(world):
    artifact = world["make"]()
    aid = artifact["id"]
    sha = put(world, aid, PNG)
    copies = world["working_copies"]
    root = copies.create(
        working_copy_id="wc-root-1",
        owner_user_id=OWNER,
        artifact_id=None,
        title="Doc",
        markdown="# Doc",
        mode="document",
        base_version=None,
    )
    page = world["pages"].create(actor=OWNER_ACTOR, artifact_id=aid, title="Page", markdown="# Page\n")
    refs_before = len(refs_of(world, aid, sha))
    child = copies.create_child(
        working_copy_id="wc-child-1",
        owner_user_id=OWNER,
        parent_working_copy_id=root["id"],
        planned_page_id=page["id"],
        title="Page",
        markdown=f"# Page\n\n![x](agnes-asset:{sha})\n",
    )
    assert child is not None and len(refs_of(world, aid, sha)) == refs_before == 0
    attached = copies.attach_child(
        "wc-child-1", OWNER, root_working_copy_id=root["id"], artifact_id=aid, revision=child["revision"], version=1
    )
    assert attached is not None
    assert [r["holder_kind"] for r in refs_of(world, aid, sha)] == ["working_copy"]


MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + bytes(range(200))
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes(range(200))


def test_a_link_to_a_video_or_audio_asset_is_a_player_and_other_links_stay_links(world, client):
    artifact = world["make"]()
    aid, share = artifact["id"], artifact["share_id"]
    video, audio, image = (put(world, aid, MP4, "clip.mp4"), put(world, aid, MP3, "song.mp3"), put(world, aid, PNG))
    markdown = (
        f"# Media\n\n[Demo clip](agnes-asset:{video})\n\n"
        f"Listen to [the song](agnes-asset:{audio}) now.\n\n[a picture](agnes-asset:{image})\n"
    )
    version = publish(world, aid, markdown, 1)
    page = client.get(f"/p/{share}").text
    assert re.search(r'<video[^>]* controls preload="metadata" src="/p/[^"]+/assets/' + video, page)
    assert re.search(r'<audio[^>]* controls preload="metadata" src="/p/[^"]+/assets/' + audio, page)
    assert page.count(">Demo clip</span>") == 1 and page.count(">the song</span>") == 1
    assert "Listen to " in page and " now." in page
    assert re.search(r'<a href="/p/[^"]+/assets/' + image + r'[^"]*">a picture</a>', page)
    for sha in (video, audio, image):
        assert refs_of(world, aid, sha) == [
            {"holder_kind": "revision", "holder_id": home_page_id(aid), "revision": version["number"]}
        ]
    source = client.get(f"/p/{share}/source").text
    assert f"[Demo clip](agnes-asset:{video})" in source
    assert f"agnes-asset:{video}" in client.get(f"/p/{share}/raw").text


def test_a_subpage_link_to_a_video_is_a_player_too(world, client):
    artifact = world["make"]()
    aid = artifact["id"]
    video = put(world, aid, MP4, "clip.mp4")
    page = world["pages"].create(
        actor=OWNER_ACTOR, artifact_id=aid, title="Appendix", markdown=f"# Appendix\n\n[Clip](agnes-asset:{video})\n"
    )
    html = client.get(f"/p/{artifact['share_id']}/pages/{page['id']}").text
    assert "<video" in html and html.count(">Clip</span>") == 1


def test_a_hash_of_another_artifact_or_an_unfinished_upload_never_becomes_a_player(world):
    from src.artifacts import asset_refs
    from src.artifacts.builder import build_from_markdown

    first, second = world["make"](), world["make"]()
    foreign = put(world, second["id"], MP4, "clip.mp4")
    pending = "6" * 64
    world["assets"].reserve(
        first["id"],
        pending,
        size=3,
        media_type="video/mp4",
        media_class="video",
        filename=None,
        actor=OWNER,
        holder="upload:x",
        max_bytes=10**9,
        max_count=100,
        pending_ttl_s=1800,
        lease_ttl_s=60,
    )
    assert world["assets"].ready_media_classes(first["id"], [foreign, pending]) == {}
    assert world["assets"].ready_media_classes(second["id"], [foreign, pending]) == {foreign: "video"}
    lookup = asset_refs.media_lookup(first["id"])
    html = build_from_markdown(f"[a](agnes-asset:{foreign}) [b](agnes-asset:{pending})", media=lookup).html
    assert "<video" not in html and html.count("<a href=") == 2


def test_one_batch_resolves_every_link_of_a_page(world, monkeypatch):
    from src.artifacts import asset_refs
    from src.artifacts.builder import build_from_markdown

    artifact = world["make"]()
    hashes = [put(world, artifact["id"], MP4 + bytes([i]), f"c{i}.mp4") for i in range(5)]
    calls: list[list[str]] = []
    real = world["assets"].ready_media_classes
    monkeypatch.setattr(
        world["assets"], "ready_media_classes", lambda aid, found: calls.append(list(found)) or real(aid, found)
    )
    markdown = "\n\n".join(f"[c{i}](agnes-asset:{sha})" for i, sha in enumerate(hashes + hashes))
    html = build_from_markdown(markdown, media=asset_refs.media_lookup(artifact["id"])).html
    assert len(calls) == 1 and sorted(calls[0]) == sorted(hashes)
    assert html.count("<video") == 10


def test_a_store_outage_in_the_pending_page_check_is_not_reported_as_an_invalid_page(monkeypatch):
    from src.artifacts import working_copies as wc
    from src.artifacts.errors import StoreUnavailable
    from src.artifacts.pages import ArtifactPagesService

    def outage(*_args, **_kwargs):
        raise StoreUnavailable("the store is unavailable")

    monkeypatch.setattr(wc, "pages_switch_on", lambda: True)
    monkeypatch.setattr(ArtifactPagesService, "validate_page", outage)
    service = wc.WorkingCopies(None, lambda: None, None, {}, object())
    monkeypatch.setattr(service, "_check_size", lambda _markdown: None)
    with pytest.raises(StoreUnavailable):
        service._preflight([{"id": "wc", "title": "Page", "markdown": "# Page"}], "artifact")


def test_a_failed_media_lookup_stops_the_publish_instead_of_publishing_plain_links(world, monkeypatch):
    from src.artifacts.errors import StoreUnavailable

    artifact = world["make"]()
    aid = artifact["id"]
    video = put(world, aid, MP4, "clip.mp4")
    before = len(world["repo"].list_versions(aid))

    def broken(*_):
        raise RuntimeError("database away")

    monkeypatch.setattr(world["assets"], "ready_media_classes", broken)
    with pytest.raises(StoreUnavailable) as refused:
        publish(world, aid, f"[Clip](agnes-asset:{video})\n", 1)
    assert refused.value.status == 503
    assert len(world["repo"].list_versions(aid)) == before


def test_with_the_switch_off_a_video_link_stays_a_link(world):
    from src.artifacts import asset_refs
    from src.artifacts.builder import build_from_markdown

    artifact = world["make"]()
    video = put(world, artifact["id"], MP4, "clip.mp4")
    world["state"]["knowledge"] = False
    lookup = asset_refs.media_lookup(artifact["id"])
    assert lookup is None
    html = build_from_markdown(f"[Clip](agnes-asset:{video})", media=lookup).html
    assert "<video" not in html and f'<a href="agnes-asset:{video}">Clip</a>' in html


def test_opening_a_video_or_audio_asset_directly_downloads_it_but_playing_it_streams(world, client):
    artifact, video = published(world, MP4, name="clip.mp4")
    path = f"/p/{artifact['share_id']}/assets/{video}"
    owner = {"x-test-user": OWNER}
    token_url = signed(world, client, artifact, video)

    by_token = client.get(token_url, headers={"sec-fetch-dest": "document"})
    assert by_token.status_code == 200 and by_token.content == MP4
    assert by_token.headers["content-disposition"].startswith('attachment; filename="clip.mp4"')
    by_session = client.get(path, headers={**owner, "sec-fetch-dest": "document"})
    assert by_session.status_code == 200 and by_session.headers["content-disposition"].startswith("attachment")
    assert "content-disposition" in client.head(token_url, headers={"sec-fetch-dest": "document"}).headers

    for dest in ("video", "audio", "empty"):
        played = client.get(token_url, headers={"sec-fetch-dest": dest, "range": "bytes=0-9"})
        assert played.status_code == 206 and played.content == MP4[:10], dest
        assert "content-disposition" not in played.headers, dest
    for headers in ({}, {"x-test-user": OWNER}):
        plain = client.get(path if headers else token_url, headers=headers)
        assert plain.status_code == 200 and "content-disposition" not in plain.headers


def test_opening_an_image_directly_still_shows_it(world, client):
    artifact, sha = published(world)
    shown = client.get(signed(world, client, artifact, sha), headers={"sec-fetch-dest": "document"})
    assert shown.status_code == 200 and "content-disposition" not in shown.headers
    assert shown.headers["content-type"] == "image/png"
