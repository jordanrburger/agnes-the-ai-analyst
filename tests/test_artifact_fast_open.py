from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state

PATH = "/artifacts/pub_1"
NAVIGATION = {"Accept": "text/html", "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"}


@pytest.fixture
def opened(shared_app, seeded_app, artifacts_on, reader_state, artifact, monkeypatch):
    import app.switches
    import src.artifacts.secrets as secrets

    artifact.update(visibility="instance", owner_user_id="analyst1", open_as="viewer")
    switches = {
        "artifact_viewer": True,
        "artifact_knowledge_spaces": False,
        "artifact_space_reader": False,
        "artifact_agnes_panel": False,
        "artifact_web_editor": False,
        "artifact_settings_redesign": False,
    }
    real_switch = app.switches.switch_value
    monkeypatch.setattr(
        "app.switches.switch_value", lambda name: switches[name] if name in switches else real_switch(name)
    )
    minted: list[str] = []
    real_code = secrets.new_handoff_code

    def counted() -> str:
        minted.append(real_code())
        return minted[-1]

    monkeypatch.setattr(secrets, "new_handoff_code", counted)
    main = TestClient(shared_app, base_url=_fx.MAIN_URL, cookies={"access_token": seeded_app["analyst_token"]})
    reader = TestClient(shared_app, base_url=_fx.BASE_URL)
    return SimpleNamespace(
        main=main,
        reader=reader,
        artifact=artifact,
        service=reader_state["service"],
        config=artifacts_on,
        switches=switches,
        minted=minted,
        token=seeded_app["analyst_token"],
        other_token=seeded_app["viewer_token"],
        patch=monkeypatch,
    )


def _prepared(response) -> dict | None:
    found = re.search(r"csrf_token \} = (\{.*\});", response.text)
    return json.loads(found.group(1)) if found else None


def test_a_signed_in_open_carries_one_spendable_frame(opened):
    response = opened.main.get(PATH + "?utm_source=chat&lang=cs", headers=NAVIGATION)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    prepared = _prepared(response)
    frame = prepared["frame"]
    assert prepared["path"] == "/api/artifacts/pub_1?include=viewer"
    assert prepared["identity"] == response.headers["X-Agnes-Ident"]
    assert (frame["version"], frame["lang"]) == (1, "cs")
    assert frame["src"] == (f"{_fx.BASE_URL}/p/sharE1/v/1/embed?c={opened.minted[0]}&view=1&utm_source=chat&lang=cs")
    assert frame["ticket"]
    assert len(opened.minted) == 1
    assert "embed-gate.js" not in opened.reader.get(frame["src"]).text
    assert "embed-gate.js" in opened.reader.get(frame["src"]).text


def test_preparing_is_audited_once_and_records_no_read(opened):
    rows: list[dict] = []
    reads: list[tuple] = []
    opened.patch.setattr("app.web.artifact_open.log_safe", lambda **row: rows.append(row))
    opened.patch.setattr("app.api.artifacts_reader._record_read", lambda *args, **kwargs: reads.append(args))

    frame = _prepared(opened.main.get(PATH, headers=NAVIGATION))["frame"]

    assert rows == [
        {
            "user_id": "analyst1",
            "action": "artifact.embed_code.create",
            "resource": "pub_1",
            "params": {"via": "page_open"},
        }
    ]
    assert reads == []
    opened.reader.get(frame["src"])
    assert len(reads) == 1


def test_the_frame_carries_the_read_before_this_open(opened):
    opened.artifact["readership_enabled"] = True
    rows = [{"user_id": "analyst1", "last_read_at": "2026-11-23T08:00:00+00:00", "version_number": 3}]
    opened.service.reads = SimpleNamespace(readers=lambda artifact_id: list(rows))

    def recorded(*args, **kwargs):
        rows[:] = [{"user_id": "analyst1", "last_read_at": "2026-11-24T08:00:00+00:00", "version_number": 1}]

    opened.patch.setattr("app.api.artifacts_reader._record_read", recorded)
    frame = _prepared(opened.main.get(PATH, headers=NAVIGATION))["frame"]
    opened.reader.get(frame["src"])

    assert rows[0]["version_number"] == 1
    assert frame["last_read"] == {"version": 3, "at": "2026-11-23T08:00:00+00:00"}


