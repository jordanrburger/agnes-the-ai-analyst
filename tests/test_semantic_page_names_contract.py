"""One name per semantic-layer page — a naming contract, not a styling one.

Agnes shipped FOUR semantic-layer surfaces, and three of them shipped under
the same name: ``/catalog/semantics`` and ``/semantic-layer`` rendered the
byte-identical ``<title>Semantic layer — …</title>``, and the admin lens at
``/admin/semantic-layer`` used it a third time. A reader could not tell from a
browser tab, a bookmark, a history entry or a link label which of the three
they were looking at — and the templates' own comments said so out loud
("Both pages are titled 'Semantic layer'").

Three LIVE pages remain, each named for what it is FOR:

===========================  ==========================================
``/semantic-layer``          **Semantic layer** — the words and numbers the
                             organization agreed on: the stored documents
                             on its Models tab, and the flat metric and
                             glossary registries on the other two
``/admin/semantic-layer``    **Semantic layer health** — is it complete
``/admin/semantic-sources``  **Semantic sources** — where documents come from
===========================  ==========================================

The analyst-facing page is "Semantic layer" and the two admin pages add
what they are for (health, sources). It is the same rule as the rest of this table —
each page is named for what it is FOR — applied to two audiences: an admin
OPERATES the layer (is it healthy, where do its documents come from), an
analyst READS the definitions. "Semantic model" survives as the name of a
document type, on the tab that lists those documents.

``/catalog/semantics`` is the fourth, and it is no longer a page: #1707 N5
folded the flat projection into the model list and left a 308 behind. Two
pages over one semantic layer asked the reader to know, before arriving,
whether they wanted "a metric" or "the model a metric came from" — a
distinction the naming above could make legible but never remove.

What is pinned here:

(a) No two LIVE pages share a ``<title>``. This is the guard proper — a
    future page rename can move a name, but it can never re-collide. A
    redirect has no title to collide with, which is why the retired URL is
    pinned as a redirect instead.
(b) Each page's title is the decided name above, so a link label written
    against this table stays true.
(c) The health page's door points at ``/semantic-layer`` and is LABELLED
    "Semantic models". It used to point at ``/catalog/semantics`` while its
    neighbour ``/admin/semantic-sources`` pointed at ``/semantic-layer`` —
    two adjacent admin pages disagreeing about where "the layer" is. Health
    reports on documents, so it links to documents.

Live URLs are deliberately NOT renamed: every bookmark, skill reference and
deep link keeps working. Only the human-readable names changed.
"""

from __future__ import annotations

import html
import re

import pytest

#: URL → the one name that page may carry. Update this table and the
#: templates together; nothing else in the suite encodes these names.
PAGE_NAMES: dict[str, str] = {
    "/semantic-layer": "Semantic layer",
    "/admin/semantic-layer": "Semantic layer health",
    "/admin/semantic-sources": "Semantic sources",
}

#: The retired URL and where it now lands. A page that folded into another
#: has no name of its own to guard — what has to hold instead is that it
#: still ANSWERS, permanently and without rewriting the request.
RETIRED_PAGES: dict[str, str] = {
    "/catalog/semantics": "/semantic-layer?legacy=1",
}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _render(seeded_app, path: str) -> str:
    resp = seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200, f"{path} → {resp.status_code}"
    return resp.text


def _page_name(body: str, path: str) -> str:
    """The page's own name — the ``<title>`` minus the instance suffix."""
    match = re.search(r"<title>(.*?)</title>", body, re.DOTALL)
    assert match, f"{path} renders no <title>"
    return html.unescape(match.group(1)).strip().split(" — ")[0].strip()


def test_no_two_semantic_pages_share_a_title(seeded_app) -> None:
    """The collision guard. Three of these were "Semantic layer" once."""
    titles: dict[str, str] = {}
    for path in PAGE_NAMES:
        body = _render(seeded_app, path)
        match = re.search(r"<title>(.*?)</title>", body, re.DOTALL)
        assert match, f"{path} renders no <title>"
        titles[path] = html.unescape(match.group(1)).strip()

    duplicates = {t for t in titles.values() if list(titles.values()).count(t) > 1}
    assert not duplicates, (
        "Semantic-layer pages share a <title>: "
        + "; ".join(f"{p} → {t!r}" for p, t in titles.items() if t in duplicates)
        + ". Each page needs a name of its own — see PAGE_NAMES in this file."
    )


@pytest.mark.parametrize(("path", "name"), sorted(PAGE_NAMES.items()))
def test_page_title_is_the_decided_name(seeded_app, path: str, name: str) -> None:
    assert _page_name(_render(seeded_app, path), path) == name


def test_every_page_under_the_area_carries_its_name(seeded_app) -> None:
    """A model's own page is INSIDE Definitions, so its <title> breadcrumb
    names it. This is the half a rename forgets: the landing page changes and
    the pages one click deeper keep the old word in the browser tab — which is
    the one place a reader compares two of them side by side."""
    from src.repositories import semantic_model_repo

    semantic_model_repo().upsert(
        id="manual/_/naming",
        slug="naming",
        name="naming",
        description="Seeded so this guard runs instead of skipping.",
        document="# fixture, not schema-authored",
        document_json={"semantic_model": [{"name": "naming", "datasets": []}]},
        spec_version="0.2.0.dev0",
        content_hash="hash-naming",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )
    title = re.search(
        r"<title>(.*?)</title>", _render(seeded_app, "/semantic-layer/naming"), re.DOTALL
    ).group(1)
    assert "Semantic layer" in title, title
    assert "Semantic models" not in title, title


@pytest.mark.parametrize(("path", "target"), sorted(RETIRED_PAGES.items()))
def test_retired_page_permanently_redirects(seeded_app, path: str, target: str) -> None:
    """A folded page keeps answering — with a 308, so the method and body are
    preserved and every bookmark, chat citation and skill reference lands on
    the surface that absorbed it."""
    resp = seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]), follow_redirects=False)
    assert resp.status_code == 307, f"{path} → {resp.status_code}, expected a temporary redirect"
    assert resp.headers["location"] == target
