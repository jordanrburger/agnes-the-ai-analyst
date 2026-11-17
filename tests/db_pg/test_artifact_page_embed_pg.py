from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from src.artifacts.secrets import embed_code_key
from tests.db_pg import test_artifacts_reader_pg as _reader

HOST = _reader.HOST
OWNER = _reader.OWNER
client = _reader.client
config = _reader.config
published = _reader.published
reader_space = _reader.reader_space

MAIN_URL = "https://agnes.example.com"
HTML = {"Accept": "text/html,application/xhtml+xml"}
JOURNAL = "<!doctype html><html><body><h1>Journal</h1><p>First journal draft.</p></body></html>"
JOURNAL_2 = "<!doctype html><html><body><h1>Journal</h1><p>Second journal draft.</p></body></html>"
COMPANION = "# Journal\n\nCompanion text."
BINDING = {"origin": {"k": "session"}, "admin": OWNER, "issued_ms": 1}


@pytest.fixture
def world(published, reader_space, pg_engine_at_head, monkeypatch):
    from src.artifacts.pages import ArtifactPagesService
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    repo = ArtifactPagesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: repo)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: repo)
    monkeypatch.setenv("PUBLIC_URL", MAIN_URL)
    monkeypatch.setattr(
        "app.artifacts.reader_auth.code_binding_user",
        lambda binding, user_id: {"id": user_id} if binding == BINDING else None,
    )
    pages = ArtifactPagesService(published["service"], repo)
    member = published["artifact"]
    page = pages.create(
        actor={"id": OWNER}, artifact_id=member["id"], title="Journal", html=JOURNAL, markdown_source=COMPANION
    )
    pages.publish(
        actor={"id": OWNER},
        artifact_id=member["id"],
        page_id=page["id"],
        html=JOURNAL_2,
        markdown_source=COMPANION,
        base_version=1,
    )
    other = pages.create(
        actor={"id": OWNER}, artifact_id=member["id"], title="Other", html=JOURNAL, markdown_source=COMPANION
    )
    return {
        "pages": pages,
        "member": member,
        "page": page["id"],
        "other": other["id"],
        "share": member["share_id"],
        "service": published["service"],
    }


def _ticket(world, code, *, number=1, page_id=None, **extra):
    from app.coordination.factory import coordination

    payload = {
        "artifact_id": world["member"]["id"],
        "share_id": world["share"],
        "number": number,
        "user_id": OWNER,
        "host": HOST,
        "read_only": True,
        "binding": BINDING,
        "purpose": "embed",
        **extra,
    }
    if page_id is not None:
        payload["page_id"] = page_id
    coordination().kv_set(embed_code_key(code), json.dumps(payload), ttl_s=60)
    return code


def _embed(client, world, page_id, number, code):
    return client.get(f"/p/{world['share']}/pages/{page_id}/v/{number}/embed?c={code}", headers=HTML)


def _is_gate(response) -> bool:
    return response.status_code == 401 and response.headers["content-type"].startswith("text/html")


def test_a_page_code_renders_that_page_version_as_a_framable_preview(client, world):
    first = _embed(client, world, world["page"], 1, _ticket(world, "p1", page_id=world["page"]))
    assert first.status_code == 200, first.text
    assert "First journal draft" in first.text
    second = _embed(client, world, world["page"], 2, _ticket(world, "p2", number=2, page_id=world["page"]))
    assert "Second journal draft" in second.text
    csp = second.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts") and "allow-same-origin" not in csp
    assert "connect-src 'none'" in csp
    assert f"frame-ancestors {MAIN_URL}" in csp
    assert "x-frame-options" not in second.headers
    assert "set-cookie" not in second.headers
    assert "data-token" not in second.text and "reader-menu.js" not in second.text


def test_a_page_compared_with_another_live_version_carries_its_changed_blocks(client, world):
    def framed(vs):
        code = _ticket(world, f"vs{vs}", number=2, page_id=world["page"])
        return client.get(f"/p/{world['share']}/pages/{world['page']}/v/2/embed?c={code}&vs={vs}", headers=HTML).text

    assert 'id="agnes-embed-diff"' in framed(1)
    assert 'id="agnes-embed-diff"' not in framed(9)


