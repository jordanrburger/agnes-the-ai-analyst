from __future__ import annotations

import pytest
import sqlalchemy as sa
from bs4 import BeautifulSoup

from tests.db_pg.test_artifacts_reader_pg import (  # noqa: F401
    OWNER,
    client,
    config,
    published,
    reader_space,
)

COMPANION = "# Journal\n\nCompanion text for the journal page."
HELPER = "/_static/review-helper.js"
JOURNAL = "<!doctype html><html><body><h1>Journal</h1><p>Alpha bravo charlie delta.</p><script>window.pageProof=1</script></body></html>"


@pytest.fixture
def world(published, reader_space, pg_engine_at_head, monkeypatch):
    from src.artifacts.pages import ArtifactPagesService
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    repo = ArtifactPagesPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: repo)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: repo)
    pages = ArtifactPagesService(published["service"], repo)
    member = published["artifact"]
    page = pages.create(
        actor={"id": OWNER}, artifact_id=member["id"], title="Journal", html=JOURNAL, markdown_source=COMPANION
    )
    return {
        "pages": pages,
        "repo": repo,
        "member": member,
        "page": page,
        "base": f"/p/{member['share_id']}/pages/{page['id']}",
        "share": member["share_id"],
        "commenter": published["commenter"],
        "engine": pg_engine_at_head,
        "service": published["service"],
    }


def _publish(world, html, base_version):
    world["pages"].publish(
        actor={"id": OWNER},
        artifact_id=world["member"]["id"],
        page_id=world["page"]["id"],
        html=html,
        markdown_source=COMPANION,
        base_version=base_version,
    )


def _comment(client, world, **body):
    return client.post(
        f"/p/{world['share']}/comments",
        headers=world["commenter"],
        json={"page_id": world["page"]["id"], "body": "note", **body},
    )


def _listed(client, world, revision):
    return client.get(
        f"/p/{world['share']}/comments",
        headers=world["commenter"],
        params={"page_id": world["page"]["id"], "revision": revision},
    )


def test_page_review_is_the_trusted_wrapper_around_a_sandboxed_frame_without_author_reach(client, world):
    response = client.get(world["base"] + "/review", headers=world["commenter"])
    assert response.status_code == 200
    assert "pageProof" not in response.text and "Alpha bravo" not in response.text
    soup = BeautifulSoup(response.text, "html.parser")
    frame = soup.select_one("#rv-frame")
    assert frame["sandbox"] == ["allow-scripts", "allow-popups", "allow-popups-to-escape-sandbox"]
    assert frame["src"] == world["base"] + "/review/frame?v=1"

    inner = client.get(frame["src"], headers=world["commenter"])
    assert inner.status_code == 200 and "pageProof" in inner.text
    assert HELPER in inner.text and "review.js" not in inner.text
    assert "agnes-artifact.js" not in inner.text and "data-token" not in inner.text
    home_frame = client.get(f"/p/{world['share']}/review/frame?v=1", headers=world["commenter"])
    policy = inner.headers["content-security-policy"]
    assert policy == home_frame.headers["content-security-policy"]
    assert "sandbox allow-scripts" in policy and "allow-same-origin" not in policy
    assert "frame-ancestors 'self'" in policy
    home_wrapper = client.get(f"/p/{world['share']}/review", headers=world["commenter"])
    assert response.headers["content-security-policy"] == home_wrapper.headers["content-security-policy"]


def test_home_review_is_unchanged(client, world):
    response = client.get(f"/p/{world['share']}/review", headers=world["commenter"])
    assert response.status_code == 200
    listed = client.get(f"/p/{world['share']}/comments", headers=world["commenter"]).json()
    assert all("resolution" not in thread for thread in listed["threads"])


