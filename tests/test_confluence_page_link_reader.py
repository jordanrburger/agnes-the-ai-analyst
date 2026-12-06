from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

PATH = "/p/confluence/cloud-12345/123"
NOTICE = "This page is not available here"


class _Mapped:
    def __init__(self, row):
        self.row = row

    def imported_page(self, cloud_id, page_id):
        return self.row if (cloud_id, page_id) == ("cloud-12345", "123") else None


def _mapping(**over):
    row = {
        "artifact_id": "pub_1",
        "page_id": "ap_" + "a" * 32,
        "share_id": "sharE1",
        "artifact_status": "draft",
        "is_home": False,
        "page_trashed_at": None,
        "page_exists": True,
    }
    row.update(over)
    return row


@pytest.fixture
def link_env(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True, "row": _mapping(), "site": ""}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "confluence_import" else real(name)
    )
    monkeypatch.setattr("src.repositories.knowledge_imports_repo", lambda: _Mapped(state["row"]))
    monkeypatch.setattr("src.knowledge_import.settings.allowed_site", lambda: state["site"])
    return state


def _get(client, path=PATH):
    return client.get(path, follow_redirects=False, headers={"accept": "text/html"})


def test_an_imported_page_the_caller_may_read_redirects_to_its_reader_page(reader_client, link_env):
    response = _get(reader_client)
    assert response.status_code == 302
    assert response.headers["location"] == "/p/sharE1/pages/ap_" + "a" * 32


def test_the_home_page_redirects_to_the_artifact(reader_client, link_env):
    link_env["row"] = _mapping(is_home=True, page_exists=False)
    assert _get(reader_client).headers["location"] == "/p/sharE1"


def test_trashed_and_not_imported_answer_the_same_notice(reader_client, link_env):
    link_env["row"] = None
    missing = _get(reader_client)
    assert missing.status_code == 404 and NOTICE in missing.text

    link_env["row"] = _mapping(artifact_status="trashed")
    trashed_artifact = _get(reader_client)
    link_env["row"] = _mapping(page_trashed_at=datetime(2026, 1, 1, tzinfo=UTC))
    trashed_page = _get(reader_client)

    for response in (trashed_artifact, trashed_page):
        assert response.status_code == 404
        assert response.text == missing.text


def test_a_caller_without_reader_identity_is_signed_in_and_returned_to_the_page(reader_client, reader_state, link_env):
    reader_state["artifact"]["visibility"] = "instance"
    response = _get(reader_client)
    assert response.status_code == 401
    assert NOTICE not in response.text
    cookies = " ".join(response.headers.get_list("set-cookie"))
    assert "pub_hs_next=" in cookies
    assert "%2Fp%2FsharE1%2Fpages%2Fap_" + "a" * 32 in cookies


def test_a_password_locked_artifact_answers_the_same_notice(reader_client, reader_state, link_env):
    missing_link = _get(reader_client, "/p/confluence/cloud-12345/124")
    reader_state["artifact"]["password_hash"] = "x"
    locked = _get(reader_client, PATH)
    assert locked.status_code == 404
    assert NOTICE in locked.text and "sharE1" not in locked.text
    assert missing_link.status_code == 404


@pytest.mark.parametrize("bad", ["/p/confluence/cloud-12345/abc", "/p/confluence/cloud-12345/1x", "/p/confluence/a/1"])
def test_an_id_that_is_not_numeric_or_a_cloud_id_is_refused(reader_client, link_env, bad):
    response = _get(reader_client, bad)
    assert response.status_code == 404
    assert "location" not in response.headers


def test_the_notice_links_to_the_original_only_while_the_site_is_configured(reader_client, link_env):
    link_env["row"] = None
    assert "viewpage.action" not in _get(reader_client).text
    link_env["site"] = "acme.atlassian.net"
    assert 'href="https://acme.atlassian.net/wiki/pages/viewpage.action?pageId=123"' in _get(reader_client).text
    assert "viewpage.action" not in _get(reader_client, "/p/confluence/cloud-12345/abc").text


def test_with_the_switch_off_the_route_is_not_found_and_shows_no_notice(reader_client, link_env):
    link_env["on"] = False
    response = _get(reader_client)
    assert response.status_code == 404
    assert NOTICE not in response.text and "location" not in response.headers


def _row(page_id, parent=None, position=0, **over):
    row = {
        "id": page_id,
        "title": page_id.upper(),
        "parent_page_id": parent,
        "position": position,
        "tree_position": None,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "head_version": 1,
        "trashed_at": None,
    }
    row.update(over)
    return row


class _Sidebar:
    def __init__(self, rows, truncated=False):
        self.rows, self.truncated, self.calls = rows, truncated, []

    def sidebar_pages(self, artifact_id, current, budget):
        self.calls.append((artifact_id, current, budget))
        return self.rows, self.truncated


@pytest.fixture
def tree_env(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True, "repo": _Sidebar([])}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "confluence_import" else real(name)
    )
    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: True)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: state["repo"])
    return state


def _ctx():
    return SimpleNamespace(artifact_id="pub_1", share_id="sharE1", artifact={"head_version": 1, "title": "Space home"})


def test_a_nested_pages_tree_carries_ancestors_and_children_and_omits_a_trashed_page(tree_env):
    from app.api.artifacts_reader import _tree_tail

    tree_env["repo"] = _Sidebar(
        [
            _row("ap_a"),
            _row("ap_b", "ap_a"),
            _row("ap_c", "ap_b"),
            _row("ap_gone", "ap_b", 1, trashed_at=datetime(2026, 2, 1, tzinfo=UTC)),
        ]
    )
    html = _tree_tail(_ctx(), None, "ap_b").decode()
    assert '<a href="/p/sharE1/pages/ap_b" aria-current="page">AP_B</a>' in html
    assert html.index(">Space home</a>") < html.index(">AP_A</a>") < html.index(">AP_B</a>") < html.index(">AP_C</a>")
    assert "AP_GONE" not in html
    assert tree_env["repo"].calls == [("pub_1", "ap_b", 150)]


def test_a_tree_past_the_budget_links_to_the_full_list(tree_env):
    from app.api.artifacts_reader import _tree_tail

    tree_env["repo"] = _Sidebar([_row("ap_a")], truncated=True)
    html = _tree_tail(_ctx(), None, None).decode()
    assert 'href="/p/sharE1/pages">More pages</a>' in html


def test_with_the_switch_off_the_reader_response_gets_no_tree(tree_env):
    from app.api.artifacts_reader import _tree_tail

    tree_env["repo"] = _Sidebar([_row("ap_a")])
    tree_env["on"] = False
    assert _tree_tail(_ctx(), None, "ap_a") == b""
    assert tree_env["repo"].calls == []