def test_a_page_code_is_single_use(client, world):
    code = _ticket(world, "once", page_id=world["page"])
    assert _embed(client, world, world["page"], 1, code).status_code == 200
    assert _is_gate(_embed(client, world, world["page"], 1, code))


def test_a_page_code_opens_only_its_own_page_and_version(client, world):
    assert _is_gate(_embed(client, world, world["other"], 1, _ticket(world, "a", page_id=world["page"])))
    assert _is_gate(_embed(client, world, world["page"], 2, _ticket(world, "b", page_id=world["page"])))
    plain = _ticket(world, "plain")
    assert _is_gate(_embed(client, world, world["page"], 1, plain))
    page_code = _ticket(world, "page-on-home", page_id=world["page"])
    assert _is_gate(client.get(f"/p/{world['share']}/v/1/embed?c={page_code}", headers=HTML))


def test_a_page_code_does_not_count_as_a_read(client, world, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr("app.api.artifacts_reader._record_read", lambda *a, **kw: calls.append(kw))
    assert _embed(client, world, world["page"], 1, _ticket(world, "r", page_id=world["page"])).status_code == 200
    assert calls == []


def test_a_trashed_page_embeds_nothing(client, world):
    world["pages"].trash(actor={"id": OWNER}, artifact_id=world["member"]["id"], page_id=world["page"])
    response = _embed(client, world, world["page"], 1, _ticket(world, "t", page_id=world["page"]))
    assert response.status_code == 404


@pytest.fixture
def main(shared_app, world, monkeypatch):
    from app.auth.dependencies import get_current_user

    member = world["member"]
    monkeypatch.setattr(
        "app.api.artifacts._embed_read_ctx", lambda request, user, ref, purpose: (user, member, "owner")
    )
    monkeypatch.setattr("app.artifacts.reader_auth.origin_binding", lambda request, uid: BINDING)
    shared_app.dependency_overrides[get_current_user] = lambda: {"id": OWNER, "email": "owner@example.com"}
    yield TestClient(shared_app, base_url=MAIN_URL)
    shared_app.dependency_overrides.pop(get_current_user, None)


def _mint(main, world, body):
    return main.post(f"/api/artifacts/{world['member']['id']}/embed-codes", json=body)


def test_mint_for_a_page_binds_each_code_to_the_page(client, main, world):
    from app.coordination.factory import coordination

    response = _mint(main, world, {"versions": [1, 2], "page_id": world["page"]})
    assert response.status_code == 200, response.text
    codes = response.json()["codes"]
    stored = json.loads(coordination().kv_get(embed_code_key(codes["2"])))
    assert stored["page_id"] == world["page"] and stored["number"] == 2
    assert "Second journal draft" in _embed(client, world, world["page"], 2, codes["2"]).text


def test_mint_without_a_page_stores_no_page(main, world):
    from app.coordination.factory import coordination

    code = _mint(main, world, {"versions": [1]}).json()["codes"]["1"]
    assert "page_id" not in json.loads(coordination().kv_get(embed_code_key(code)))


def test_mint_refuses_unknown_trashed_and_home_pages_and_versions(main, world):
    from src.artifacts.pages import home_page_id

    assert _mint(main, world, {"versions": [1], "page_id": "nope"}).status_code == 404
    home = home_page_id(world["member"]["id"])
    assert _mint(main, world, {"versions": [1], "page_id": home}).status_code == 404
    missing = _mint(main, world, {"versions": [9], "page_id": world["page"]})
    assert missing.status_code == 404 and missing.json()["detail"]["error"] == "version_not_found"
    world["pages"].trash(actor={"id": OWNER}, artifact_id=world["member"]["id"], page_id=world["page"])
    assert _mint(main, world, {"versions": [1], "page_id": world["page"]}).status_code == 404


def test_mint_for_a_page_refuses_ask_mode(main, world):
    response = _mint(main, world, {"versions": [1], "page_id": world["page"], "purpose": "ask"})
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "page_embed_plain_only"


def test_mint_for_a_page_binds_a_view_code_to_the_page_behind_the_viewer_switch(main, world, monkeypatch):
    import app.switches
    from app.coordination.factory import coordination

    state = {"on": True}
    real = app.switches.switch_value
    monkeypatch.setattr(
        "app.switches.switch_value", lambda name: state["on"] if name == "artifact_viewer" else real(name)
    )
    body = {"versions": [2], "page_id": world["page"], "purpose": "view"}
    response = _mint(main, world, body)
    assert response.status_code == 200, response.text
    stored = json.loads(coordination().kv_get(embed_code_key(response.json()["codes"]["2"])))
    assert (stored["purpose"], stored["page_id"], stored["number"]) == ("view", world["page"], 2)
    assert stored["read_only"] is True

    missing = _mint(main, world, {**body, "versions": [9]})
    assert missing.status_code == 404 and missing.json()["detail"]["error"] == "version_not_found"
    state["on"] = False
    refused = _mint(main, world, body)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "artifact_viewer_disabled"
    assert _mint(main, world, {"versions": [1], "page_id": "bad id!"}).status_code == 422


VIEW_AS_BINDING = {"origin": {"k": "session"}, "admin": "an-admin", "issued_ms": 1}
TOKEN_BINDING = {"origin": {"k": "pat", "jti": "a-token"}, "admin": OWNER, "issued_ms": 1}


@pytest.fixture
def switches(monkeypatch):
    import app.switches

    state = {"artifact_viewer": True, "artifact_live_cursors": False}
    real = app.switches.switch_value
    monkeypatch.setattr("app.switches.switch_value", lambda name: state[name] if name in state else real(name))
    return state


@pytest.fixture
def reading(world, switches, pg_engine_at_head, monkeypatch):
    from src.repositories import artifact_reads_repo

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories._pg_engine", lambda: pg_engine_at_head)
    service = world["service"]
    service.repo.update_settings(world["member"]["id"], readership_enabled=True)
    monkeypatch.setattr(service, "_reads", artifact_reads_repo(), raising=False)
    monkeypatch.setattr("src.artifacts.engagement._on_postgres", lambda: True)
    monkeypatch.setattr("app.api.artifacts_reader._under_limit", lambda *args: True)
    monkeypatch.setattr(
        "app.artifacts.reader_auth.code_binding_user",
        lambda binding, user_id: {"id": user_id} if binding in (BINDING, VIEW_AS_BINDING, TOKEN_BINDING) else None,
    )
    return pg_engine_at_head


def _rows(engine, sql: str, artifact_id: str) -> list[tuple]:
    import sqlalchemy as sa

    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(sa.text(sql), {"pid": artifact_id})]