def test_page_review_needs_a_readable_published_page_and_the_switches(client, world, monkeypatch):
    base = world["base"]
    member, page, repo = world["member"], world["page"], world["repo"]
    for tail in ("/review", "/v/1/review", "/review/frame?v=1"):
        assert client.get(base + tail).status_code == 200, tail
    for tail in ("/v/9/review", "/review/frame?v=9"):
        assert client.get(base + tail).status_code == 404, tail
    other = f"/p/{world['share']}/pages/ap_{'0' * 32}"
    assert client.get(other + "/review").status_code == 404

    repo.trash(member["id"], page["id"], trashed=True)
    for tail in ("/review", "/v/1/review", "/review/frame?v=1"):
        assert client.get(base + tail).status_code == 404, tail
    repo.trash(member["id"], page["id"], trashed=False)

    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifact_pages SET head_version = NULL WHERE id = :id"), {"id": page["id"]})
    for tail in ("/review", "/review/frame?v=1"):
        assert client.get(base + tail).status_code == 404, tail
    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifact_pages SET head_version = 1 WHERE id = :id"), {"id": page["id"]})

    with monkeypatch.context() as off:
        off.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: False)
        for tail in ("/review", "/review/frame?v=1"):
            assert client.get(base + tail).status_code == 404, tail
        assert client.get(f"/p/{world['share']}/pages/home/review", follow_redirects=False).status_code == 404
    with monkeypatch.context() as off:
        off.setattr("app.artifacts.knowledge.enabled", lambda: False)
        for tail in ("/review", "/review/frame?v=1"):
            assert client.get(base + tail).status_code == 404, tail
    assert client.get(base + "/review").status_code == 200


def test_page_review_redirects_home_and_aliases(client, world):
    from src.artifacts.pages import home_page_id

    share, member = world["share"], world["member"]
    home = client.get(f"/p/{share}/pages/home/v/1/review", follow_redirects=False)
    assert home.status_code == 302 and home.headers["location"] == f"/p/{share}/review?v=1"
    canonical = client.get(f"/p/{share}/pages/{home_page_id(member['id'])}/review", follow_redirects=False)
    assert canonical.headers["location"] == f"/p/{share}/review"
    alias = "ap_" + "c" * 32
    with world["repo"].engine.begin() as conn:
        world["repo"].add_aliases(conn, member["id"], world["page"]["id"], [alias])
    moved = client.get(f"/p/{share}/pages/{alias}/v/1/review", follow_redirects=False)
    assert moved.status_code == 302 and moved.headers["location"] == world["base"] + "/v/1/review"
    assert client.get(f"/p/{share}/pages/{alias}/review/frame?v=1").status_code == 404


def test_page_review_keeps_the_link_language_on_the_home_redirect_and_the_frame(client, world):
    from urllib.parse import parse_qsl, urlsplit

    share = world["share"]
    home = client.get(f"/p/{share}/pages/home/v/1/review?lang=en", follow_redirects=False)
    assert home.status_code == 302 and home.headers["location"] == f"/p/{share}/review?v=1&lang=en"
    doubled = client.get(f"/p/{share}/pages/home/v/1/review?lang=en&lang=cs", follow_redirects=False)
    assert doubled.headers["location"] == f"/p/{share}/review?v=1"
    response = client.get(world["base"] + "/review?lang=pt-BR", headers=world["commenter"])
    frame = urlsplit(BeautifulSoup(response.text, "html.parser").select_one("#rv-frame")["src"])
    assert (frame.path, parse_qsl(frame.query)) == (world["base"] + "/review/frame", [("v", "1"), ("lang", "pt-BR")])
    assert client.get(frame.geturl(), headers=world["commenter"]).status_code == 200


def test_a_comment_from_page_review_lands_on_that_page_and_revision_with_its_resolution(client, world):
    _publish(world, JOURNAL.replace("Alpha bravo", "Alpha"), 1)
    created = _comment(client, world, version=2, exact="charlie", prefix="Alpha ")
    assert created.status_code == 201, created.text
    assert created.json()["version_number"] == 2
    with world["engine"].connect() as conn:
        row = conn.execute(
            sa.text("SELECT page_id, version_number FROM artifact_comment_threads WHERE artifact_id = :id"),
            {"id": world["member"]["id"]},
        ).one()
    assert tuple(row) == (world["page"]["id"], 2)

    listed = _listed(client, world, 2).json()
    thread = listed["threads"][0]
    assert thread["resolution"] == {"revision": 2, "state": "found"}
    assert thread["anchor"] == {"revision": 2, "exact": "charlie", "prefix": "Alpha ", "suffix": ""}
    home = client.get(f"/p/{world['share']}/comments", headers=world["commenter"]).json()
    assert home["threads"] == []


