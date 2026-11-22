from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore

SECRET_TITLE = "Quarterly Zebra Layoffs"
MAIN = "https://agnes.example.com"
READER = "https://hub.agnes.example.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setenv("PUBLIC_URL", MAIN)
    monkeypatch.setattr("app.instance_config.get_artifact_viewer_enabled", lambda: True)


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")


def _other_token() -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="other1", email="other@test.com", name="Other")
    return _auth(create_access_token("other1", "other@test.com"))


def _create(app, title: str = SECRET_TITLE, **visibility) -> dict:
    c, tok = app["client"], _auth(app["analyst_token"])
    body = {"markdown": "# Report\n\nSalaries and plans.", "title": title}
    r = c.post("/api/artifacts", json=body, headers=tok)
    assert r.status_code == 201, r.text
    row = r.json()
    if visibility:
        r = c.put(f"/api/artifacts/{row['id']}/visibility", json=visibility, headers=tok)
        assert r.status_code == 200, r.text
    return c.get(f"/api/artifacts/{row['id']}", headers=tok).json()


def _words(row: dict) -> str:
    assert row["share_url"].startswith(f"{MAIN}/a/")
    return row["share_url"].rsplit("/", 1)[1]


def _sql(statement: str, **params) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _registry(artifact_id: str) -> dict[str, object]:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT words, retired_at FROM artifact_link_words WHERE artifact_id = :a"), {"a": artifact_id}
        ).all()
    return {r[0]: r[1] for r in rows}