def test_a_return_link_to_the_list_is_plain_and_stays_out_of_the_frame(opened):
    frame = _prepared(opened.main.get(PATH + "?return=%2Fartifacts%3Fview%3Dmine", headers=NAVIGATION))["frame"]
    assert "return" not in frame["src"]
    elsewhere = _prepared(opened.main.get(PATH + "?return=%2F%2Fevil.example", headers=NAVIGATION))
    assert elsewhere["frame"] is None


@pytest.mark.parametrize(
    ("pages", "space", "level", "space_levels", "contents"),
    [
        (False, None, "read", {"s1": None, "s2": "read"}, True),
        (False, None, "read", {"s1": None}, False),
        (True, {"home_mode": "authored", "navigation_enabled": False}, "read", {}, True),
        (False, {"home_mode": "authored", "navigation_enabled": False}, "read", {}, False),
    ],
)
def test_contents_is_announced_by_what_the_reader_can_see(
    opened, reader_state, pages, space, level, space_levels, contents
):
    opened.switches.update(artifact_knowledge_spaces=True, artifact_space_reader=True)
    listed = [{"space_artifact_id": key} for key in space_levels]
    spaces = SimpleNamespace(get=lambda i: space, list_spaces=lambda i, **kwargs: listed)
    reader_state["repo"].get_many = lambda ids: {key: {"id": key, "status": "draft"} for key in ids}
    opened.patch.setattr("app.artifacts.access.effective_level", lambda user, pub: level)
    opened.patch.setattr("app.artifacts.access.effective_levels", lambda user, rows: {k: space_levels[k] for k in rows})
    opened.patch.setattr("src.repositories.artifact_spaces_repo", lambda: spaces)
    opened.patch.setattr("src.repositories.artifact_pages_repo", lambda: SimpleNamespace(has_any=lambda i: pages))
    assert _prepared(opened.main.get(PATH, headers=NAVIGATION))["frame"]["contents"] is contents


def test_an_unchanged_working_copy_still_opens_on_the_published_page(opened):
    _html_working_copy(opened)
    rows = [{"revision": 0, "html_sha256": "a"}, {"revision": 2, "html_sha256": "a"}]
    copies = SimpleNamespace(
        get=lambda artifact_id, owner: {"id": "wc1", "revision": 2}, list_revisions=lambda copy_id: rows
    )
    opened.patch.setattr("src.repositories.artifact_html_working_copies_repo", lambda: copies)
    assert _prepared(opened.main.get(PATH, headers=NAVIGATION))["frame"]["version"] == 1


@pytest.mark.parametrize(("level", "version"), [("read", 1), ("manage", 2)])
def test_the_frame_is_the_version_the_metadata_names(opened, reader_state, level, version):
    repo = reader_state["repo"]
    repo.versions.append(_fx.make_version(2))
    repo.newest_approved_live_version = lambda artifact_id, head, policy: 1
    opened.artifact.update(head_version=2, data_mode="viewer", owner_user_id="somebody-else")
    opened.switches["artifact_reader_version"] = True
    opened.patch.setattr("app.artifacts.access.effective_level", lambda user, pub: level)
    opened.patch.setattr("src.artifacts.owner_only_data.owner_only_chat_live_data", lambda pub, row: False)

    prepared = _prepared(opened.main.get(PATH, headers=NAVIGATION))

    assert prepared["frame"]["version"] == version
    assert f"/v/{version}/embed?" in prepared["frame"]["src"]
    assert len(opened.minted) == 1


def test_nothing_is_prepared_when_the_reader_sees_no_version(opened):
    opened.patch.setattr("src.artifacts.code_review.as_seen_at", lambda pub, level: {**pub, "head_version": None})
    assert _prepared(opened.main.get(PATH, headers=NAVIGATION))["frame"] is None
    assert opened.minted == []


def _prefetch(o):
    return PATH, {**NAVIGATION, "Sec-Purpose": "prefetch;prerender"}


def _inside_a_frame(o):
    return PATH, {**NAVIGATION, "Sec-Fetch-Dest": "iframe"}


def _bearer(o):
    return PATH, {**NAVIGATION, "Authorization": f"Bearer {o.token}"}


def _access_token_cookie(o):
    o.patch.setattr("app.artifacts.reader_auth.origin_credential", lambda request: {"k": "pat", "jti": "j"})
    return PATH, NAVIGATION


def _agent_driven(o):
    o.patch.setattr("app.auth.dependencies.non_interactive_credential_kind", lambda request: "agent_session")
    return PATH, NAVIGATION