def test_an_anchor_is_resolved_against_the_viewed_revision_and_the_original_stays(client, world):
    first = _comment(client, world, version=1, exact="bravo", prefix="Alpha ")
    second = _comment(client, world, version=1, exact="charlie")
    assert first.status_code == second.status_code == 201
    _publish(world, JOURNAL.replace("bravo", "echo"), 1)
    _publish(world, JOURNAL.replace("bravo", "echo").replace("charlie", "foxtrot"), 2)

    def states(revision):
        listed = _listed(client, world, revision)
        assert listed.status_code == 200, listed.text
        return {
            t["anchor"]["exact"]: (t["resolution"]["revision"], t["resolution"]["state"], t["anchor"]["revision"])
            for t in listed.json()["threads"]
        }

    assert states(1) == {"bravo": (1, "found", 1), "charlie": (1, "found", 1)}
    assert states(2) == {"bravo": (2, "missing", 1), "charlie": (2, "found", 1)}
    assert states(3) == {"bravo": (3, "missing", 1), "charlie": (3, "missing", 1)}
    assert states(1) == {"bravo": (1, "found", 1), "charlie": (1, "found", 1)}
    assert _listed(client, world, 9).status_code == 404


@pytest.mark.parametrize(
    ("html", "prefix", "state"),
    [
        ("<html><body><p>one apple here</p><p>one apple there</p></body></html>", "one ", "ambiguous"),
        ("<html><body><p>red apple</p><p>green apple</p></body></html>", "green ", "found"),
    ],
    ids=["same-context-is-ambiguous", "distinct-context-is-found"],
)
def test_a_repeated_quote_resolves_by_its_context_in_the_viewed_revision(client, world, html, prefix, state):
    _publish(world, html, 1)
    assert _comment(client, world, version=2, exact="apple", prefix=prefix).status_code == 201
    assert _listed(client, world, 2).json()["threads"][0]["resolution"]["state"] == state


def test_requests_after_access_is_revoked_answer_404(client, world, monkeypatch):
    from app.artifacts import reader_auth

    world["service"].set_visibility(actor={"id": OWNER}, artifact_id=world["member"]["id"], visibility="instance")
    assert client.get(world["base"] + "/review", headers=world["commenter"]).status_code == 200
    assert _listed(client, world, 1).status_code == 200
    previous = reader_auth.reader_level
    monkeypatch.setattr(
        reader_auth, "reader_level", lambda user, artifact: None if user.get("id") else previous(user, artifact)
    )
    assert client.get(world["base"] + "/review", headers=world["commenter"]).status_code == 404
    assert client.get(world["base"] + "/review/frame?v=1", headers=world["commenter"]).status_code == 404
    assert _listed(client, world, 1).status_code == 404
    assert _comment(client, world, version=1, exact="bravo").status_code == 404


def test_page_comment_links_open_page_review_and_the_menu_comment_link_follows_the_revision(client, world):
    created = _comment(client, world, version=1, exact="bravo")
    thread = created.json()
    url = world["service"].comment_url(world["member"], thread["id"], page_id=world["page"]["id"])
    assert url.endswith(f"/pages/{world['page']['id']}/review#rv-thread-{thread['id']}")
    reply = world["service"].comment_url(world["member"], thread["id"], "r1", page_id=world["page"]["id"])
    assert reply.endswith(f"/pages/{world['page']['id']}/review#rv-reply-r1")
    home = world["service"].comment_url(world["member"], thread["id"])
    assert home.endswith(f"/review#rv-thread-{thread['id']}") and "/pages/" not in home
    world["service"].update_settings(actor={"id": OWNER}, artifact_id=world["member"]["id"], reader_menu=True)
    page = client.get(world["base"] + "/v/1", headers=world["commenter"])
    menu = BeautifulSoup(page.text, "html.parser").select_one('script[src="/_static/reader-menu.js"]')
    assert menu["data-may-comment"] == "1" and menu["data-page"] == world["page"]["id"] and menu["data-version"] == "1"


def test_the_default_resolution_follows_the_displayed_head_and_home_stays_plain(client, world):
    _publish(world, JOURNAL.replace("bravo", "echo"), 1)
    assert _comment(client, world, version=1, exact="bravo").status_code == 201
    plain = client.get(
        f"/p/{world['share']}/comments", headers=world["commenter"], params={"page_id": world["page"]["id"]}
    ).json()
    assert plain["threads"][0]["resolution"] == {"revision": 2, "state": "missing"}
    assert plain["threads"][0]["anchor"]["revision"] == 1
    home = client.get(f"/p/{world['share']}/comments", headers=world["commenter"], params={"page_id": "home"})
    assert home.status_code == 200 and all("resolution" not in t for t in home.json()["threads"])