@pytest.mark.pg_only
def test_member_goes_to_viewer_others_to_reader_link_anonymous_gets_preview(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    row = _create(seeded_app_both, visibility="public")
    words = _words(row)

    member = c.get(f"/a/{words}", headers=_auth(seeded_app_both["analyst_token"]), follow_redirects=False)
    assert member.status_code == 302
    assert member.headers["location"].startswith(f"/artifacts/{row['id']}")
    assert member.headers["cache-control"] == "no-store"
    assert member.headers["referrer-policy"] == "no-referrer"

    stranger = c.get(f"/a/{words}", headers=_other_token(), follow_redirects=False)
    assert stranger.status_code == 302
    assert stranger.headers["location"].startswith(f"{READER}/p/{row['share_id']}")

    anonymous = c.get(f"/a/{words}", follow_redirects=False)
    assert anonymous.status_code == 200
    body = anonymous.text
    assert f'<meta property="og:title" content="{SECRET_TITLE}">' in body
    assert f'<meta property="og:url" content="{row["share_url"]}">' in body
    assert f"{READER}/p/{row['share_id']}" in body
    assert 'http-equiv="refresh"' in body
    assert anonymous.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in anonymous.headers["content-security-policy"]


@pytest.mark.pg_only
def test_the_readable_link_carries_its_language_to_the_viewer_the_reader_and_the_preview(
    state_backend, seeded_app_both
):
    import html
    import re
    from urllib.parse import parse_qsl, urlsplit

    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    row = _create(seeded_app_both, visibility="public")
    words = _words(row)

    member = c.get(f"/a/{words}?lang=en", headers=_auth(seeded_app_both["analyst_token"]), follow_redirects=False)
    assert urlsplit(member.headers["location"]).path == f"/artifacts/{row['id']}"
    assert dict(parse_qsl(urlsplit(member.headers["location"]).query)) == {"lang": "en"}

    stranger = c.get(f"/a/{words}?lang=pt-BR", headers=_other_token(), follow_redirects=False)
    assert dict(parse_qsl(urlsplit(stranger.headers["location"]).query)) == {"reader": "1", "lang": "pt-BR"}

    anonymous = c.get(f"/a/{words}?lang=cs", follow_redirects=False)
    match = re.search(r'<a href="([^"]+)">Open the artifact</a>', anonymous.text)
    assert match is not None
    target = urlsplit(html.unescape(match.group(1)))
    assert f"{target.scheme}://{target.netloc}{target.path}" == f"{READER}/p/{row['share_id']}"
    assert dict(parse_qsl(target.query)) == {"reader": "1", "lang": "cs"}

    for query in ("lang=en&lang=cs", "lang=en%22%3E%3Cscript%3E", "lang=e"):
        refused = c.get(f"/a/{words}?{query}", headers=_auth(seeded_app_both["analyst_token"]), follow_redirects=False)
        assert "lang" not in dict(parse_qsl(urlsplit(refused.headers["location"]).query))
        preview = c.get(f"/a/{words}?{query}", follow_redirects=False).text
        link = re.search(r'<a href="([^"]+)">Open the artifact</a>', preview)
        assert link is not None
        assert "lang" not in dict(parse_qsl(urlsplit(html.unescape(link.group(1))).query))


@pytest.mark.pg_only
@pytest.mark.parametrize("case", ["instance", "password", "ended", "external_deny", "trashed"])
def test_anonymous_preview_names_nothing_unless_anyone_may_read(state_backend, seeded_app_both, monkeypatch, case):
    _skip_unless_pg(state_backend)
    from datetime import UTC, datetime, timedelta

    c = seeded_app_both["client"]
    if case == "instance":
        row = _create(seeded_app_both)
    elif case == "password":
        row = _create(seeded_app_both, visibility="public", password="hunter22")
    elif case == "ended":
        ends = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        row = _create(seeded_app_both, visibility="public", ends_at=ends)
        _sql(
            "UPDATE artifact_access_ends SET ends_at = clock_timestamp() - interval '1 minute' WHERE artifact_id = :a",
            a=row["id"],
        )
    elif case == "external_deny":
        row = _create(seeded_app_both, visibility="public")
        monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    else:
        row = _create(seeded_app_both, visibility="public")
        deleted = c.delete(f"/api/artifacts/{row['id']}", headers=_auth(seeded_app_both["analyst_token"]))
        assert deleted.status_code in (200, 204)

    anonymous = c.get(f"/a/{_words(row)}", follow_redirects=False)
    assert "Zebra" not in anonymous.text
    assert "Salaries" not in anonymous.text
    if case == "trashed":
        assert anonymous.status_code == 404
        assert anonymous.text == c.get("/a/acorn-acorn-acorn-acorn").text
    else:
        assert anonymous.status_code == 200
        assert '<meta property="og:description" content="Open in ' in anonymous.text
        assert f"{MAIN}/artifacts/link-card.png" in anonymous.text


@pytest.mark.pg_only
def test_every_miss_gets_the_same_404_and_capitals_still_open(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = _create(seeded_app_both, visibility="public")
    words = _words(row)
    retired = words
    c.post(f"/api/artifacts/{row['id']}/rotate-link", headers=tok)
    first, second, third, fourth = words.split("-")

    misses = [
        "acorn-acorn-acorn-acorn",
        retired,
        f"{words}-{first}",
        f"{first}-{second}-{third}",
        f"{first}–{second}-{third}-{fourth}",
        f"{first}-{second}-{third}%20{fourth}",
        f"{first}-{second}-{third}-zzzzzz",
        f"{first}-{second}-{third}-{fourth}x",
        f"{first}/{second}/{third}/{fourth}",
    ]
    bodies = set()
    for miss in misses:
        r = c.get(f"/a/{miss}", follow_redirects=False)
        assert r.status_code == 404, miss
        assert r.headers["cache-control"] == "no-store"
        bodies.add(r.text)
    assert len(bodies) == 1
    assert "This link does not exist" in bodies.pop()

    current = _words(c.get(f"/api/artifacts/{row['id']}", headers=tok).json())
    assert c.get(f"/a/{current.upper()}", follow_redirects=False).status_code == 200


@pytest.mark.pg_only
def test_rotation_retires_the_words_and_never_reissues_them(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.artifacts import link_words

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = _create(seeded_app_both, visibility="public")
    old = _words(row)
    real = link_words.new_words
    draws = iter([old, old])
    monkeypatch.setattr(link_words, "new_words", lambda: next(draws, None) or real())

    rotated = c.post(f"/api/artifacts/{row['id']}/rotate-link", headers=tok)
    assert rotated.status_code == 200, rotated.text
    new = _words(rotated.json())
    assert new != old
    assert rotated.json()["share_id"] != row["share_id"]

    from src.repositories import artifacts_repo

    assert artifacts_repo().get(row["id"])["share_generation"] > row["share_generation"]
    registry = _registry(row["id"])
    assert registry[old] is not None and registry[new] is None
    assert c.get(f"/a/{old}", follow_redirects=False).status_code == 404
    assert c.get(f"/a/{new}", follow_redirects=False).status_code == 200


@pytest.mark.pg_only
def test_trash_rotate_restore_then_purge_keeps_the_registry(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = _create(seeded_app_both, visibility="public")
    old = _words(row)
    assert c.delete(f"/api/artifacts/{row['id']}", headers=tok).status_code in (200, 204)
    assert c.post(f"/api/artifacts/{row['id']}/rotate-link", headers=tok).status_code == 200
    restored = c.post(f"/api/artifacts/{row['id']}/restore", headers=tok)
    assert restored.status_code == 200, restored.text
    new = _words(restored.json())

    assert new != old
    assert c.get(f"/a/{old}", follow_redirects=False).status_code == 404
    assert c.get(f"/a/{new}", follow_redirects=False).status_code == 200

    assert c.delete(f"/api/artifacts/{row['id']}", headers=tok).status_code in (200, 204)
    assert c.delete(f"/api/artifacts/{row['id']}/purge", headers=tok).status_code == 204
    registry = _registry(row["id"])
    assert set(registry) == {old, new}
    assert all(retired is not None for retired in registry.values())
    assert c.get(f"/a/{new}", follow_redirects=False).status_code == 404


@pytest.mark.pg_only
def test_words_arrive_with_the_first_published_version(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    empty = artifacts_repo().create(
        owner_user_id="analyst1", title="Draft", visibility="instance", instance_audience="shared", reader_menu=True
    )
    assert empty["link_words"] is None
    assert c.get(f"/api/artifacts/{empty['id']}", headers=tok).json().get("share_url") is None

    assert c.post(f"/api/artifacts/{empty['id']}/rotate-link", headers=tok).status_code == 200
    assert _registry(empty["id"]) == {}

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        number = repo.allocate_version_number(conn, empty["id"])
        repo.reserve_version(
            conn,
            empty["id"],
            number,
            author_user_id="analyst1",
            author_agent_id=None,
            title="Draft",
            note=None,
            base_version=None,
            source_type="html",
            html_key=f"artifacts/{empty['id']}/v{number}/index.html",
            source_key=None,
            design_system_ref=None,
        )
        repo.finalize_version(conn, empty["id"], number, state="live", html_bytes=10, source_bytes=0, html_sha256="x")
        repo.recompute_head(conn, empty["id"])
    row = c.get(f"/api/artifacts/{empty['id']}", headers=tok).json()
    assert row["head_version"] == number
    assert c.get(f"/a/{_words(row)}", headers=tok, follow_redirects=False).status_code == 302


@pytest.mark.pg_only
def test_title_is_escaped_in_the_preview(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    row = _create(seeded_app_both, title='Plan <script>alert(1)</script> "q"', visibility="public")

    body = c.get(f"/a/{_words(row)}", follow_redirects=False).text
    assert "<script>" not in body
    assert '"q"' not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &quot;q&quot;" in body


@pytest.mark.pg_only
def test_no_reader_host_means_no_readable_link(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = _create(seeded_app_both, visibility="public")
    words = _words(row)

    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "")
    assert c.get(f"/a/{words}", follow_redirects=False).status_code == 404
    assert c.get(f"/api/artifacts/{row['id']}", headers=tok).json().get("share_url") is None


@pytest.mark.pg_only
def test_by_code_refuses_a_link_of_another_instance(state_backend, seeded_app_both, monkeypatch):
    """The CLI in a chat sandbox reaches the server through a loopback relay
    and cannot compare a link with the instance's public origin itself."""
    _skip_unless_pg(state_backend)
    import app.auth.public_url as public_url

    monkeypatch.setattr(public_url, "shareable_origin", lambda: "https://agnes.example.com")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    words = _words(_create(seeded_app_both))

    here = c.get(f"/api/artifacts/by-code/{words}", params={"origin": "https://agnes.example.com"}, headers=tok)
    assert here.status_code == 200 and here.json()["origin_checked"] is True
    other = c.get(f"/api/artifacts/by-code/{words}", params={"origin": "https://other.example.org"}, headers=tok)
    assert other.status_code == 404
    assert other.json()["detail"]["error"] == "other_instance_link"

    monkeypatch.setattr(public_url, "shareable_origin", lambda: None)
    unset = c.get(f"/api/artifacts/by-code/{words}", params={"origin": "https://agnes.example.com"}, headers=tok)
    assert unset.status_code == 404


@pytest.mark.pg_only
def test_by_code_resolves_only_for_a_reader_including_a_scoped_agent(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    row = _create(seeded_app_both)
    words = _words(row)

    found = c.get(f"/api/artifacts/by-code/{words.upper()}", headers=tok)
    assert found.status_code == 200
    assert found.json()["id"] == row["id"] and found.json()["share_url"] == row["share_url"]
    assert c.get(f"/api/artifacts/by-code/{words}", headers=_other_token()).status_code == 404
    assert c.get("/api/artifacts/by-code/acorn-acorn-acorn-acorn", headers=tok).status_code == 404

    agent = AgentPrincipal(
        session_id="s-agent",
        agent_id="agt-reader",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"artifact": frozenset({row["id"]})},
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )

    overrides = c.app.dependency_overrides
    try:
        overrides[get_current_user] = lambda: agent
        scoped = c.get(f"/api/artifacts/by-code/{words}")
    finally:
        overrides.pop(get_current_user, None)
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["id"] == row["id"]


@pytest.mark.pg_only
def test_by_code_lets_a_public_link_holder_through_under_the_reader_rules(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    holder = _other_token()
    row = _create(seeded_app_both, visibility="public")
    words = _words(row)

    found = c.get(f"/api/artifacts/by-code/{words}", headers=holder)
    assert found.status_code == 200, found.text
    share_id = found.json()["share_id"]
    assert share_id == row["share_id"]
    assert c.get(f"/api/artifacts/{share_id}/content", headers=holder).status_code == 200

    locked = c.put(
        f"/api/artifacts/{row['id']}/visibility", json={"visibility": "public", "password": "hunter22"}, headers=tok
    )
    assert locked.status_code == 200, locked.text
    assert c.get(f"/api/artifacts/by-code/{words}", headers=holder).status_code == 404