def _reads(engine, world) -> list[tuple]:
    return _rows(
        engine,
        "SELECT user_id, version_number, source FROM artifact_reads WHERE artifact_id = :pid",
        world["member"]["id"],
    )


def _visits(engine, world) -> list[tuple]:
    return _rows(
        engine,
        "SELECT user_id, page_id, version_number FROM artifact_visits WHERE artifact_id = :pid",
        world["member"]["id"],
    )


def _view(client, world, code, number=2, flag="&view=1"):
    return client.get(f"/p/{world['share']}/pages/{world['page']}/v/{number}/embed?c={code}{flag}", headers=HTML)


def _connect_src(response) -> str:
    policy = response.headers["content-security-policy"]
    return next(part.strip() for part in policy.split(";") if part.strip().startswith("connect-src"))


def test_a_page_view_code_of_ones_own_reads_the_artifact_and_measures_the_page(client, world, reading):
    head = world["service"].repo.get(world["member"]["id"])["head_version"]
    response = _view(client, world, _ticket(world, "own", number=2, page_id=world["page"], purpose="view"))
    assert response.status_code == 200, response.text
    assert "Second journal draft" in response.text
    assert 'src="/_static/review-helper.js"' in response.text
    assert '<script src="/_static/read-notice.js" data-named="1"></script>' in response.text
    assert 'src="/_static/engagement.js"' in response.text
    assert _connect_src(response) == f"connect-src https://{HOST}"
    assert _reads(reading, world) == [(OWNER, head, "page")]
    assert _visits(reading, world) == [(OWNER, world["page"], 2)]