def test_a_trashed_page_is_hidden_from_readers_with_and_without_a_revision(client, world):
    world["repo"].trash(world["member"]["id"], world["page"]["id"], trashed=True)
    for revision in (None, 1):
        params = {"page_id": world["page"]["id"], **({"revision": revision} if revision else {})}
        assert client.get(f"/p/{world['share']}/comments", headers=world["commenter"], params=params).status_code == 404


def test_a_numbered_comment_on_an_unpublished_page_is_refused(client, world):
    with world["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_pages SET head_version = NULL WHERE id = :id"), {"id": world["page"]["id"]}
        )
    assert _comment(client, world, version=1, body="still accepted").status_code == 404
    with world["engine"].connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_comment_threads")).scalar() == 0


def test_page_comment_calls_follow_the_switches_and_the_threads_page(client, world, monkeypatch):
    thread = _comment(client, world, version=1, exact="bravo").json()
    base = f"/p/{world['share']}/comments/{thread['id']}"
    page = world["page"]["id"]
    ok = client.post(
        base + "/status",
        headers=world["commenter"],
        json={"status": "dismissed", "page_id": page, "revision": 1},
    )
    assert ok.status_code == 200, ok.text
    other = "ap_" + "0" * 32
    for body in ({"page_id": other}, {"page_id": page, "revision": 9}):
        refused = client.post(base + "/replies", headers=world["commenter"], json={"body": "x", **body})
        assert refused.status_code == 404, body
    with monkeypatch.context() as off:
        off.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: False)
        params = {"page_id": page}
        assert client.get(f"/p/{world['share']}/comments", headers=world["commenter"], params=params).status_code == 404
        assert _comment(client, world, version=1, exact="bravo").status_code == 404
        reply = client.post(base + "/replies", headers=world["commenter"], json={"body": "x", "page_id": page})
        assert reply.status_code == 404


def test_the_page_frame_carries_no_form_helper_even_when_form_responses_are_on(client, world):
    world["service"].update_settings(actor={"id": OWNER}, artifact_id=world["member"]["id"], form_responses=True)
    inner = client.get(world["base"] + "/review/frame?v=1", headers=world["commenter"])
    assert "form-responses" not in inner.text and "agnes-artifact.js" not in inner.text


def test_reply_and_status_without_a_page_follow_the_threads_own_page(client, world, monkeypatch):
    thread = _comment(client, world, version=1, exact="bravo").json()
    base = f"/p/{world['share']}/comments/{thread['id']}"
    assert client.post(base + "/replies", headers=world["commenter"], json={"body": "x"}).status_code == 201
    with monkeypatch.context() as off:
        off.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: False)
        assert client.post(base + "/replies", headers=world["commenter"], json={"body": "y"}).status_code == 404
        assert (
            client.post(base + "/status", headers=world["commenter"], json={"status": "dismissed"}).status_code == 404
        )
        home = client.post(
            f"/p/{world['share']}/comments", headers=world["commenter"], json={"body": "home note"}
        ).json()
        reply = client.post(
            f"/p/{world['share']}/comments/{home['id']}/replies", headers=world["commenter"], json={"body": "z"}
        )
        assert reply.status_code == 201


def test_a_quote_repeated_only_in_a_script_literal_is_still_found(client, world):
    _publish(world, "<html><body><p>Alpha bravo</p><script>var label = 'bravo';</script></body></html>", 1)
    assert _comment(client, world, version=2, exact="bravo").status_code == 201
    assert _listed(client, world, 2).json()["threads"][0]["resolution"]["state"] == "found"


@pytest.fixture
def manager(client, world, monkeypatch):
    from app import switches
    from app.artifacts import reader_auth
    from app.artifacts.edit_entry import EditEntry
    from src.artifacts import working_copies as wc

    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "artifact_web_editor" else real_switch(name)
    )
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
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
    state = {"route": "editor", "calls": []}

    class Spy:
        def edit_route(self, user_id, artifact, page_id=None):
            state["calls"].append(page_id)
            return state["route"], None, None

    monkeypatch.setattr(wc, "working_copies", lambda: Spy())
    world["service"].update_settings(actor={"id": OWNER}, artifact_id=world["member"]["id"], reader_menu=True)
    state["EditEntry"] = EditEntry
    return state


def _menu(client, path, headers):
    page = client.get(path, headers=headers)
    assert page.status_code == 200, page.text
    return BeautifulSoup(page.text, "html.parser").select_one('script[src="/_static/reader-menu.js"]')


