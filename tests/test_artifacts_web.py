"""Artifacts web section — `/artifacts`, `/artifacts/design-systems`,
`/artifacts/{id}` (plan Task 11, spec §19).

Same DuckDB-side-service-faked idiom as `tests/test_artifacts_api.py`
(whose docstring explains why: `artifacts_repo()` and friends are
Postgres-only, A3 ratchet, so exercising the WEB routes' rendering/gating
logic against `seeded_app` needs `ArtifactsService` and
`require_artifact_level`'s gate faked via `app.dependency_overrides` /
`monkeypatch` — the real, unfaked end-to-end path is the PG contract
tests). The page routes call `app.api.artifacts._service` /
`_require_read` as PLAIN FUNCTIONS (not `Depends(...)`, see
`app/web/router.py`'s module note above the three routes), so THIS file's
fixture monkeypatches the module attributes directly rather than only
`app.dependency_overrides` — the mechanism `test_artifacts_api.py` uses
for its `Depends(...)`-bound routes.
"""

from __future__ import annotations

import pytest

from app.api import artifacts
from app.artifacts.access import human_id
from tests.artifacts.fakes import FakeObjectStore
from tests.test_artifacts_api import FakeArtifactsRepo, FakeCommentsRepo, _fake_require_level


class FakeDesignSystemsRepo:
    """Enough of `DesignSystemsPgRepository` for `svc.design_systems.list()`."""

    def list(self, *, owner_user_id=None, limit=200):
        return []


class FakeDecisionsRepo:
    def list(self, artifact_id):
        return []


class FakeExampleImportsRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def get(self, example_slug):
        return self.rows.get(example_slug)

    def list(self):
        return [self.rows[slug] for slug in sorted(self.rows)]

    def upsert(self, example_slug, artifact_id, version_number, content_digest, imported_by):
        self.rows[example_slug] = {
            "example_slug": example_slug,
            "artifact_id": artifact_id,
            "imported_version_number": version_number,
            "content_digest": content_digest,
            "imported_by": imported_by,
        }


def _fake_effective_level(user, artifact):
    if artifact["owner_user_id"] == human_id(user):
        return "owner"
    if artifact["visibility"] == "instance" and artifact["instance_audience"] == "everyone":
        return "read"
    return None


@pytest.fixture
def fake_imports(web_client) -> FakeExampleImportsRepo:
    return web_client.example_imports


@pytest.fixture
def fake_repo() -> FakeArtifactsRepo:
    return FakeArtifactsRepo()


@pytest.fixture
def fake_comments_repo() -> FakeCommentsRepo:
    return FakeCommentsRepo()


@pytest.fixture
def fake_config() -> dict:
    return {
        "enabled": True,
        "host": "hub.agnes.example.com",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }


@pytest.fixture
def fake_service(fake_repo, fake_comments_repo, fake_config):
    from app.instance_config import artifacts_limits
    from src.artifacts.decisions import Decisions
    from src.artifacts.service import ArtifactsService

    service = ArtifactsService(
        repo=fake_repo,
        comments_repo=fake_comments_repo,
        store=FakeObjectStore(),
        limits=artifacts_limits(),
        config=fake_config,
        design_systems_repo=FakeDesignSystemsRepo(),
    )
    service._decisions = Decisions(service, FakeDecisionsRepo())
    return service


@pytest.fixture
def web_client(seeded_app, fake_service, fake_repo, fake_config, monkeypatch):
    """`seeded_app`'s TestClient, with the Artifacts service/gate faked
    for both the REST-API `Depends(...)` path and the web pages' plain
    function calls."""
    app = seeded_app["client"].app

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    monkeypatch.setattr(artifacts, "_service", lambda: fake_service)
    example_imports = FakeExampleImportsRepo()
    monkeypatch.setattr("app.api.content_system_examples._repo", lambda: example_imports)
    monkeypatch.setattr("app.api.content_system_examples.effective_level", _fake_effective_level)
    monkeypatch.setattr(artifacts, "_require_read", _fake_require_level(fake_repo, "read"))

    app.dependency_overrides[artifacts._service] = lambda: fake_service
    app.dependency_overrides[artifacts._require_read] = _fake_require_level(fake_repo, "read")
    app.dependency_overrides[artifacts._require_manage] = _fake_require_level(fake_repo, "manage")
    app.dependency_overrides[artifacts._require_owner] = _fake_require_level(fake_repo, "owner")

    monkeypatch.setattr(seeded_app["client"], "example_imports", example_imports, raising=False)
    yield seeded_app["client"]

    app.dependency_overrides.pop(artifacts._service, None)
    app.dependency_overrides.pop(artifacts._require_read, None)
    app.dependency_overrides.pop(artifacts._require_manage, None)
    app.dependency_overrides.pop(artifacts._require_owner, None)


@pytest.fixture
def owner_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


@pytest.fixture
def viewer_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['viewer_token']}"}


# ---------------------------------------------------------------------------
# /artifacts
# ---------------------------------------------------------------------------
def test_artifacts_page_renders_and_uses_artifact_noun(web_client, owner_headers):
    r = web_client.get("/artifacts", headers=owner_headers)
    assert r.status_code == 200 and "Artifacts" in r.text
    assert "artifact artifact" not in r.text.lower()