def _view_as(o):
    o.patch.setattr("src.source_access.principal.is_view_as", lambda user: True)
    return PATH, NAVIGATION


def _asked_version(o):
    return PATH + "?version=1", NAVIGATION


def _standalone(o):
    return PATH + "?standalone=1", NAVIGATION


def _password(o):
    o.artifact.update(visibility="public", password_hash="x")
    return PATH, NAVIGATION


def _full_page(o):
    o.artifact["open_as"] = "full_page"
    return PATH, NAVIGATION


def _nothing_published(o):
    o.artifact["head_version"] = None
    return PATH, NAVIGATION


def _trashed(o):
    o.artifact["status"] = "trashed"
    return PATH, NAVIGATION


def _viewer_off(o):
    o.switches["artifact_viewer"] = False
    return PATH, NAVIGATION


def _index_home(o):
    o.switches.update(artifact_knowledge_spaces=True, artifact_space_reader=True)
    spaces = SimpleNamespace(get=lambda artifact_id: {"home_mode": "index"})
    o.patch.setattr("src.repositories.artifact_spaces_repo", lambda: spaces)
    return PATH, NAVIGATION


def _html_working_copy(o):
    o.service._user_id = lambda actor, required=True: actor["id"]
    o.patch.setattr("src.artifacts.html_working_copies.enabled", lambda: True)
    rows = [{"revision": 0, "html_sha256": "a"}, {"revision": 1, "html_sha256": "b"}]
    copies = SimpleNamespace(
        get=lambda artifact_id, owner: {"id": "wc1", "revision": 1}, list_revisions=lambda copy_id: rows
    )
    o.patch.setattr("src.repositories.artifact_html_working_copies_repo", lambda: copies)
    return PATH, NAVIGATION


def _draft_bar(o):
    o.config["status_bars_draft_mode"] = "full"
    o.patch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    return PATH, NAVIGATION


def _ends_soon(o):
    o.artifact.update(status="final", expires_at=(datetime.now(UTC) + timedelta(days=3)).isoformat())
    return PATH, NAVIGATION


def _offered_to_the_reader(o):
    o.patch.setattr("app.artifacts.access.effective_level", lambda user, pub: "manage")
    o.patch.setattr("src.artifacts.ownership_offers.detail_for", lambda pub, user: {"status": "pending"})
    return PATH, NAVIGATION


def _unpublished_changes(o):
    o.switches["artifact_web_editor"] = True
    o.patch.setattr("src.artifacts.markdown_agnes_edits.MarkdownAgnesEdits.pending", lambda self, actor, i: {"id": "c"})
    return PATH, NAVIGATION


def _no_access(o):
    o.main.cookies.set("access_token", o.other_token)
    return PATH, NAVIGATION


def _broken_coordination(o):
    def fail():
        raise RuntimeError("down")

    o.patch.setattr("app.coordination.factory.coordination", fail)
    return PATH, NAVIGATION


REFUSED = {
    "request": (_prefetch, _inside_a_frame, _bearer, _asked_version, _standalone, _access_token_cookie, _agent_driven),
    "person": (_view_as, _no_access, _viewer_off, _broken_coordination),
    "artifact": (
        _password,
        _full_page,
        _nothing_published,
        _trashed,
        _index_home,
        _html_working_copy,
        _draft_bar,
        _ends_soon,
        _offered_to_the_reader,
        _unpublished_changes,
    ),
}


@pytest.mark.parametrize("kind", REFUSED)
def test_every_other_open_gets_the_page_without_a_code(opened, kind):
    for arrange in REFUSED[kind]:
        before = (dict(opened.artifact), dict(opened.switches), dict(opened.config))
        with pytest.MonkeyPatch.context() as opened.patch:
            path, headers = arrange(opened)
            response = opened.main.get(path, headers=headers)
        for live, saved in zip((opened.artifact, opened.switches, opened.config), before, strict=True):
            live.clear()
            live.update(saved)
        opened.main.cookies.set("access_token", opened.token)
        minted, opened.minted[:] = list(opened.minted), []

        assert response.status_code < 500, arrange.__name__
        assert "/embed?c=" not in response.text, arrange.__name__
        assert (_prepared(response) or {}).get("frame") is None, arrange.__name__
        assert arrange is _broken_coordination or minted == [], arrange.__name__
    assert _prepared(opened.main.get(PATH, headers=NAVIGATION))["frame"] is not None