@pytest.mark.parametrize(
    ("purpose", "flag"),
    [("embed", "&view=1"), ("embed", ""), ("view", "")],
    ids=["plain_code_with_flag", "plain_code", "view_code_without_flag"],
)
def test_a_page_comparison_embed_has_no_read_or_measurement(client, world, reading, purpose, flag):
    response = _view(client, world, _ticket(world, "cmp", number=2, page_id=world["page"], purpose=purpose), flag=flag)
    assert response.status_code == 200, response.text
    assert _connect_src(response) == "connect-src 'none'"
    assert "review-helper.js" not in response.text and "engagement.js" not in response.text
    assert "view-bridge.js" not in response.text and "present.js" not in response.text
    assert "passage.js" not in response.text
    assert _reads(reading, world) == [] and _visits(reading, world) == []


def test_a_page_view_frame_carries_the_bridge_the_presenter_and_its_page(client, world, reading):
    response = _view(client, world, _ticket(world, "frame", number=2, page_id=world["page"], purpose="view"))
    assert response.status_code == 200, response.text
    helper = (
        f'<script src="/_static/review-helper.js" data-origin="{MAIN_URL}" data-mode="viewer"'
        f' data-page="{world["page"]}"></script>'
    )
    assert helper in response.text
    bridge = f'<script src="/_static/view-bridge.js" data-origin="{MAIN_URL}" data-reader="https://{HOST}"></script>'
    assert bridge in response.text
    assert '<script src="/_static/slide-model.js"' in response.text and 'data-entry="parent"' in response.text
    assert response.text.index('<script src="/_static/passage.js"></script>') < response.text.index("journal draft")


def test_a_page_view_as_code_is_neither_read_nor_measured(client, world, reading):
    code = _ticket(world, "as", number=2, page_id=world["page"], purpose="view", binding=VIEW_AS_BINDING)
    response = _view(client, world, code)
    assert response.status_code == 200, response.text
    assert 'src="/_static/review-helper.js"' in response.text
    assert "engagement.js" not in response.text and "read-notice.js" not in response.text
    assert _reads(reading, world) == [] and _visits(reading, world) == []


def test_a_page_view_code_redeemed_after_the_switch_went_off_is_a_plain_embed(client, world, reading, switches):
    code = _ticket(world, "off", number=2, page_id=world["page"], purpose="view")
    switches["artifact_viewer"] = False
    response = _view(client, world, code)
    assert response.status_code == 200, response.text
    assert _connect_src(response) == "connect-src 'none'"
    assert "review-helper.js" not in response.text and "engagement.js" not in response.text
    assert _reads(reading, world) == [] and _visits(reading, world) == []


def test_a_page_view_code_with_readership_off_is_not_measured(client, world, reading):
    world["service"].repo.update_settings(world["member"]["id"], readership_enabled=False)
    response = _view(client, world, _ticket(world, "quiet", number=2, page_id=world["page"], purpose="view"))
    assert response.status_code == 200, response.text
    assert "engagement.js" not in response.text and "read-notice.js" not in response.text
    assert _visits(reading, world) == []


@pytest.mark.parametrize("live_cursors", [False, True])
def test_page_embed_connect_src_names_the_socket_only_beside_a_presence_tag(
    client, world, reading, switches, live_cursors
):
    switches["artifact_live_cursors"] = live_cursors
    world["service"].repo.update_settings(world["member"]["id"], reader_menu=True)
    plain = _view(client, world, _ticket(world, "p", number=2, page_id=world["page"]), flag="")
    view = _view(client, world, _ticket(world, "v", number=2, page_id=world["page"], purpose="view"))
    assert _connect_src(plain) == "connect-src 'none'"
    assert "presence.js" not in plain.text
    if live_cursors:
        assert 'src="/_static/presence.js"' in view.text
        assert _connect_src(view) == f"connect-src https://{HOST} wss://{HOST}"
    else:
        assert "presence.js" not in view.text
        assert _connect_src(view) == f"connect-src https://{HOST}"


def test_a_page_view_code_minted_with_a_personal_token_is_not_attributed(client, world, reading, switches):
    switches["artifact_live_cursors"] = True
    world["service"].repo.update_settings(world["member"]["id"], reader_menu=True)
    code = _ticket(world, "pat", number=2, page_id=world["page"], purpose="view", binding=TOKEN_BINDING)
    response = _view(client, world, code)
    assert response.status_code == 200, response.text
    assert 'src="/_static/review-helper.js"' in response.text
    assert "engagement.js" not in response.text and "presence.js" not in response.text
    assert _connect_src(response) == f"connect-src https://{HOST}"
    assert _reads(reading, world) == [] and _visits(reading, world) == []
