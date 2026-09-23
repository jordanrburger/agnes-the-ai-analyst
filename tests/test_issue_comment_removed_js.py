"""The browser half of a removed comment file (`js/issue_pages.js`).

A file leaves a thread two ways and the page draws one of them:

* **Support removed it.** The slot says so — the filename, then "Removed by
  support" — with no link and no picture, whichever direction the file
  travelled. For an inbound file the slot is found in the RENDERED body,
  because the comment's own text still carries the minted URL; the renderer
  (issue_markdown.js) is not told about removals and is not changed.
* **The uploader deletes an unsent file.** The strip offers a delete control
  on exactly the files the server marked `deletable` for this caller.

Behavioural, driven the way the rest of the page's tests are: the shipped
functions run on node against the DOM stand-in, and the node tree is
inspected. A filename is a string someone outside this instance chose, so
each test that renders one also checks it arrived as TEXT.
"""

from __future__ import annotations

from tests.test_issue_comment_uploads_js import _render_uploads
from tests.test_issue_markdown_rendering import (
    _code_only,
    _function_source,
    _render_comment,
    elements,
    text_of,
    walk,
)

ISSUE = "iss_1"


def _comment(body: str, removed: list[dict] | None = None, **over) -> dict:
    return {
        "issue_id": ISSUE,
        "author_kind": "support",
        "author_display_name": "Support Person",
        "created_at": "2026-09-23T10:00:00Z",
        "body": body,
        "uploads": [],
        "removed_attachments": removed or [],
        **over,
    }


def _body(card: dict) -> dict:
    [body] = [e for e in walk(card) if "iss-comment-body" in (e.get("attrs") or {}).get("class", "")]
    return body


def _classes(node: dict) -> str:
    return (node.get("attrs") or {}).get("class", "")


# ── Inbound: found in the rendered body ───────────────────────────────────


def test_a_removed_inbound_picture_becomes_the_placeholder():
    card = _render_comment(
        _comment(
            f"Here: ![shot.png](/api/issues/{ISSUE}/attachments/26793)",
            [{"id": "26793", "filename": "shot.png"}],
        )
    )
    body = _body(card)
    assert elements(body, "img") == [], "no picture, so nothing is fetched"
    [slot] = [e for e in walk(body) if _classes(e) == "iss-file-removed"]
    assert text_of(slot) == "shot.pngRemoved by support"
    assert elements(slot, "a") == []


def test_only_the_removed_one_is_replaced():
    card = _render_comment(
        _comment(
            f"![a.png](/api/issues/{ISSUE}/attachments/26793) and ![b.png](/api/issues/{ISSUE}/attachments/26794)",
            [{"id": "26793", "filename": "a.png"}],
        )
    )
    body = _body(card)
    [img] = elements(body, "img")
    assert img["attrs"]["src"] == f"/api/issues/{ISSUE}/attachments/26794"
    assert "a.pngRemoved by support" in text_of(body)


def test_a_removed_inbound_non_image_link_is_replaced_too():
    """A non-image arrives as an ordinary link to the same minted path."""
    card = _render_comment(
        _comment(
            f"The log: [crash.log](/api/issues/{ISSUE}/attachments/26795)",
            [{"id": "26795", "filename": "crash.log"}],
        )
    )
    body = _body(card)
    assert [a for a in elements(body, "a") if "attachments" in a["attrs"].get("href", "")] == []
    assert "crash.logRemoved by support" in text_of(body)


def test_a_link_elsewhere_that_happens_to_end_in_the_id_is_left_alone():
    """Only this instance's own minted path names a tracker file."""
    card = _render_comment(
        _comment("[see](https://example.com/attachments/26793)", [{"id": "26793", "filename": "shot.png"}])
    )
    [a] = elements(_body(card), "a")
    assert a["attrs"]["href"] == "https://example.com/attachments/26793"


def test_a_comment_with_nothing_removed_renders_as_before():
    card = _render_comment(_comment(f"![shot.png](/api/issues/{ISSUE}/attachments/26793)"))
    assert len(elements(_body(card), "img")) == 1


def test_an_id_named_like_an_object_property_does_not_match_anything():
    """The lookup is keyed on data from the thread; an inherited property
    must not read as a removed file."""
    card = _render_comment(
        _comment(
            f"![x](/api/issues/{ISSUE}/attachments/constructor)",
            [{"id": "26793", "filename": "shot.png"}],
        )
    )
    assert len(elements(_body(card), "img")) == 1


def test_a_hostile_filename_is_text():
    name = '<img src=x onerror="alert(1)">'
    card = _render_comment(
        _comment(f"![x](/api/issues/{ISSUE}/attachments/26793)", [{"id": "26793", "filename": name}])
    )
    body = _body(card)
    assert elements(body, "img") == []
    assert name in text_of(body)


# ── Outbound: the strip ───────────────────────────────────────────────────


def _upload(**over) -> dict:
    return {"id": "9f2c", "filename": "console.png", "media_type": "image/png", "size_bytes": 12, **over}


def test_a_removed_upload_is_the_placeholder_with_no_link():
    strip = _render_uploads({"issue_id": ISSUE, "uploads": [_upload(removed=True, sent=True)]})
    [slot] = strip["children"]
    assert _classes(slot) == "iss-file-removed"
    assert text_of(slot) == "console.pngRemoved by support"
    assert elements(slot, "img") == [] and elements(slot, "a") == []


def test_a_deletable_upload_carries_a_delete_control():
    strip = _render_uploads({"issue_id": ISSUE, "uploads": [_upload(deletable=True)]})
    [item] = strip["children"]
    assert _classes(item) == "iss-upload"
    [img] = elements(item, "img")
    assert img["attrs"]["src"] == f"/api/issues/{ISSUE}/uploads/9f2c"
    [btn] = elements(item, "button")
    assert btn["attrs"]["type"] == "button"
    assert btn["attrs"]["aria-label"] == "Delete console.png"


def test_an_upload_that_is_not_deletable_has_no_control():
    """Sent, or someone else's: the server said no, and the page does not
    second-guess it."""
    strip = _render_uploads({"issue_id": ISSUE, "uploads": [_upload(deletable=False, sent=True)]})
    [img] = strip["children"]
    assert img["tag"] == "img"
    assert elements(strip, "button") == []


def test_the_delete_sends_a_DELETE_to_the_uploads_own_route():
    """Source-shape, because the click path runs `fetch` and a modal: what is
    pinned is the method and the URL, which are what the route's CSRF
    reasoning rests on, and that a refusal's hint reaches the toast."""
    src = _code_only(_function_source("uploadDeleteButton"))
    assert 'method: "DELETE"' in src
    assert "uploadUrl(issueId, uploadId)" in src
    assert "deleteRefusal(body)" in src
    assert "innerHTML" not in src