def test_artifacts_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    r = web_client.get("/artifacts", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/"


def test_artifacts_page_lists_owned_artifact(web_client, owner_headers, fake_service):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="My doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get("/artifacts", headers=owner_headers)
    assert r.status_code == 200
    assert "My doc" in r.text
    assert pub["id"] in r.text or pub["url"] in r.text


# ---------------------------------------------------------------------------
# /artifacts/design-systems
# ---------------------------------------------------------------------------
def test_design_systems_page_renders_when_enabled(web_client, owner_headers):
    r = web_client.get("/artifacts/design-systems", headers=owner_headers)
    assert r.status_code == 200
    assert "Design systems" in r.text


def test_design_systems_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    r = web_client.get("/artifacts/design-systems", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302


# ---------------------------------------------------------------------------
# /artifacts/{id}
# ---------------------------------------------------------------------------
def test_artifact_detail_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    r = web_client.get("/artifacts/does-not-matter", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302


def test_artifact_detail_page_404_not_403_for_no_access(web_client, viewer_headers, fake_service):
    """Existence non-leak (spec §7) — same rule as the REST API."""
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Private doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers)
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Design-system parity with the Library (PO review, 2026-09-16)
# ---------------------------------------------------------------------------
def _make_pub(fake_service, title="A doc", actor_id="analyst1"):
    return fake_service.create(
        actor={"id": actor_id},
        title=title,
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def test_detail_page_hides_the_share_control_from_a_plain_reader(web_client, viewer_headers, fake_service):
    """A control that cannot act is worse than no control — same rule the
    Library table's read-only visibility badge follows."""
    pub = _make_pub(fake_service, "Read-only doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text
    assert "data-share-open" not in text
    assert "js/components/share_dialog.js" not in text


def test_human_id_used_for_fixture_sanity(seeded_app):
    """A cheap guard that the fixture's actor id lines up with the seeded
    analyst user — a drift here would make every fake_service.create(...)
    call above silently own its Artifact as the wrong user."""
    assert human_id({"id": "analyst1"}) == "analyst1"


# ---------------------------------------------------------------------------
# Detail-page redesign (PO feedback, 2026-09-22)
# ---------------------------------------------------------------------------
def test_header_offers_open_and_copy_link_to_every_reader(web_client, viewer_headers, fake_service):
    """Open + copy link sit in the header for anyone who can read — not
    only for managers, and not below the fold in a Links panel."""
    pub = _make_pub(fake_service, "Readable doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text
    assert 'id="pd-open"' in text and 'target="_blank"' in text
    assert 'id="pd-copy-link"' in text
    assert f'data-copy="https://hub.agnes.example.com/p/{pub["share_id"]}"' in text


def test_side_by_side_frames_the_reader_embed_sandboxed(web_client, owner_headers, fake_service):
    """The Side by side tab renders both versions in place: two frames of the
    reader host's embed route, sandboxed without same-origin, sending no
    referrer, with a sign-in hint for a browser the reader host does not know."""
    import re
    from pathlib import Path

    pub = _make_pub(fake_service, "Framed doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    frames = re.findall(r"<iframe[^>]*pd-compare__frame[^>]*>", text)
    assert len(frames) == 2
    for tag in frames:
        assert 'sandbox="allow-scripts"' in tag
        assert "allow-same-origin" not in tag
        assert 'referrerpolicy="no-referrer"' in tag
        assert 'loading="lazy"' in tag
    assert 'id="pd-compare-gate"' in text and "sign in on the reader host" in text
    js = Path("app/web/static/js/artifacts.js").read_text()
    assert '"/embed"' in js
    assert "agnes-artifact-embed-gate" in js
    # Only a message from one of the two frames may raise the hint.
    assert "e.source === frames[k].contentWindow" in js
    # The reader host's cookie never rides into a cross-site frame: every
    # load asks this origin for one-time codes and passes them as `?c=`.
    assert '"/embed-codes"' in js
    assert '"c="' in js
    # Each frame names the other side, so the reader host can highlight
    # what changed between the two versions.
    assert '"vs="' in js


def _viewer_card(text: str) -> str:
    return text.split('data-mode-card="viewer"', 1)[1].split("</fieldset>", 1)[0]


def test_viewer_mode_tells_an_unapproved_author_which_group_grants_it(
    web_client, owner_headers, fake_service, monkeypatch
):
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda _uid: False)
    pub = _make_pub(fake_service, "Unapproved doc")
    card = _viewer_card(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert "Only members of the “Artifact live-data authors” group and Admins can choose this" in card
    assert "Ask an admin to add you." in card
    # Disabled rather than failing with 403 on save; no admin link for a non-admin.
    assert 'value="viewer" disabled' in card
    assert "Manage group" not in card


def test_viewer_mode_stays_selectable_when_already_on_for_an_unapproved_manager(
    web_client, owner_headers, fake_service, monkeypatch
):
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda _uid: False)
    pub = _make_pub(fake_service, "Already viewer doc")
    fake_service.repo.update_settings(pub["id"], data_mode="viewer")
    card = _viewer_card(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert "disabled" not in card.split(">", 2)[1]
    assert "checked" in card


def test_viewer_mode_confirms_an_approved_author(web_client, owner_headers, fake_service, monkeypatch):
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda _uid: True)
    pub = _make_pub(fake_service, "Approved doc")
    card = _viewer_card(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert "You can choose this — you're in the “Artifact live-data authors” group." in card
    assert 'value="viewer" disabled' not in card


def test_cadence_is_a_select_that_keeps_a_non_standard_value(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Cadence doc")
    fake_service.repo.update_settings(pub["id"], refresh_min_interval_s=120)
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    for value in ("900", "3600", "21600", "86400"):
        assert f'value="{value}"' in text
    assert "Every 15 minutes" in text and "Every 6 hours" in text
    assert 'value="120" selected' in text


def test_list_page_admin_gets_the_instance_view(web_client, seeded_app):
    text = web_client.get("/artifacts", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}).text
    assert "All on instance" in text


def test_list_page_opens_with_only_anonymous_readers(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    """The old cell read "1 / 0 people"; anonymous-only opens now say so."""
    _make_pub(fake_service, "Public note")
    original = fake_repo.list_view

    def with_opens(*args, **kwargs):
        rows, total = original(*args, **kwargs)
        for r in rows:
            r.update(opens_total=1, opens_unique=0)
        return rows, total

    monkeypatch.setattr(fake_repo, "list_view", with_opens)
    text = web_client.get("/artifacts", headers=owner_headers).text
    assert "1 open<" in text
    assert "0 people" not in text
    assert "anonymous only" in text


def test_list_page_empty_shared_view(web_client, owner_headers):
    text = web_client.get("/artifacts?view=shared", headers=owner_headers).text
    assert "Nothing shared with you yet." in text
    assert "Group by" in text


def test_grouping_bucket_not_everyone(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    """A row reachable ONLY through a direct grant (`via_group_ids == []`)
    is bucketed under "Shared with you directly" — before Task 7 it fell
    through to the Everyone bucket for lack of any group id at all."""
    pub = _make_pub(fake_service, "Direct doc", actor_id="someone-else")
    original = fake_repo.list_view

    def list_view(user_id, **kw):
        rows, total = original(user_id, **kw)
        for r in rows:
            if r["id"] == pub["id"]:
                r["shared_directly"] = True
                r["via_group_ids"] = []
        return rows, total

    monkeypatch.setattr(fake_repo, "list_view", list_view)
    text = web_client.get("/artifacts?view=shared", headers=owner_headers).text
    assert "Direct doc" in text
    assert "Shared with you directly" in text
    band = text.split('data-art-group-key="__direct__"', 1)[1]
    assert "Everyone (workspace)" not in band.split("</section>", 1)[0]


def test_direct_and_group_listed_once(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    """The same artifact reachable both directly AND through a group
    (Review Focus 2) is listed exactly once — under the direct bucket, not
    duplicated into the group bucket as well."""
    pub = _make_pub(fake_service, "Both ways", actor_id="someone-else")
    original = fake_repo.list_view

    def list_view(user_id, **kw):
        rows, total = original(user_id, **kw)
        for r in rows:
            if r["id"] == pub["id"]:
                r["shared_directly"] = True
                r["via_group_ids"] = ["team-a"]
        return rows, total

    monkeypatch.setattr(fake_repo, "list_view", list_view)
    text = web_client.get("/artifacts?view=shared", headers=owner_headers).text
    # The title itself shows up more than once per row (dialog templates
    # carry it in a `data-*` attribute too) — the row's own table cell,
    # keyed on the artifact id, is the part that must not be duplicated.
    assert text.count(f'data-artifact-id="{pub["id"]}"') == 1
    assert "Shared with you directly" in text


def test_new_badge_shown_for_a_fresh_direct_grant(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    pub = _make_pub(fake_service, "Fresh share", actor_id="someone-else")
    original = fake_repo.list_view

    def list_view(user_id, **kw):
        rows, total = original(user_id, **kw)
        for r in rows:
            r["new_for_me"] = r["id"] == pub["id"]
        return rows, total

    monkeypatch.setattr(fake_repo, "list_view", list_view)
    text = web_client.get("/artifacts?view=shared", headers=owner_headers).text
    assert ">New<" in text


def test_list_page_upgrades_private_badge_for_a_people_only_share(
    web_client, owner_headers, fake_service, fake_repo, monkeypatch
):
    """The owner's list badge (fix round 1, IMPORTANT 2) must not read
    "Private" for an artifact shared with people only, no group — the same
    upgrade `visibility_for` makes for the sharing API, from
    `has_user_grants` (batched with the rest of `list_view`, not a per-row
    lookup)."""
    # NOT `_make_pub` — its `instance_audience="everyone"` default makes the
    # reach chip read "workspace" regardless of `share_visibility`, masking
    # exactly the private/shared distinction this test is about.
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="People only",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    original = fake_repo.list_view

    def list_view(user_id, **kw):
        rows, total = original(user_id, **kw)
        for r in rows:
            if r["id"] == pub["id"]:
                r["has_user_grants"] = True
        return rows, total

    monkeypatch.setattr(fake_repo, "list_view", list_view)
    text = web_client.get("/artifacts?view=mine", headers=owner_headers).text
    # Scope the check to THIS row — "Specific groups" also appears in an
    # unrelated CSS-sizing comment elsewhere on the page.
    row = text.split(f'data-artifact-id="{pub["id"]}"', 1)[1].split("</tr>", 1)[0]
    assert "detail-vis--shared" in row and "Specific groups" in row
    assert "detail-vis--private" not in row


def test_list_page_unknown_params_fall_back_instead_of_422(web_client, owner_headers):
    r = web_client.get("/artifacts?view=bogus&sort=nope&offset=abc&status=zzz&tag=%20", headers=owner_headers)
    assert r.status_code == 200
    assert 'data-art-view="all"' in r.text


def test_list_page_filtered_empty_state_offers_clear(web_client, owner_headers):
    text = web_client.get("/artifacts?q=nothing-matches-this", headers=owner_headers).text
    assert "No artifacts match these filters." in text
    assert "Clear all" in text


def test_list_page_owner_filtered_empty_state_clear_drops_owner(web_client, owner_headers):
    text = web_client.get("/artifacts?owner=nobody-visible", headers=owner_headers).text
    assert "No artifacts match these filters." in text
    assert '<a href="/artifacts?view=all">Clear the filters</a>' in text


def test_list_page_owner_and_watching_empty_state_is_the_filtered_one(web_client, owner_headers):
    text = web_client.get("/artifacts?owner=nobody-visible&watching=1", headers=owner_headers).text
    assert "You are not watching anything here." not in text
    assert "No artifacts match these filters." in text
    assert '<a href="/artifacts?view=all">Clear the filters</a>' in text


def test_list_page_owner_filter_and_q_clear_each_other_on_the_owner_link(web_client, owner_headers, fake_service):
    _make_pub(fake_service, "Owned doc")
    text = web_client.get("/artifacts?q=owned", headers=owner_headers).text
    # The owner link in a row must clear `q`, never carry it forward.
    import re

    m = re.search(r'href="(/artifacts\?[^"]*owner=[^"]*)"', text)
    assert m, "expected an owner link in the rendered list"
    assert "q=" not in m.group(1)


# ---------------------------------------------------------------------------
# Owner typeahead — the scoped owner set, the no-JS fallback, the chip label
# ---------------------------------------------------------------------------

_RENAT = {"owner_user_id": "u-renat", "owner_name": "Renat Mašek", "owner_email": "renat.masek@example.com"}
_ROSA = {"owner_user_id": "u-rosa", "owner_name": "Rosa Nováková", "owner_email": "rosa@example.com"}


@pytest.fixture
def owner_set(fake_repo, monkeypatch):
    """Pin the scoped owner set and record how the page asked for it."""
    calls: list[dict] = []
    owners = [_RENAT, _ROSA]

    def fake_owners(user_id, **kwargs):
        calls.append(kwargs)
        return list(owners), False

    monkeypatch.setattr(fake_repo, "list_view_owners", fake_owners, raising=False)
    return {"calls": calls, "owners": owners}


def test_list_page_owner_set_json_is_html_safe(web_client, owner_headers, fake_service, owner_set):
    owner_set["owners"].append({"owner_user_id": "u-evil", "owner_name": "</script><b>x", "owner_email": None})
    _make_pub(fake_service, "Owned doc")
    text = web_client.get("/artifacts", headers=owner_headers).text
    assert "</script><b>x" not in text
    assert "\\u003c/script\\u003e\\u003cb\\u003ex" in text


def test_list_page_owner_links_are_capped_at_three(web_client, owner_headers, fake_service, owner_set):
    owner_set["owners"][:] = [
        {"owner_user_id": f"u-r{i}", "owner_name": f"Rena {i}", "owner_email": None} for i in range(5)
    ]
    _make_pub(fake_service, "Owned doc")
    text = web_client.get("/artifacts?q=rena", headers=owner_headers).text
    assert text.count("Show only artifacts owned by") == 3


def test_list_page_owner_chip_label_comes_from_the_scoped_owner_set(web_client, owner_headers, fake_service, owner_set):
    _make_pub(fake_service, "Owned doc")
    # No row of u-renat is on the page, but the owner is in the visible set.
    text = web_client.get("/artifacts?owner=u-renat", headers=owner_headers).text
    assert 'fbar-chip__label">Owner: Renat Mašek<' in text
    unknown = web_client.get("/artifacts?owner=u-nobody", headers=owner_headers).text
    assert 'fbar-chip__label">Owner: Owner filter<' in unknown


def test_list_page_owner_cell_shows_the_full_name(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    _make_pub(fake_service, "Owned doc", actor_id="someone-else")
    real = fake_repo.list_view

    def named(*args, **kwargs):
        rows, total = real(*args, **kwargs)
        return [{**r, "owner_name": "Renat Mašek Longsurname"} for r in rows], total

    monkeypatch.setattr(fake_repo, "list_view", named)
    text = web_client.get("/artifacts", headers=owner_headers).text
    assert ">Renat Mašek Longsurname</a></td>" in text
    import re

    rule = re.search(r"\.art-owner \{([^}]*)\}", text)
    assert rule, "expected the .art-owner rule"
    assert "ellipsis" not in rule.group(1) and "nowrap" not in rule.group(1)
    assert re.search(r"\.art-col-owner\s*\{ width: 160px; \}", text)


def test_comments_panel_js_never_uses_innerhtml():
    """The panel renders another person's text: author fields via
    textContent, the Markdown body via AgnesIssueMarkdown (createElement)."""
    from pathlib import Path

    js = Path("app/web/static/js/artifacts.js").read_text(encoding="utf-8")
    panel = js[js.index("(function commentsPanel()") :]
    assert "innerHTML" not in panel
    assert "AgnesIssueMarkdown" in panel
    assert '"/comments/"' in panel and "addressed_in_version" in panel
    assert "/feedback" not in js and "/invitations" not in js and "/promote" not in js


def test_data_panel_explains_whose_access_fetches_the_numbers(web_client, owner_headers, fake_service, monkeypatch):
    from app.web import router as web_router

    monkeypatch.setattr(
        web_router,
        "_artifact_backing_accounts",
        lambda: [{"id": "svc1", "name": "svc-finance", "email": "svc@example.com", "audience_names": ["Finance"]}],
    )
    pub = _make_pub(fake_service, "Data doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert "The numbers are fetched with this account" in text
    assert "Artifact audience" in text


# ---------------------------------------------------------------------------
# summaries (wave 3)
# ---------------------------------------------------------------------------
def _create_summarized(fake_service, **over):
    kwargs = {
        "actor": {"id": "analyst1"},
        "title": "Q3 board pack",
        "content": {"markdown": "# Q3"},
        "visibility": "instance",
        "instance_audience": "everyone",
        "reader_menu": True,
        "password": None,
        "design_system_ref": None,
        "summary": 'Revenue by region & the "board" view.',
        "keywords": ["Revenue", "Board Pack"],
    }
    kwargs.update(over)
    return fake_service.create(**kwargs)


def test_list_row_shows_the_head_summary_as_one_muted_line(web_client, owner_headers, fake_service):
    _create_summarized(fake_service)
    r = web_client.get("/artifacts", headers=owner_headers)
    assert r.status_code == 200
    # Escaped in both the text and the hover title.
    assert (
        '<p class="art-summary" title="Revenue by region &amp; the &#34;board&#34; view.">'
        "Revenue by region &amp; the &#34;board&#34; view.</p>"
    ) in r.text
    assert ".art-summary {" in r.text and "text-overflow: ellipsis" in r.text
    assert 'placeholder="Search artifacts or owners"' in r.text
    assert 'title="Searches title, document text, summary, keywords, owner or your tags"' in r.text


def test_detail_page_marks_a_model_written_summary(web_client, owner_headers, fake_service, fake_repo):
    pub = _create_summarized(fake_service)
    fake_repo._versions[(pub["id"], 1)]["summary_source"] = "llm"
    r = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers)
    assert "Generated by the assistant from the document." in r.text


# ---------------------------------------------------------------------------
# Readers' watches — the Watch panel and the /me/artifact-watches page
# ---------------------------------------------------------------------------


def test_my_watches_page_redirects_home_while_artifacts_are_off(web_client, viewer_headers, fake_config):
    fake_config["enabled"] = False
    r = web_client.get("/me/artifact-watches", headers=viewer_headers, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/"


# /artifacts — "What can artifacts do?" (_artifacts_landing.html)
# ---------------------------------------------------------------------------


def test_an_empty_filtered_view_keeps_its_no_match_message(web_client, owner_headers):
    text = web_client.get("/artifacts?q=nothing-matches", headers=owner_headers).text
    assert "No artifacts match these filters." in text
    assert "data-art-landing" not in text


# ---------------------------------------------------------------------------
# By role: "Webhooks" on your own artifact, "Watch this artifact" on a shared one
# ---------------------------------------------------------------------------


def _snippet(text: str, lang: str) -> str:
    import html
    import re

    m = re.search(r'<code data-snippet="' + lang + r'">(.*?)</code>', text, re.DOTALL)
    assert m, f"no {lang} snippet on the page"
    return html.unescape(m.group(1))


def _notifications(text: str) -> str:
    """The one role-based section — Webhooks or Watch this artifact."""
    assert text.count('id="pd-notifications"') == 1
    return text.split('id="pd-notifications"', 1)[1].split('id="aw-guide"', 1)[0]


def test_owner_webhooks_offer_every_event_each_explained(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Travel policy")
    body = _notifications(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    events = body.split('id="pd-webhook-events"', 1)[1].split("</fieldset>", 1)[0]
    for value in ("version", "comment", "read", "expiry"):
        assert f'value="{value}"' in events, value
    # Expiry reminders are opt-in for a URL webhook (spec 2026-09-26 §1).
    assert '<input type="checkbox" value="expiry">' in events and "Expiry" in events
    for gone in ("feedback", "proposal"):
        assert f'value="{gone}"' not in events, gone
    assert "Someone commented — on a passage or on the whole document." in events
    assert "Someone opened it." in events


def test_the_agent_answer_setting_is_explained_and_lists_every_surface(web_client, viewer_headers, fake_service):
    pub = _make_pub(fake_service, "Travel policy")
    body = _notifications(web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text)
    assert "Send the answer to" not in body
    deliver = body.split("data-aw-deliver", 1)[1].split("</fieldset>", 1)[0]
    assert "Where your agent&#39;s answer goes" in deliver or "Where your agent's answer goes" in deliver
    assert "choose where that note arrives" in deliver
    assert "bell icon (top right)" in deliver and 'href="/chats"' in deliver
    # Telegram and Slack are always listed; the script disables the unlinked ones.
    for surface in ("agnes", "telegram", "slack"):
        assert f'data-aw-surface="{surface}"' in deliver and f'name="aw-deliver-to" value="{surface}"' in deliver


def test_watch_script_disables_unlinked_surfaces_with_a_way_to_connect():
    from pathlib import Path

    js = Path("app/web/static/js/artifact_watch.js").read_text(encoding="utf-8")
    assert "surface_status" in js and 'input.disabled = state !== "ready"' in js
    assert "Connect Telegram in your profile" in js and "/me/profile#notifications" in js
    assert "Connect Slack" in js and "/agnes link" in js
    assert ".innerHTML" not in js


def test_webhook_guide_python_snippet_verifies_a_real_delivery(web_client, owner_headers, fake_service):
    """The Python recipe on the page, executed as written, accepts the header
    the server puts on a delivery and rejects a tampered body."""
    from app.chat.webhook_delivery import sign
    from src.artifacts.secrets import new_signing_key

    pub = _make_pub(fake_service, "Hooked")
    code = _snippet(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text, "python")
    secret = new_signing_key()
    namespace: dict = {}
    exec(code.replace("whsec_your-secret", secret), namespace)  # noqa: S102 — our own snippet
    body = b'{"artifact_id":"a1","event":"artifact.changed","event_id":"evt_1","kinds":["version"]}'

    assert namespace["verify"](body, sign(secret, body)) is True
    assert namespace["verify"](body + b" ", sign(secret, body)) is False
    assert namespace["verify"](body, None) is False


def test_webhook_guide_node_and_shell_snippets_use_the_same_recipe(web_client, owner_headers, fake_service):
    import shutil
    import subprocess

    from app.chat.webhook_delivery import sign

    pub = _make_pub(fake_service, "Hooked")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    node = _snippet(text, "node")
    assert 'createHmac("sha256", SECRET)' in node and "timingSafeEqual" in node and '"sha256="' in node
    assert "x-agnes-signature" in node and "express.raw" in node
    shell = _snippet(text, "shell")
    assert "openssl dgst -sha256 -hmac" in shell and "sha256=" in shell

    if shutil.which("openssl") is None:
        return
    secret = "whsec_shell-test"
    body = b'{"event":"artifact.changed","kinds":["test"]}'
    script = shell.replace("whsec_your-secret", secret).replace("< body.json", "")
    out = subprocess.run(["sh", "-c", script], input=body, capture_output=True, check=True).stdout.decode().strip()
    assert out == sign(secret, body)


# People & access — sharing on the page, plain-language settings (PO, 2026-09-23)
# ---------------------------------------------------------------------------
_ACCESS_GROUPS = [
    {"id": "grp-sales", "name": "Sales", "level": "contribute", "is_everyone": False},
    {"id": "grp-finance", "name": "Finance", "level": "read", "is_everyone": False},
]


def _with_groups(monkeypatch, rows=None):
    from app.web import router as web_router

    monkeypatch.setattr(
        web_router, "_artifact_shared_with", lambda repo, pid, granted_group_ids=None: [dict(r) for r in rows or []]
    )


def _as_level(monkeypatch, fake_repo, level):
    """Every signed-in caller of the detail page gets `level`."""

    def _dep(request, user):
        return user, fake_repo.get(request.path_params["artifact_id"]), level

    monkeypatch.setattr(artifacts, "_require_read", _dep)


def test_owner_access_panel_marks_a_foreign_group_server_side(web_client, owner_headers, fake_service, monkeypatch):
    """A group the owner cannot share into (an admin's or a previous
    owner's share) is stamped `data-foreign="true"` at render time, not
    discovered later by the `/api/sharing/groups` fetch (PR #2969 review:
    the fetch race let a Remove click that landed first silently no-op).
    Only Finance is in the caller's own shareable set here; Sales is not."""
    _with_groups(monkeypatch, _ACCESS_GROUPS)
    monkeypatch.setattr("app.services.library_sharing.shareable_group_ids", lambda *a, **k: {"grp-finance"})
    pub = _make_pub(fake_service, "Foreign group doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    sales_row = text.split('data-access-group="grp-sales"', 1)[1].split("</tr>", 1)[0]
    finance_row = text.split('data-access-group="grp-finance"', 1)[1].split("</tr>", 1)[0]
    assert 'data-foreign="true"' in sales_row
    assert 'data-foreign="true"' not in finance_row


def test_lifecycle_agent_field_shows_the_agent_slug(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    """The stored reference is the agent's internal id; the field shows the
    slug a person typed (the API accepts either), falling back to the id
    when the agent can't be resolved."""
    pub = _make_pub(fake_service, "Agent doc")
    fake_repo.update_settings(pub["id"], expiry_reminder_agent_id="agt_internal1")

    class _Agents:
        def get_by_id(self, agent_id):
            return {"id": agent_id, "slug": "reminder-bot"} if agent_id == "agt_internal1" else None

    monkeypatch.setattr("src.repositories.agents_repo", lambda: _Agents())
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    lifecycle = text.split('id="pd-settings"', 1)[1].split("</section>", 1)[0]
    field = lifecycle.split('id="pd-remind-agent"', 1)[1].split(">", 1)[0]
    assert 'value="reminder-bot"' in field
    assert "agt_internal1" not in field

    fake_repo.update_settings(pub["id"], expiry_reminder_agent_id="agt_unknown")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    field = text.split('id="pd-remind-agent"', 1)[1].split(">", 1)[0]
    assert 'value="agt_unknown"' in field


# -- Ask Agnes (spec §5.2 / §5.7): the Chat block and the Ask button ----------


class _Agents:
    """Just enough of the agents repo for the picker and the name lookup."""

    def __init__(self, rows):
        self.rows = {r["id"]: r for r in rows}

    def get_by_id(self, agent_id):
        return self.rows.get(agent_id)

    def list_for_user(self, owner_user_id):
        return [r for r in self.rows.values() if r["owner_user_id"] == owner_user_id]


@pytest.fixture
def chat_on(monkeypatch):
    """The instance switch on, chat startable for the viewer, and two agents
    on the instance — one the owner's, one another editor's."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    agents = _Agents(
        [
            {"id": "agt_mine", "owner_user_id": "analyst1", "name": "My Companion", "slug": "my-companion"},
            {"id": "agt_theirs", "owner_user_id": "editor2", "name": "Their Companion", "slug": "their-companion"},
        ]
    )
    monkeypatch.setattr("src.repositories.agents_repo", lambda: agents)
    return agents


def _chat_section(text: str) -> str:
    return text.split('id="pd-chat"', 1)[1].split("</section>", 1)[0]


def test_chat_block_lists_only_the_viewers_own_agents_plus_none(web_client, owner_headers, fake_service, chat_on):
    pub = _make_pub(fake_service, "Chat doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    section = _chat_section(text)
    assert 'id="pd-chat-enabled"' in section
    assert "checked" not in section.split('id="pd-chat-enabled"', 1)[1].split(">", 1)[0]
    select = section.split('id="pd-chat-agent"', 1)[1].split("</select>", 1)[0]
    assert '<option value="" selected>None</option>' in select
    assert 'value="agt_mine"' in select and "My Companion" in select
    assert "agt_theirs" not in select and "Their Companion" not in select
    # The copy says what a pin means: instructions only, the reader's access.
    assert "instructions" in section and "own access" in section
    assert 'id="pd-save-chat"' in section


def test_chat_block_shows_another_editors_pin_without_offering_their_agents(
    web_client, owner_headers, fake_service, chat_on
):
    """An Editor sees the current pin by name even when it is not theirs
    (the name comes from the artifact, `chat_agent_name`), selected, so a
    save that does not touch it re-sends nothing and never trips
    `chat_agent_not_owned`."""
    pub = _make_pub(fake_service, "Pinned doc")
    fake_service.repo.update_settings(pub["id"], chat_enabled=True, chat_agent_id="agt_theirs")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    section = _chat_section(text)
    assert "checked" in section.split('id="pd-chat-enabled"', 1)[1].split(">", 1)[0]
    select = section.split('id="pd-chat-agent"', 1)[1].split("</select>", 1)[0]
    assert 'value="agt_theirs" selected' in select and "Their Companion" in select
    assert "another editor" in select
    assert select.count("agt_theirs") == 1


def test_chat_block_carries_the_suggested_questions_one_per_line(web_client, owner_headers, fake_service, chat_on):
    """Issue #2983: the Ask Agnes panel has a textarea with the stored
    questions one per line (autoescaped — author text), its caps from the
    service, and nothing of it while the switch is off (the whole block is
    absent then, covered above)."""
    from src.artifacts.service import CHAT_QUESTION_MAX_CHARS, CHAT_QUESTIONS_MAX

    pub = _make_pub(fake_service, "Questions doc")
    fake_service.repo.update_settings(
        pub["id"], chat_enabled=True, chat_suggested_questions=["Why <b>this</b>?", "How much?"]
    )
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    section = _chat_section(text)
    textarea = section.split('id="pd-chat-questions"', 1)[1].split("</textarea>", 1)[0]
    assert "Why &lt;b&gt;this&lt;/b&gt;?\nHow much?" in textarea
    assert "<b>this</b>" not in textarea
    assert f'data-max="{CHAT_QUESTIONS_MAX}"' in textarea and f'data-max-chars="{CHAT_QUESTION_MAX_CHARS}"' in textarea
    assert f"up to {CHAT_QUESTIONS_MAX}" in section and f"{CHAT_QUESTION_MAX_CHARS} characters" in section
    # The Save button is the panel's existing one: one PATCH for all three fields.
    assert 'id="pd-save-chat"' in section


def test_chat_block_textarea_is_empty_without_questions(web_client, owner_headers, fake_service, chat_on):
    pub = _make_pub(fake_service, "No questions")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    textarea = _chat_section(text).split('id="pd-chat-questions"', 1)[1].split("</textarea>", 1)[0]
    assert textarea.endswith(">"), textarea  # nothing between the tags


def test_a_reader_gets_the_ask_button_but_no_chat_block(web_client, viewer_headers, fake_service, chat_on):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Shared doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    fake_service.repo.update_settings(pub["id"], chat_enabled=True, chat_agent_id="agt_mine")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text
    assert 'id="pd-ask"' in text
    assert 'id="pd-chat"' not in text and "agt_mine" not in text


def test_lifecycle_rows_stack_the_status_select_label_like_its_neighbours(web_client, owner_headers, fake_service):
    """Lifecycle reuses the drawer's two-column row; in a page card the
    select's label must stack above it like the date field beside it, or
    the Status control sits lower than Valid until."""
    pub = _make_pub(fake_service, "Grid doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    lifecycle = text.split('id="pd-settings"', 1)[1].split("</section>", 1)[0]
    assert lifecycle.count('class="ds-drawer__row"') == 2 and "pd-grid2" not in text
    assert ".detail-section .ds-drawer__row .ds-drawer__select { display: block; }" in text
    assert ".detail-section .ds-drawer__row .ds-drawer__select > label { display: block; margin-bottom: 5px; }" in text
    assert ".detail-section .ds-drawer__row .ds-drawer__select > .fbar-select { display: flex; width: 100%; }" in text


def test_lifecycle_agent_field_is_owner_only(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    """The reminder agent runs as the owner, so an Editor sees the field
    disabled with the reason; the owner can edit it (PR #2972 review)."""
    pub = _make_pub(fake_service, "Agent owner doc")
    owner_text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    owner_field = owner_text.split('id="pd-remind-agent"', 1)[1].split("</div>", 1)[0]
    assert "disabled" not in owner_field and "Only the owner" not in owner_field
    _as_level(monkeypatch, fake_repo, "manage")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    field = text.split('id="pd-remind-agent"', 1)[1].split("</div>", 1)[0]
    assert "disabled" in field
    assert "Only the owner can choose the agent" in field


def test_lifecycle_reminder_days_disabled_when_enforced(web_client, owner_headers, fake_service, fake_config):
    fake_config["expiry_reminders_enforce"] = True
    fake_config["expiry_reminders_default_days"] = 21
    pub = _make_pub(fake_service, "Enforced doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    lifecycle = text.split('id="pd-settings"', 1)[1].split("</section>", 1)[0]
    remind_days_field = lifecycle.split('id="pd-remind-days"', 1)[1].split("</div>", 1)[0]
    assert "disabled" in remind_days_field
    assert "An admin enforces one reminder lead time" in remind_days_field
    assert "Default (21)" in remind_days_field


def test_lifecycle_reminder_days_field_constrains_to_whole_days(web_client, owner_headers, fake_service):
    """Devin 4113437190: the input itself hints the accepted range so a
    browser's native number-stepper and validation UI reject a fraction
    before the save handler ever sees it."""
    pub = _make_pub(fake_service, "Range doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    lifecycle = text.split('id="pd-settings"', 1)[1].split("</section>", 1)[0]
    remind_days_field = lifecycle.split('id="pd-remind-days"', 1)[1].split("</div>", 1)[0]
    assert 'min="0"' in remind_days_field
    assert 'max="365"' in remind_days_field
    assert 'step="1"' in remind_days_field


_LIFECYCLE_SAVE_HARNESS = r"""
const fs = require("fs");
const SRC = fs.readFileSync(process.argv[1], "utf8");
const cfg = JSON.parse(process.argv[2]);
class El {
  constructor(tag, id) {
    this.tagName = (tag || "div").toUpperCase(); this.id = id || ""; this.value = ""; this.checked = false;
    this.disabled = false; this.hidden = false; this.textContent = ""; this.dataset = {}; this.children = [];
    this.listeners = {}; this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
  }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  fire(t) { return Promise.all((this.listeners[t] || []).map((f) => f({ preventDefault() {} }))); }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute() {}
  getAttribute() { return null; }
  focus() {}
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
global.Node = El;
const ids = {};
for (const [id, value] of Object.entries(cfg.initial)) { ids[id] = new El("input", id); ids[id].value = value; }
const saveBtn = (ids["pd-save-settings"] = new El("button", "pd-save-settings"));
const page = new El("main"); page.dataset.pubId = "shr_1";
global.document = {
  getElementById: (id) => ids[id] || null,
  querySelectorAll: () => [], querySelector: (sel) => (sel === ".artifact-detail-page" ? page : null),
  createElement: (t) => new El(t), createTextNode: (t) => { const n = new El("#text"); n.textContent = t; return n; },
  addEventListener() {}, body: new El("body"),
};
const alerts = [];
global.window = {
  setTimeout() { return 0; }, clearTimeout() {}, addEventListener() {},
  location: { pathname: "/artifacts/shr_1", hash: "", reload() {} },
  alertModal: (msg) => { alerts.push(msg); return Promise.resolve(); },
};
const requests = [];
global.fetch = (url, opts) => {
  requests.push({ url, method: (opts && opts.method) || "GET", body: opts && opts.body ? JSON.parse(opts.body) : null });
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
};
eval(SRC);
(async () => {
  for (const [id, value] of Object.entries(cfg.edits)) ids[id].value = value;
  await saveBtn.fire("click");
  console.log(JSON.stringify({ patches: requests.filter((r) => r.method === "PATCH"), alerts }));
})();
"""

_LIFECYCLE_INITIAL = {
    "pd-status": "final",
    "pd-expires": "2026-12-01",
    "pd-remind-days": "",
    "pd-remind-agent": "agent-slug",
}


def _run_lifecycle_save(edits):
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    out = subprocess.run(
        [
            node,
            "-e",
            _LIFECYCLE_SAVE_HARNESS,
            "app/web/static/js/artifacts.js",
            json.dumps({"initial": _LIFECYCLE_INITIAL, "edits": edits}),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def test_save_settings_js_rejects_fractional_reminder_days():
    refused = _run_lifecycle_save({"pd-remind-days": "1.5"})
    assert refused["patches"] == []
    assert len(refused["alerts"]) == 1

    accepted = _run_lifecycle_save({"pd-remind-days": "7"})
    assert [p["body"]["expiry_reminder_days"] for p in accepted["patches"]] == [7]


def test_sticky_bar_repeats_the_title_and_header_actions(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Pinned title")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    bar = text.split('id="pd-stickybar"', 1)[1].split("</div>\n</div>", 1)[0]
    assert "Pinned title" in bar and "Open ↗" in bar and "Copy link" in bar and "data-access-jump" in bar
    assert "data-pd-restore" not in bar  # only on a trashed artifact


def test_sticky_bar_sits_above_the_header_so_it_pins_as_soon_as_the_title_leaves(
    web_client, owner_headers, fake_service
):
    pub = _make_pub(fake_service, "Pinned early")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert text.index('id="pd-stickybar"') < text.index('class="detail-hero')


def test_detail_page_has_people_section(web_client, owner_headers, viewer_headers, fake_service, fake_repo):
    """People & access adds a people list next to the groups: an "Add
    person" type-ahead and the rows, owner-only like the group edit
    controls — no group's row is a proxy for a named individual."""
    pub = _make_pub(fake_service, "People doc")
    fake_repo.set_user_grant(pub["id"], "user-viewer", "viewer@example.com", "Viewer One", "read")

    owner_text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="pd-people-add-input"' in owner_text
    assert 'id="pd-people-list"' in owner_text
    add_box = owner_text[owner_text.index('id="pd-people-add-input"') :]
    assert add_box.index('id="pd-people-err"') < add_box.index('id="pd-access-err"')
    assert "Viewer One" in owner_text and "viewer@example.com" in owner_text

    reader_text = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text
    assert 'id="pd-people-add-input"' not in reader_text
    assert 'id="pd-people-list"' not in reader_text


def test_people_picker_js_reads_the_data_envelope():
    """``GET /api/artifacts/people`` answers ``{"data": [...]}`` (see
    ``ArtifactPeopleSearchResponse``); the picker must unwrap that envelope,
    not treat the body itself as the array, or the picker never finds
    anyone (final-review finding B1)."""
    import re
    from pathlib import Path

    js = Path("app/web/static/js/artifacts.js").read_text()
    assert "/api/artifacts/people?q=" in js
    assert "body.data" in js
    assert re.search(r"peopleResults\s*=\s*list", js)


_PEOPLE_PICKER_HARNESS = r"""
const fs = require("fs");
const SRC = fs.readFileSync(process.argv[1], "utf8");
class El {
  constructor(tag, id) {
    this.tagName = (tag || "div").toUpperCase(); this.id = id || ""; this.value = ""; this.hidden = false;
    this.textContent = ""; this.dataset = {}; this.children = []; this.parent = null; this.listeners = {};
    this.attrs = {}; this.className = ""; this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
  }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  fire(t, extra) { (this.listeners[t] || []).forEach((f) => f(Object.assign({ preventDefault() {} }, extra || {}))); }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  insertBefore(c, ref) { c.parent = this; const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; }
  replaceChildren() { this.children = []; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  focus() {}
  querySelector() { return null; }
  querySelectorAll(sel) {
    const m = /^tr\[data-(people-user|access-group)\]$/.exec(sel);
    if (!m) return [];
    const key = m[1] === "people-user" ? "peopleUser" : "accessGroup";
    return this.children.filter((c) => c.tagName === "TR" && c.dataset[key] !== undefined);
  }
}
global.Node = El;
const ids = {};
function mk(tag, id) { return (ids[id] = new El(tag, id)); }
const panel = mk("div", "pd-access-panel"); panel.dataset.editGroups = "false"; panel.dataset.reach = "private";
mk("tbody", "pd-access-tbody");
const peopleTbody = mk("tbody", "pd-people-list");
const emptyRow = mk("tr", "pd-people-empty"); peopleTbody.appendChild(emptyRow);
const input = mk("input", "pd-people-add-input");
const addBtn = mk("button", "pd-people-add");
mk("datalist", "pd-people-add-options");
const peopleErr = mk("p", "pd-people-err"); peopleErr.hidden = true;
const accessErr = mk("p", "pd-access-err"); accessErr.hidden = true;
const PEOPLE = [{ user_id: "u-z", name: "Admin", email: "zdenek@example.com" }];
const searches = [];
const page = new El("main"); page.dataset.pubId = "shr_1";
global.document = {
  getElementById: (id) => ids[id] || null,
  querySelectorAll: () => [], querySelector: (sel) => (sel === ".artifact-detail-page" ? page : null),
  createElement: (t) => new El(t), createTextNode: (t) => { const n = new El("#text"); n.textContent = t; return n; },
  addEventListener() {}, body: new El("body"),
};
const timers = [];
global.window = { setTimeout: (f) => { timers.push(f); return timers.length; }, clearTimeout: (i) => { timers[i - 1] = null; },
  addEventListener() {}, location: { pathname: "/artifacts/x" } };
global.fetch = (url) => {
  const q = decodeURIComponent(/q=([^&]*)/.exec(url)[1]);
  searches.push(q);
  const data = PEOPLE.filter((p) => p.name.toLowerCase().includes(q.toLowerCase()) || p.email.includes(q.toLowerCase()));
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ data }) });
};
eval(SRC);
const tick = () => new Promise((r) => setImmediate(r));
async function type(v) { input.value = v; input.fire("input"); timers.splice(0).forEach((f) => f && f()); await tick(); await tick(); }
(async () => {
  const steps = JSON.parse(process.argv[2]);
  for (const step of steps) {
    if (step === "click") addBtn.fire("click");
    else if (step === "pick") await type(ids["pd-people-add-options"].children[0].value);
    else await type(step);
  }
  console.log(JSON.stringify({
    searches,
    added: peopleTbody.children.filter((c) => c.dataset.peopleUser).map((c) => c.dataset.peopleEmail),
    options: ids["pd-people-add-options"].children.map((c) => c.value),
    peopleErr: peopleErr.hidden ? null : peopleErr.textContent,
    accessErrShown: !accessErr.hidden,
  }));
})();
"""


def _run_people_picker(steps):
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    out = subprocess.run(
        [node, "-e", _PEOPLE_PICKER_HARNESS, "app/web/static/js/artifacts.js", json.dumps(steps)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def test_people_picker_adds_the_person_picked_from_the_suggestions():
    result = _run_people_picker(["zde", "pick", "click"])
    assert result["searches"] == ["zde"]
    assert result["added"] == ["zdenek@example.com"]
    assert result["peopleErr"] is None


def test_people_picker_reports_a_miss_under_the_person_field():
    result = _run_people_picker(["nobody", "click"])
    assert result["added"] == []
    assert result["peopleErr"].startswith("No person matches")
    assert result["accessErrShown"] is False


def test_people_picker_does_not_suggest_someone_already_on_the_list():
    result = _run_people_picker(["zde", "pick", "click", "zde"])
    assert result["added"] == ["zdenek@example.com"]
    assert result["options"] == []


def test_people_picker_drops_a_person_from_the_suggestions_once_added():
    result = _run_people_picker(["zde", "pick", "click"])
    assert result["added"] == ["zdenek@example.com"]
    assert result["options"] == []


def test_people_picker_says_an_already_listed_person_already_has_access():
    result = _run_people_picker(["zde", "pick", "click", "Admin <zdenek@example.com>", "click"])
    assert result["added"] == ["zdenek@example.com"]
    assert result["peopleErr"] == "zdenek@example.com already has access to this artifact."

    result = _run_people_picker(["zde", "pick", "click", "ZDENEK@example.com", "click"])
    assert result["peopleErr"] == "zdenek@example.com already has access to this artifact."


def test_access_panel_js_never_uses_innerhtml():
    from pathlib import Path

    js = Path("app/web/static/js/artifacts.js").read_text(encoding="utf-8")
    panel = js[js.index("(function accessPanel()") :]
    panel = panel[: panel.index("\n    })();") + 10]
    assert "innerHTML" not in panel
    # The sharing API is the one write path for groups and levels.
    assert "/api/sharing/artifact/" in panel and "/api/sharing/groups" in panel
    # Refusals are explained in plain words, not as error codes.
    assert "audience_exceeded" in panel and "group_not_shareable" in panel


_ACCESS_SAVE_HARNESS = r"""
const fs = require("fs");
const SRC = fs.readFileSync(process.argv[1], "utf8");
const cfg = JSON.parse(process.argv[2]);
class El {
  constructor(tag, id) {
    this.tagName = (tag || "div").toUpperCase(); this.id = id || ""; this.value = ""; this.checked = false;
    this.disabled = false; this.hidden = false; this.textContent = ""; this.dataset = {}; this.children = [];
    this.parent = null; this.listeners = {}; this.attrs = {}; this.className = "";
    this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
  }
  get cells() { return this.children.filter((c) => c.tagName === "TD"); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  fire(t) { return Promise.all((this.listeners[t] || []).map((f) => f({ preventDefault() {} }))); }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  insertBefore(c, ref) { c.parent = this; const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; }
  replaceChildren() { this.children = []; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  focus() {}
  descendants() { return this.children.flatMap((c) => [c].concat(c.descendants())); }
  querySelectorAll(sel) {
    const row = /^tr\[data-(people-user|access-group)\]$/.exec(sel);
    if (row) {
      const key = row[1] === "people-user" ? "peopleUser" : "accessGroup";
      return this.children.filter((c) => c.tagName === "TR" && c.dataset[key] !== undefined);
    }
    const attr = /^\[([a-z-]+)\]$/.exec(sel);
    if (attr) return this.descendants().filter((c) => c.attrs[attr[1]] !== undefined);
    return this.descendants().filter((c) => c.tagName === sel.toUpperCase());
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
global.Node = El;
const ids = {};
function mk(tag, id) { return (ids[id] = new El(tag, id)); }
const panel = mk("div", "pd-access-panel"); panel.dataset.editGroups = "true"; panel.dataset.reach = "private";
const tbody = mk("tbody", "pd-access-tbody");
const peopleTbody = mk("tbody", "pd-people-list");
const saveBtn = mk("button", "pd-access-save");
const accessErr = mk("p", "pd-access-err"); accessErr.hidden = true;
function row(tbodyEl, data, levelAttr, removeAttr, level) {
  const tr = new El("tr"); Object.assign(tr.dataset, data);
  const name = new El("td"); tr.appendChild(name);
  const levelCell = new El("td"); const sel = new El("select"); sel.setAttribute(levelAttr, ""); sel.value = level;
  levelCell.appendChild(sel); tr.appendChild(levelCell);
  const rmCell = new El("td"); const rm = new El("button"); rm.setAttribute(removeAttr, ""); rmCell.appendChild(rm); tr.appendChild(rmCell);
  tbodyEl.appendChild(tr);
  return tr;
}
const groupRows = {};
for (const g of cfg.groups) {
  const data = { accessGroup: g.id, accessName: g.id };
  if (g.foreign) data.foreign = "true";
  groupRows[g.id] = row(tbody, data, "data-access-level", "data-access-remove", g.level);
}
const personRows = {};
for (const p of cfg.people) {
  personRows[p.email] = row(peopleTbody, { peopleUser: p.email, peopleEmail: p.email, peopleName: p.email }, "data-people-level", "data-people-remove", p.level);
}
const page = new El("main"); page.dataset.pubId = "shr_1";
global.document = {
  getElementById: (id) => ids[id] || null,
  querySelectorAll: () => [], querySelector: (sel) => (sel === ".artifact-detail-page" ? page : null),
  createElement: (t) => new El(t), createTextNode: (t) => { const n = new El("#text"); n.textContent = t; return n; },
  addEventListener() {}, body: new El("body"),
};
global.window = {
  setTimeout() { return 0; }, clearTimeout() {}, addEventListener() {},
  location: { pathname: "/artifacts/shr_1", hash: "", reload() {} },
  alertModal: () => Promise.resolve(),
};
const requests = [];
global.fetch = (url, opts) => {
  const method = (opts && opts.method) || "GET";
  requests.push({ url, method, body: opts && opts.body ? JSON.parse(opts.body) : null });
  if (url === "/api/sharing/groups") return new Promise(() => {});
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
};
eval(SRC);
(async () => {
  for (const [kind, key, value] of cfg.actions) {
    if (kind === "groupLevel") { const sel = groupRows[key].querySelector("[data-access-level]"); sel.value = value; await sel.fire("change"); }
    else if (kind === "removeGroup") await groupRows[key].querySelector("[data-access-remove]").fire("click");
    else if (kind === "personLevel") { const sel = personRows[key].querySelector("[data-people-level]"); sel.value = value; await sel.fire("change"); }
    else if (kind === "removePerson") await personRows[key].querySelector("[data-people-remove]").fire("click");
  }
  await saveBtn.fire("click");
  console.log(JSON.stringify({
    writes: requests.filter((r) => r.method !== "GET"),
    error: accessErr.hidden ? null : accessErr.textContent,
  }));
})();
"""

_SAVE_ROWS_GROUPS = [
    {"id": "g-own", "level": "read"},
    {"id": "g-admin", "level": "manage", "foreign": True},
]
_SAVE_ROWS_PEOPLE = [{"email": "a@example.com", "level": "read"}]


def _run_access_save(actions):
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    out = subprocess.run(
        [
            node,
            "-e",
            _ACCESS_SAVE_HARNESS,
            "app/web/static/js/artifacts.js",
            json.dumps({"groups": _SAVE_ROWS_GROUPS, "people": _SAVE_ROWS_PEOPLE, "actions": actions}),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def test_save_sends_groups_and_people_in_one_put():
    both = _run_access_save([["groupLevel", "g-own", "contribute"], ["personLevel", "a@example.com", "manage"]])
    assert both["writes"] == [
        {
            "url": "/api/sharing/artifact/shr_1",
            "method": "PUT",
            "body": {
                "group_ids": ["g-own"],
                "levels": {"g-own": "contribute"},
                "users": [{"email": "a@example.com", "level": "manage"}],
            },
        }
    ]

    (people_only,) = _run_access_save([["personLevel", "a@example.com", "manage"]])["writes"]
    assert people_only["body"] == {"users": [{"email": "a@example.com", "level": "manage"}]}

    (groups_only,) = _run_access_save([["groupLevel", "g-own", "contribute"]])["writes"]
    assert groups_only["body"] == {"group_ids": ["g-own"], "levels": {"g-own": "contribute"}}


def test_removing_a_data_foreign_row_always_queues_remove_group_ids():
    result = _run_access_save([["removeGroup", "g-admin"]])
    assert result["error"] is None
    (put,) = result["writes"]
    assert put["body"] == {"group_ids": ["g-own"], "levels": {}, "remove_group_ids": ["g-admin"]}


# ---------------------------------------------------------------------------
# /artifacts — Watch from the list ("Shared with me", "All I can see")
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Lifecycle "Valid until" — a timed expiry must survive an unrelated save


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        (None, ""),
        # a date-only expiry is stored as the exclusive midnight AFTER the last valid day
        ("2026-10-16T00:00:00+00:00", "2026-10-15"),
        # a timed ISO expiry: the date of the instant itself, not the day before
        ("2026-10-16T15:30:00+00:00", "2026-10-16"),
        ("2026-10-16T00:00:01+00:00", "2026-10-16"),
    ],
)
def test_expiry_date_input_distinguishes_midnight_boundary_from_timed_expiry(stored, shown):
    from app.web.router import _expiry_date_input

    assert _expiry_date_input(stored) == shown


def test_lifecycle_save_sends_the_agent_only_when_the_field_changed():
    (untouched,) = _run_lifecycle_save({})["patches"]
    assert "expiry_reminder_agent_id" not in untouched["body"]

    (changed,) = _run_lifecycle_save({"pd-remind-agent": "other-agent"})["patches"]
    assert changed["body"]["expiry_reminder_agent_id"] == "other-agent"

    (cleared,) = _run_lifecycle_save({"pd-remind-agent": ""})["patches"]
    assert cleared["body"]["expiry_reminder_agent_id"] is None


def test_lifecycle_save_sends_expires_at_only_when_the_date_changed():
    (untouched,) = _run_lifecycle_save({})["patches"]
    assert "expires_at" not in untouched["body"]

    (changed,) = _run_lifecycle_save({"pd-expires": "2027-01-31"})["patches"]
    assert changed["body"]["expires_at"] == "2027-01-31"

    (cleared,) = _run_lifecycle_save({"pd-expires": ""})["patches"]
    assert cleared["body"]["expires_at"] is None


def test_artifact_shared_with_includes_a_role_only_group(monkeypatch, fake_repo):
    """A group holding only a Commenter/Editor row in `artifact_grants`, with
    no plain read row in `resource_grants`, still gets a row here — otherwise
    the detail page has nothing to render a Remove button against and the
    owner can never take the grant back (Devin review, PR #2969)."""
    from app.web import router as web_router

    monkeypatch.setattr("app.services.library_sharing.current_share_group_ids", lambda *a, **k: set())
    monkeypatch.setattr(
        "src.repositories.user_groups_repo",
        lambda: type("R", (), {"list_all": staticmethod(lambda: [{"id": "grp-admins", "name": "Admins"}])})(),
    )
    fake_repo.set_grant("pub-1", "grp-admins", "manage")

    rows = web_router._artifact_shared_with(fake_repo, "pub-1")

    assert rows == [{"id": "grp-admins", "name": "Admins", "level": "manage", "is_everyone": False}]


def test_owner_matcher_is_the_same_in_python_and_in_the_typeahead_js():
    """The no-JS fallback links (`_owner_matches`) and the typeahead
    (`artifacts_owner_suggest.js`) must agree on what a word-prefix match is."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    from app.web.router import _owner_matches

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    cases = [
        ("rena", "Renat Mašek", "renat.masek@example.com"),
        ("MASEK", "Renat Mašek", "renat.masek@example.com"),
        ("renat ma", "Renat Mašek", "renat.masek@example.com"),
        ("renat.m", "Renat Mašek", ""),
        ("renat.m", "Renat Mašek", "renat.masek@example.com"),
        ("enat", "Renat Mašek", "renat.masek@example.com"),
        ("example", "Renat Mašek", "renat.masek@example.com"),
        ("nov", "Rosa Nováková", "rosa@example.com"),
        ("", "Rosa Nováková", "rosa@example.com"),
        ("ro zz", "Rosa Nováková", "rosa@example.com"),
        ("strasse", "Hans Straße", ""),
        ("STRASSE", "Hans Straße", ""),
        ("ali", "Alı Yılmaz", ""),
        ("yil", "Alı Yılmaz", ""),
        ("strasse", "Hans Straẞe", ""),
        ("straß", "Hans Strasse", ""),
    ]
    js = Path("app/web/static/js/artifacts_owner_suggest.js").resolve()
    script = (
        f"const m = require({json.dumps(str(js))}).matches;"
        f"const cases = {json.dumps(cases)};"
        "console.log(JSON.stringify(cases.map(([q, n, e]) => m(q, n, e))));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(out.stdout) == [_owner_matches(q, n, e) for q, n, e in cases]
    assert [_owner_matches(q, n, e) for q, n, e in cases] == [
        True, True, True, True, True, False, False, True, False, False, True, True, True, True, True, True,
    ]  # fmt: skip


@pytest.fixture
def preview_on(monkeypatch):
    state = {"on": True}
    monkeypatch.setattr("app.api.ui_previews.preview_enabled", lambda key: state["on"] and key == "artifacts-list")
    return state


def test_banner_link_maps_trashed_status_to_the_trash_view(web_client, owner_headers, preview_on):
    text = web_client.get("/artifacts?q=old&status=trashed", headers=owner_headers).text
    assert 'href="/artifacts-preview?q=old&amp;view=trash"' in text


def test_banner_link_carries_label_topic_owner_and_watching(web_client, owner_headers, preview_on):
    text = web_client.get(
        "/artifacts?tag=to-read&keyword=pricing&owner=u-1&watching=1&live=1&status=draft",
        headers=owner_headers,
    ).text
    assert (
        'href="/artifacts-preview?status=draft&amp;view=watching&amp;label=to-read&amp;topic=pricing&amp;owner=u-1"'
    ) in text
    assert "live=1" not in text.split('id="preview-banner"', 1)[1].split("</", 1)[0]


def test_artifact_settings_return_to_the_design_b_list_only(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, title="Return doc")
    back = "/artifacts-filters?view=mine&amp;sel=" + pub["id"]
    r = web_client.get(
        f"/artifacts/{pub['id']}?return=%2Fartifacts-filters%3Fview%3Dmine%26sel%3D{pub['id']}",
        headers=owner_headers,
    )
    assert r.status_code == 200
    assert f'href="{back}"' in r.text
    for evil in ("https://evil.example/x", "//evil.example/x", "/artifacts-filters//evil.example"):
        page = web_client.get(f"/artifacts/{pub['id']}", params={"return": evil}, headers=owner_headers).text
        assert "evil.example" not in page


def test_content_systems_tab_is_on_every_artifacts_page(web_client, owner_headers):
    for path in ("/artifacts", "/artifacts/content-systems"):
        text = web_client.get(path, headers=owner_headers).text
        assert 'href="/artifacts/content-systems"' in text, path
        assert "Content systems (" in text, path


def test_content_systems_gallery_redirects_when_disabled(web_client, owner_headers, fake_config):
    fake_config["enabled"] = False
    r = web_client.get("/artifacts/content-systems", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302


def test_content_systems_add_modal_markup(web_client, owner_headers):
    text = web_client.get("/artifacts/content-systems", headers=owner_headers).text
    for needle in (
        'id="cs-add-btn"',
        'id="cs-add-modal"',
        'id="cs-add-prompt"',
        'id="cs-add-copy"',
        "artifact-content-systems",
    ):
        assert needle in text, needle


def test_content_system_detail_renders_guide(web_client, owner_headers):
    r = web_client.get("/artifacts/content-systems/data-report", headers=owner_headers)
    assert r.status_code == 200
    assert "Guide" in r.text and "Sections" in r.text and "Checklist" in r.text
    assert "--content-system agnes/data-report@" in r.text


def test_content_system_detail_by_ref(web_client, owner_headers):
    r = web_client.get("/artifacts/content-systems/agnes/data-report@1", headers=owner_headers)
    assert r.status_code == 200


def test_content_system_detail_unknown_is_404(web_client, owner_headers):
    assert web_client.get("/artifacts/content-systems/no-such-thing", headers=owner_headers).status_code == 404


def test_content_system_gallery_and_tab_count_are_not_truncated(web_client, owner_headers, monkeypatch):
    from src.content_systems import resolve, starters

    ref = starters.latest_versions()[0].ref
    summaries = [{"ref": ref} for _ in range(250)]
    monkeypatch.setattr(
        resolve, "list_available", lambda viewer, *, limit=50, offset=0: summaries[offset : offset + limit]
    )
    text = web_client.get("/artifacts/content-systems", headers=owner_headers).text
    assert "Content systems (250)" in text
    assert text.count('class="csg-card"') == 250


def test_gallery_card_shows_example_title(web_client, owner_headers, monkeypatch):
    monkeypatch.setattr("src.content_systems.starters.example_markdown", lambda slug: "# Zebra Quarterly\n\nbody")
    text = web_client.get("/artifacts/content-systems", headers=owner_headers).text
    assert "Example:" in text and "Zebra Quarterly" in text


def test_add_content_system_prompt_asks_for_type_or_style(web_client, owner_headers):
    text = web_client.get("/artifacts/content-systems", headers=owner_headers).text
    prompt = text.split('id="cs-add-prompt"')[1].split("</textarea>")[0]
    assert "document type" in prompt and "writing style" in prompt


def _import_example(fake_service, fake_imports, slug, *, owner="admin1", visibility="instance", audience="everyone"):
    pub = fake_service.create(
        actor={"id": owner},
        title=f"Example {slug}",
        content={"markdown": f"# Example {slug}"},
        visibility=visibility,
        instance_audience=audience,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    fake_imports.upsert(slug, pub["id"], 1, "digest", owner)
    return pub


def test_gallery_card_links_the_example_artifact_when_imported(web_client, owner_headers, fake_service, fake_imports):
    pub = _import_example(fake_service, fake_imports, "runbook")
    r = web_client.get("/artifacts/content-systems", headers=owner_headers)
    assert r.status_code == 200, r.text[:800]
    text = r.text
    card = text.split('data-content-system="agnes/runbook@')[1].split("</article>")[0]
    assert "Open the example artifact" in card
    assert pub["share_id"] in card or pub["id"] in card
    other = text.split('data-content-system="agnes/data-report@')[1].split("</article>")[0]
    assert "Open the example artifact" not in other


def test_gallery_hides_the_example_link_from_a_viewer_who_may_not_open_it(
    web_client, owner_headers, fake_service, fake_imports
):
    _import_example(fake_service, fake_imports, "runbook", audience="shared")
    text = web_client.get("/artifacts/content-systems", headers=owner_headers).text
    card = text.split('data-content-system="agnes/runbook@')[1].split("</article>")[0]
    assert "Open the example artifact" not in card


def _make_public_pub(fake_service, title="Public doc"):
    return fake_service.create(
        actor={"id": "analyst1"},
        title=title,
        content={"markdown": "# Hi"},
        visibility="public",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


PUBLIC_DRAWER_OPTION = "Public — anyone with the link"


def test_new_artifact_drawer_offers_the_public_option_while_links_are_allowed(web_client, owner_headers):
    text = web_client.get("/artifacts", headers=owner_headers).text
    assert PUBLIC_DRAWER_OPTION in text


def test_new_artifact_drawer_omits_the_public_option_when_links_are_denied(web_client, owner_headers, fake_config):
    fake_config["external_access"] = "deny"
    fake_config["default_visibility"] = "instance"
    text = web_client.get("/artifacts", headers=owner_headers).text
    assert PUBLIC_DRAWER_OPTION not in text
    assert "Instance — everyone signed in (per sharing)" in text


def test_list_does_not_call_a_stored_public_artifact_open_to_anyone_when_links_are_denied(
    web_client, owner_headers, fake_service, fake_config
):
    _make_public_pub(fake_service)
    allowed = web_client.get("/artifacts", headers=owner_headers).text
    assert "anyone with the URL can open it" in allowed
    fake_config["external_access"] = "deny"
    denied = web_client.get("/artifacts", headers=owner_headers).text
    assert "anyone with the URL can open it" not in denied
    assert "Anyone with the URL can open it" not in denied
    assert "public links are turned off on this instance" in denied.lower()


def test_detail_page_share_panel_offers_public_only_while_links_are_allowed(
    web_client, owner_headers, fake_service, fake_config
):
    pub = _make_pub(fake_service, "Private-ish doc")
    allowed = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'data-reach-card="public"' in allowed
    fake_config["external_access"] = "deny"
    denied = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'data-reach-card="public"' not in denied
    assert 'data-reach-card="everyone"' in denied


def test_detail_page_explains_a_stored_public_artifact_when_links_are_denied(
    web_client, owner_headers, fake_service, fake_config
):
    pub = _make_public_pub(fake_service)
    allowed = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="pd-access-public-off"' not in allowed
    fake_config["external_access"] = "deny"
    denied = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="pd-access-public-off"' in denied
    assert "only signed-in people it is shared with can open it" in denied
    assert 'data-reach-card="public"' not in denied
    assert 'data-reach="public"' in denied