def test_the_subpage_menu_offers_edit_for_the_head_revision_only(client, world, manager):
    _publish(world, JOURNAL.replace("bravo", "echo"), 1)
    owner = {"x-test-user": OWNER}
    page_id = world["page"]["id"]
    head = _menu(client, world["base"], owner)
    assert head["data-edit"].endswith(f"/artifacts/{world['member']['id']}?edit=1&page={page_id}")
    assert manager["calls"] == [page_id]
    manager["calls"].clear()
    old = _menu(client, world["base"] + "/v/1", owner)
    assert not old.has_attr("data-edit")
    assert manager["calls"] == []


def test_the_subpage_menu_follows_the_page_edit_entry(client, world, manager):
    owner = {"x-test-user": OWNER}
    manager["route"] = "agnes"
    agnes = _menu(client, world["base"], owner)
    assert "?edit=1" not in agnes["data-edit"] and agnes["data-edit"].startswith("https://agnes.example.com/")
    assert agnes["data-edit-label"].startswith("Edit with ")
    manager["route"] = "none"
    assert not _menu(client, world["base"], owner).has_attr("data-edit")
    assert not _menu(client, world["base"], world["commenter"]).has_attr("data-edit")


def test_page_edit_entry_is_refused_to_a_reader_and_for_a_page_that_is_not_there(client, world, manager):
    from app.artifacts.edit_entry import page_edit_entry

    owner = {"id": OWNER}
    pub = world["member"]
    entry = page_edit_entry(None, owner, pub, "owner", world["page"]["id"])
    assert entry is not None and entry.state == "edit"
    assert page_edit_entry(None, owner, pub, "read", world["page"]["id"]) is None
    assert page_edit_entry(None, owner, pub, "owner", "ap_" + "0" * 32) is None
    world["repo"].trash(world["member"]["id"], world["page"]["id"], trashed=True)
    assert page_edit_entry(None, owner, pub, "owner", world["page"]["id"]) is None


def test_the_reader_offers_selection_commenting_only_while_the_switch_is_on(client, world, monkeypatch):
    from app import switches

    world["service"].update_settings(actor={"id": OWNER}, artifact_id=world["member"]["id"], reader_menu=True)
    for path in (world["base"], f"/p/{world['share']}"):
        assert _menu(client, path, world["commenter"])["data-selection-comment"] == "1"
    assert not _menu(client, f"/p/{world['share']}/v/1", world["commenter"]).has_attr("data-selection-comment")
    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: False if name == "artifact_knowledge_spaces" else real_switch(name)
    )
    assert not _menu(client, f"/p/{world['share']}", world["commenter"]).has_attr("data-selection-comment")


def test_a_subpage_and_its_review_frame_follow_the_embeds_switch(client, world, monkeypatch):
    from app import switches

    state = {"on": False}
    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "artifact_embeds" else real_switch(name)
    )
    routes = ((world["base"], "top"), (world["base"] + "/review/frame?v=1", "framed"))
    for path, _mode in routes:
        response = client.get(path, headers=world["commenter"])
        assert response.status_code == 200, path
        assert "frame-src 'none'" in response.headers["content-security-policy"]
        assert "/_static/embeds.js" not in response.text
    state["on"] = True
    for path, mode in routes:
        response = client.get(path, headers=world["commenter"])
        assert response.status_code == 200, path
        csp = response.headers["content-security-policy"]
        assert "frame-src https://docs.google.com/spreadsheets/ https://docs.google.com/document/;" in csp
        assert f'data-mode="{mode}"' in response.text
        assert 'data-google="on"' in response.text


def test_a_comment_says_when_its_passage_no_longer_matches_what_readers_see(client, world):
    from tests.db_pg.test_artifacts_reader_pg import MARKDOWN, QUOTE

    share = world["share"]
    created = client.post(
        f"/p/{share}/comments", headers=world["commenter"], json={"version": 2, "exact": QUOTE, "body": "which?"}
    )
    assert created.status_code == 201, created.text
    before = client.get(f"/p/{share}/comments", headers=world["commenter"]).json()["threads"][0]
    world["service"].submit_version(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=world["member"]["id"],
        content={"markdown": MARKDOWN.replace("eleven", "twelve")},
        note=None,
        base_version=2,
        title=None,
        design_system_ref=None,
    )
    after = client.get(f"/p/{share}/comments", headers=world["commenter"]).json()["threads"][0]

    assert (before["anchor_stale"], after["anchor_stale"]) == (False, True)
    assert "resolution" not in after
