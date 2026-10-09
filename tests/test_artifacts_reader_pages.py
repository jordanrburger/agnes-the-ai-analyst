"""The ported page chrome and client scripts (spec §12, §8.4, §8.5).

What these tests are for: the pages come from the Hub, where every endpoint
was ``/a/{id}`` and every comment call went to ``/api/artifacts/…``. A port
that left one of those behind produces a page that looks right and links
nowhere, which no other test in this task would notice. So this file pins the
rewrite, the copy rule ("artifact", never "artifact"), the escaping.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.artifacts import pages
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
STATIC = Path("app/web/static/artifacts")

PAGE_FUNCTIONS = ("unlock_page", "versions_page", "review_page", "visual_diff_page")


# -- the port: routes and copy ---------------------------------------------


def _rendered_pages() -> dict[str, str]:
    return {
        "unlock": pages.unlock_page(SHARE, None, csrf_token="t", base_url=BASE_URL),
        "versions": pages.versions_page(
            SHARE,
            "Quarterly report",
            [{"number": 1, "state": "live", "title": "Quarterly report", "html_bytes": 10}],
            1,
            protected=False,
            base_url=BASE_URL,
        ),
        "review": pages.review_page(
            SHARE,
            "Quarterly report",
            version=1,
            comments_open=True,
            signed_in=False,
            base_url=BASE_URL,
        ),
        "visual_diff": pages.visual_diff_page(SHARE, 1, 2, added=3, removed=1),
        "gallery": pages.design_systems_page(
            [{"id": "ds_1", "slug": "corp", "name": "Corp", "head_version": 2, "swatches": {"accent": "#123456"}}],
            base_url=BASE_URL,
        ),
        "design_system": pages.design_system_page(
            {"id": "ds_1", "slug": "corp", "name": "Corp"}, [1, 2], 2, "<p>guide</p>"
        ),
    }


@pytest.mark.parametrize("name", sorted(_rendered_pages()))
def test_no_page_keeps_a_hub_route(name):
    """``/a/{id}`` is the Hub's route and never survives; a reader-host
    page never links the main-origin ``/api/artifacts`` API either."""
    # The AI-assistant snippet is the one place a main-origin reference is
    # REQUIRED (it names the MCP tools and the CLI an assistant uses), so it
    # is taken out before the check.
    body = _rendered_pages()[name].replace(pages.ai_head_snippet(SHARE), "")
    assert "/a/" not in body, f"{name} still links a Hub /a/ route"
    assert "/api/artifacts" not in body
    assert "keboola" not in body.lower()


@pytest.mark.parametrize("name", sorted(_rendered_pages()))
def test_every_page_is_a_complete_standalone_document(name):
    body = _rendered_pages()[name]
    assert body.startswith("<!DOCTYPE html>")
    assert "<style>" in body
    # These pages are served on a host with no Agnes static mount, so a
    # reference to the main origin's assets would silently 404.
    assert "/static/" not in body


def test_pages_render_themselves_rather_than_a_dashboard_template():
    """They are not dashboard pages (different host, no session, no rail), so
    the ``base_page.html`` rule does not apply — and they must not reach for
    the template layer at all, whose chrome cannot work on this host."""
    source = Path("app/artifacts/pages.py").read_text()
    for forbidden in ("Jinja2Templates", "TemplateResponse", "get_template", "render_template"):
        assert forbidden not in source, f"pages.py must not render through {forbidden}"
    for body in _rendered_pages().values():
        assert "{% extends" not in body and "{{" not in body


def test_unlock_form_posts_to_the_reader_route_with_a_csrf_field():
    body = pages.unlock_page(SHARE, "nope", csrf_token="tok3n", base_url=BASE_URL)
    assert f'action="/p/{SHARE}/unlock"' in body
    assert 'name="csrf_token" value="tok3n"' in body
    assert "X-Artifact-Password" in body
    assert "nope" in body


def test_versions_page_links_versions_and_diffs():
    body = pages.versions_page(
        SHARE,
        "T",
        [
            {"number": 2, "state": "live", "title": "two"},
            {"number": 1, "state": "live", "title": "one"},
        ],
        2,
        protected=True,
        base_url=BASE_URL,
    )
    assert f'href="/p/{SHARE}/v/2"' in body
    assert f'href="/p/{SHARE}/diff/1..2?format=html"' in body
    assert f'href="/p/{SHARE}/diff/1..2?format=visual"' in body
    assert "password protected" in body
    assert "proposed" not in body


def test_review_page_embeds_the_sandboxed_frame_and_nothing_else():
    body = pages.review_page(SHARE, "T", version=3, comments_open=True, signed_in=True, base_url=BASE_URL)
    assert f'src="/p/{SHARE}/review/frame?v=3"' in body
    # `allow-scripts` WITHOUT `allow-same-origin` is what makes the frame an
    # opaque origin (spec §8.4); adding the latter would hand author script
    # the review page's DOM and the reader's session with it.
    # `allow-popups-to-escape-sandbox` makes a link the helper sends to a new
    # tab an ordinary tab rather than a second opaque-origin sandbox.
    assert 'sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"' in body
    assert "allow-same-origin" not in body
    assert "allow-top-navigation" not in body
    assert 'src="/_static/review.js"' in body
    assert f'data-origin="{BASE_URL}"' in body


def test_visual_diff_embeds_frames_not_author_html():
    body = pages.visual_diff_page(SHARE, 1, 2)
    assert body.count(f'src="/p/{SHARE}/review/frame?v=') == 2
    assert "srcdoc" not in body
    assert body.count('sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"') == 2
    assert "allow-same-origin" not in body


def test_visual_diff_frames_name_each_other_and_scroll_together():
    body = pages.visual_diff_page(SHARE, 1, 2)
    assert f'src="/p/{SHARE}/review/frame?v=1&amp;vs=2"' in body
    assert f'src="/p/{SHARE}/review/frame?v=2&amp;vs=1"' in body
    assert '<input type="checkbox" id="vd-scroll-sync" checked>' in body
    assert '<script src="/_static/visual-diff.js"></script>' in body


def test_visual_diff_script_relays_only_between_its_own_frames():
    js = (Path("app/web/static/artifacts") / "visual-diff.js").read_text()
    assert "source === frames.older.contentWindow" in js
    assert "source === frames.newer.contentWindow" in js
    assert "vd-scroll-sync" in js
    for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write", "fetch("):
        assert forbidden not in js


def test_pages_escape_author_controlled_text():
    """A title, a note and a design-system name all come from an author, and
    these documents share a host with author-controlled content."""
    nasty = '</title><script>alert(1)</script>"'
    body = pages.versions_page(
        SHARE,
        nasty,
        [{"number": 1, "state": "live", "title": nasty, "note": nasty}],
        1,
        protected=False,
    )
    assert "<script>alert(1)" not in body
    assert "&lt;script&gt;" in body

    guide = pages.design_system_page({"id": "ds_1", "slug": "s", "name": nasty}, [1], 1, "<p>x</p>")
    assert "<script>alert(1)" not in guide


def test_a_share_id_from_the_url_is_attribute_escaped():
    body = pages.unlock_page('x" onload="alert(1)', None, csrf_token="t")
    assert 'onload="alert(1)' not in body


def test_reader_menu_tag_is_one_script_with_its_data_attributes():
    tag = pages.reader_menu_script_tag(SHARE)
    assert tag == (
        '<script src="/_static/reader-menu.js" data-share="sharE1" data-readership="0"'
        ' data-signed-in="0" data-view-as="0" data-may-comment="0"'
        ' data-presentation="available"></script>'
    )


def test_present_tag_is_two_scripts_slide_model_then_present():
    tag = pages.present_script_tag(SHARE)
    model_pos = tag.find('<script src="/_static/slide-model.js"')
    present_pos = tag.find('<script src="/_static/present.js"')
    assert model_pos != -1
    assert present_pos != -1
    assert model_pos < present_pos
    assert f'data-share="{SHARE}"' in tag
    assert 'data-presentation="available"' in tag


def test_present_tag_carries_the_presentation_mode():
    tag = pages.present_script_tag(SHARE, presentation="start")
    assert 'data-presentation="start"' in tag


def test_reader_menu_tag_carries_the_presentation_mode():
    tag = pages.reader_menu_script_tag(SHARE, presentation="off")
    assert 'data-presentation="off"' in tag


def test_reader_menu_tag_carries_version_when_given():
    """Spec §8.5 v2: the status block always names a version -- omitted from
    the tag entirely (not just the attribute empty) when unknown."""
    tag = pages.reader_menu_script_tag(SHARE, version=3)
    assert 'data-version="3"' in tag
    assert "data-version" not in pages.reader_menu_script_tag(SHARE)
    assert "data-version" not in pages.reader_menu_script_tag(SHARE, version=None)


def test_reader_menu_tag_carries_the_hide_list_space_joined():
    """The tag renders whatever order the caller passes -- ordering the
    stored deny-list is ``normalize_reader_menu_hidden``'s job, not this
    plain rendering function's."""
    tag = pages.reader_menu_script_tag(SHARE, hidden=["comment", "chat"])
    assert 'data-hide="comment chat"' in tag


def test_reader_menu_tag_omits_data_hide_when_empty():
    assert "data-hide" not in pages.reader_menu_script_tag(SHARE)
    assert "data-hide" not in pages.reader_menu_script_tag(SHARE, hidden=[])


def test_reader_menu_tag_carries_manage_url_only_when_given():
    tag = pages.reader_menu_script_tag(SHARE, manage_url="https://agnes.example.com/artifacts/pub_1")
    assert 'data-manage="https://agnes.example.com/artifacts/pub_1"' in tag
    assert "data-manage" not in pages.reader_menu_script_tag(SHARE, manage_url=None)
    assert "data-manage" not in pages.reader_menu_script_tag(SHARE)


def test_reader_menu_tag_discloses_readership_when_enabled():
    tag = pages.reader_menu_script_tag(SHARE, readership_enabled=True)
    assert 'data-readership="1"' in tag


def test_agent_head_links_and_note_use_artifact_routes():
    links = pages.agent_head_links(BASE_URL, SHARE)
    assert f'href="{BASE_URL}/p/{SHARE}/raw"' in links
    assert f'href="{BASE_URL}/p/{SHARE}/export/markdown"' in links
    assert f'href="{BASE_URL}/context"' in links
    note = pages.agent_note(BASE_URL, SHARE)
    assert "X-Artifact-Password" in note
    assert "/llms.txt" in note


# -- the client scripts -----------------------------------------------------


def _code(path: Path) -> str:
    """The script with its comments stripped.

    These files document their own trust boundary at length, so a naive
    substring check over the whole text matches the prose that EXPLAINS why
    something is forbidden -- and would pass just as happily if the forbidden
    thing were also there in code.
    """
    text = path.read_text()
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)


def test_menu_css_and_the_reader_menu_js_copy_are_identical():
    """The duplication is deliberate (a content document's CSP forbids a
    stylesheet ``<link>``) and this is what keeps it from drifting.

    If this fails: copy ``menu.css`` into the ``CSS`` template literal in
    ``reader-menu.js`` verbatim, or change both.
    """
    css = (STATIC / "menu.css").read_text()
    # Raw, not _code(): the comparison is byte-for-byte, comment included.
    js = (STATIC / "reader-menu.js").read_text()
    embedded = js.split("var CSS = `", 1)[1].split("`", 1)[0]
    assert embedded.strip() == css.strip(), "menu.css and reader-menu.js's CSS constant have drifted"


def test_present_css_byte_identical():
    """The duplication is deliberate (a content document's CSP forbids a
    stylesheet ``<link>``) and this is what keeps it from drifting.

    If this fails: copy ``present.css`` into the ``CSS`` template literal in
    ``present.js`` verbatim, or change both.
    """
    css = (STATIC / "present.css").read_text()
    js = (STATIC / "present.js").read_text()
    embedded = js.split("var CSS = `", 1)[1].split("`", 1)[0]
    assert embedded.strip() == css.strip(), "present.css and present.js's CSS constant have drifted"


def test_menu_has_present_item():
    js = _code(STATIC / "reader-menu.js")
    assert "agnes:present" in js
    assert "Present" in js
    assert "data-agnes-chrome" in js


def test_menu_js_offers_open_in_agnes_chat_only_when_the_discuss_attribute_is_present():
    """Redesign (spec §8.5 v2): the menu shows ONE chat row, never the old
    two near-identical entries. When only ``data-discuss`` is offered (no
    ``data-ask``), its label is "Open in Agnes chat" -- the old "Discuss in
    Agnes" wording is gone."""
    js = _code(STATIC / "reader-menu.js")
    assert '"Open in " + brand + " chat"' in js
    assert "Discuss in Agnes" not in js
    assert "data-discuss" in js
    # Defence in depth: only an http(s) URL from the attribute is ever used.
    assert 'discussUrl.indexOf("https:") !== 0 && discussUrl.indexOf("http:") !== 0' in js


def test_menu_js_discuss_link_has_no_target_blank():
    """"Open in Agnes chat" navigates the top document rather than opening a
    new tab (spec §5.7, PM decision). It was also the workaround for a tab
    opened from the sandboxed document inheriting origin null, which
    ``allow-popups-to-escape-sandbox`` has since fixed; the same-tab
    behaviour stays as the product choice."""
    js = _code(STATIC / "reader-menu.js")
    discuss_section = js[js.index('"Open in " + brand + " chat"') :]
    end = discuss_section.index("groupRow(aiGroup, discussLink")
    discuss_section = discuss_section[:end]
    assert "_blank" not in discuss_section
    assert ".target" not in discuss_section


def test_menu_js_offers_ask_agnes_only_when_the_attribute_is_present():
    js = _code(STATIC / "reader-menu.js")
    assert '"Ask " + brand' in js
    assert "data-ask" in js
    # Same defence in depth as the discuss link: only an http(s) URL is used.
    assert 'askUrl.indexOf("https:") !== 0 && askUrl.indexOf("http:") !== 0' in js
    # Ask wins over Discuss (one chat row, never two): the branch that builds
    # "Ask Agnes" is the `if`, "Open in Agnes chat" is its `else if`.
    assert js.index('"Ask " + brand') < js.index('"Open in " + brand + " chat"')
    assert "if (askUrl) {" in js
    assert "} else if (discussUrl) {" in js


def test_menu_js_ask_link_has_no_target_blank():
    """Same lesson as ``test_menu_js_discuss_link_has_no_target_blank``: a
    tab opened from the sandboxed document inherits origin null, so "Ask
    Agnes" navigates the top document (spec §5.7, PM decision)."""
    js = _code(STATIC / "reader-menu.js")
    ask_section = js[js.index('"Ask " + brand') :]
    ask_section = ask_section[: ask_section.index("groupRow(aiGroup, askLink")]
    assert "_blank" not in ask_section
    assert ".target" not in ask_section


# -- the redesign (information hierarchy + first-time reader, spec §8.5 v2) -


def test_menu_trigger_is_a_hamburger_not_a_question_mark():
    """The trigger used to be a "?" glyph, which implies help. It is now a
    hamburger (three plain bars, drawn with ``createElement`` -- no SVG
    parsed from a string) with an unambiguous label."""
    js = _code(STATIC / "reader-menu.js")
    assert 'btn.setAttribute("aria-label", "Open document menu")' in js
    assert 'btn.title = "Document menu"' in js
    assert 'el("button", "pubmenu-btn", null)' in js
    assert js.count('el("span", "pubmenu-bar", null)') == 3


def test_menu_panel_header_is_document_menu_not_a_faq_question():
    js = _code(STATIC / "reader-menu.js")
    assert 'panel.setAttribute("aria-label", "Document menu")' in js
    assert 'el("h2", null, "Document menu")' in js
    assert "What can I do with this document?" not in js


def test_menu_panel_has_a_close_button():
    js = _code(STATIC / "reader-menu.js")
    assert 'el("button", "pubmenu-close", "×")' in js
    assert 'closeBtn.setAttribute("aria-label", "Close document menu")' in js
    assert 'closeBtn.addEventListener("click"' in js


def test_menu_has_a_status_block_that_is_never_hideable():
    """The status block (version/draft-final, expiry, readership, view-as,
    live-data freshness) has no `isHidden` guard anywhere in it -- an author
    may hide shortcuts, never these disclosures."""
    js = _code(STATIC / "reader-menu.js")
    start = js.index('var status = el("div", "pubmenu-status")')
    end = js.index("var actions = el(")
    status_section = js[start:end]
    assert "isHidden(" not in status_section
    assert "Reads are recorded" in status_section
    assert "Viewing as another person" in status_section
    assert '"Version " + version' in status_section


def test_menu_groups_are_read_and_ai():
    js = _code(STATIC / "reader-menu.js")
    assert 'group("Read")' in js
    assert 'group("AI")' in js
    assert "Version history" in js
    assert "Versions and history" not in js
    assert "Download Markdown" in js
    assert "Read as Markdown" not in js
    assert "Copy for an AI assistant" in js
    assert "Share with an AI assistant" not in js


def test_menu_removed_items_are_gone():
    """Retired outright by the redesign: "Suggest changes" (developer
    jargon, `agnes artifact comment --file`), the owner-facing "Hidden by
    the owner?" footer, and the sign-out row (`/_signout` itself remains
    reachable, just not linked from inside a document a reader might not
    trust)."""
    js = _code(STATIC / "reader-menu.js")
    assert "Suggest changes" not in js
    assert "agnes artifact comment" not in js
    assert "Hidden by the owner" not in js
    assert "Sign out of the reader host" not in js
    assert "_signout" not in js
    assert "Mark slides explicitly" not in js
    assert "`slide` class" not in js


def test_menu_hide_list_is_parsed_from_the_data_hide_attribute():
    js = _code(STATIC / "reader-menu.js")
    assert 'script.getAttribute("data-hide")' in js
    assert "function isHidden(key)" in js
    assert "hidden.indexOf(key) !== -1" in js


def test_menu_primary_actions_row_uses_copy_link_and_comment_hide_keys():
    js = _code(STATIC / "reader-menu.js")
    assert 'isHidden("copy_link")' in js
    assert 'isHidden("comment")' in js
    assert 'el("button", "pubmenu-action", "Copy link")' in js
    assert 'el("a", "pubmenu-action", "Comment")' in js


def test_menu_read_group_rows_use_their_hide_keys():
    js = _code(STATIC / "reader-menu.js")
    assert 'isHidden("present")' in js
    assert 'isHidden("versions")' in js
    assert 'isHidden("markdown")' in js


def test_menu_ai_group_rows_use_their_hide_keys():
    js = _code(STATIC / "reader-menu.js")
    assert 'isHidden("chat")' in js
    assert 'isHidden("copy_for_ai")' in js


def test_menu_manage_row_is_never_in_the_hide_vocabulary():
    """ "Manage document" is gated purely on ``data-manage`` being present --
    an author cannot hide their own manage entry point from themselves."""
    js = _code(STATIC / "reader-menu.js")
    manage_section = js[js.index("var footItems = []") : js.index("if (footItems.length)")]
    assert 'isHidden("manage")' not in manage_section
    assert "manageUrl" in manage_section
    assert "Manage document" in manage_section


def test_menu_manage_url_has_an_http_s_only_guard():
    js = _code(STATIC / "reader-menu.js")
    assert 'manageUrl.indexOf("https:") !== 0 && manageUrl.indexOf("http:") !== 0' in js


def test_menu_has_a_tab_focus_loop():
    js = _code(STATIC / "reader-menu.js")
    assert 'panel.addEventListener("keydown"' in js
    assert 'ev.key !== "Tab"' in js


def test_ask_page_path_is_one_shape_for_every_surface():
    """The reader menu (main-origin URL) and the detail page (same-origin
    href) build the companion page link through ONE helper, so the route
    that serves it has one shape to match. Keyed by the ref the caller
    addresses the artifact with — the share id from the reader host, like
    "Discuss in Agnes" — and percent-encoded, so no ref can add a segment."""
    assert pages.ask_page_path("sharE1") == "/artifacts/sharE1/ask"
    assert pages.ask_page_path("a/b?c") == "/artifacts/a%2Fb%3Fc/ask"


def test_status_bar_tag_draft_attrs_name_owner():
    tag = pages.status_bar_script_tag(
        status="draft",
        owner_name="Ada Lovelace",
        owner_email="ada@example.com",
        may_finalize=True,
        detail_url="https://agnes.example.com/artifacts/pub_1",
        expires_at=None,
        hold_state=None,
        hold_message=None,
        support_url=None,
    )
    assert tag.startswith('<script src="/_static/status-bar.js"')
    assert 'data-status="draft"' in tag
    assert 'data-owner-name="Ada Lovelace"' in tag
    assert 'data-owner-email="ada@example.com"' in tag
    assert 'data-may-finalize="1"' in tag
    assert 'data-detail-url="https://agnes.example.com/artifacts/pub_1"' in tag
    assert "data-expires-at" not in tag
    assert "data-hold-state" not in tag


def test_status_bar_tag_final_without_expiry_tag_present_but_inert():
    tag = pages.status_bar_script_tag(
        status="final",
        owner_name="Ada Lovelace",
        owner_email=None,
        may_finalize=False,
        detail_url="https://agnes.example.com/artifacts/pub_1",
        expires_at=None,
        hold_state=None,
        hold_message=None,
        support_url=None,
    )
    assert 'data-status="final"' in tag
    assert "data-expires-at" not in tag


def test_status_bar_tag_held_attrs():
    tag = pages.status_bar_script_tag(
        status="final",
        owner_name="Ada Lovelace",
        owner_email="ada@example.com",
        may_finalize=False,
        detail_url="https://agnes.example.com/artifacts/pub_1",
        expires_at="2027-01-01T00:00:00+00:00",
        hold_state="pending",
        hold_message="Live data appears after the automatic security check of this version.",
        support_url="https://agnes.example.com/",
    )
    assert 'data-expires-at="2027-01-01T00:00:00+00:00"' in tag
    assert 'data-hold-state="pending"' in tag
    assert 'data-hold-message="Live data appears after the automatic security check of this version."' in tag
    assert 'data-support-url="https://agnes.example.com/"' in tag


def test_status_bar_tag_anonymous_gets_no_owner_email_no_finalize():
    tag = pages.status_bar_script_tag(
        status="draft",
        owner_name="the owner",
        owner_email=None,
        may_finalize=False,
        detail_url="",
        expires_at=None,
        hold_state=None,
        hold_message=None,
        support_url=None,
    )
    assert "data-owner-email" not in tag
    assert 'data-may-finalize="0"' in tag
    assert "data-detail-url" not in tag


def test_status_bar_tag_escapes_attributes():
    nasty = '"><script>alert(1)</script>'
    tag = pages.status_bar_script_tag(
        status="draft",
        owner_name=nasty,
        owner_email=None,
        may_finalize=False,
        detail_url="",
        expires_at=None,
        hold_state=None,
        hold_message=nasty,
        support_url=None,
    )
    assert "<script>alert(1)" not in tag
    assert "&lt;script&gt;" in tag


def test_status_bar_css_byte_identical():
    """Mirrors the ``menu.css`` / ``present.css`` pins above.

    If this fails: copy ``status-bar.css`` into the ``CSS`` template literal
    in ``status-bar.js`` verbatim, or change both.
    """
    css = (STATIC / "status-bar.css").read_text()
    js = (STATIC / "status-bar.js").read_text()
    embedded = js.split("var CSS = `", 1)[1].split("`", 1)[0]
    assert embedded.strip() == css.strip(), "status-bar.css and status-bar.js's CSS constant have drifted"


_PRESENTER_HARNESS = r"""
const fs = require("fs");
const MODEL = fs.readFileSync(process.argv[1], "utf8");
const SRC = fs.readFileSync(process.argv[2], "utf8");
const cfg = JSON.parse(process.argv[3]);
const measures = [];
class Style {
  constructor(owner) { this.owner = owner; this.props = new Map(); }
  get cssText() {
    return Array.from(this.props.entries())
      .map(([k, v]) => k + ": " + v.value + (v.priority ? " !important" : "") + ";")
      .join(" ");
  }
  parse(text) {
    this.props = new Map();
    (text || "").split(";").forEach((decl) => {
      const i = decl.indexOf(":");
      if (i < 0) return;
      let value = decl.slice(i + 1).trim();
      let priority = "";
      if (/!important$/.test(value)) { priority = "important"; value = value.replace(/\s*!important$/, ""); }
      this.props.set(decl.slice(0, i).trim(), { value, priority });
    });
  }
  getPropertyValue(k) { return this.props.has(k) ? this.props.get(k).value : ""; }
  getPropertyPriority(k) { return this.props.has(k) ? this.props.get(k).priority : ""; }
  setProperty(k, v, p) { this.props.set(k, { value: String(v), priority: p || "" }); this.owner.attrs.style = this.cssText; }
  removeProperty(k) { this.props.delete(k); this.owner.attrs.style = this.cssText; }
}
class Text {
  constructor(v) { this.nodeType = 3; this.nodeValue = v; this.parentNode = null; }
  get textContent() { return this.nodeValue; }
}
class El {
  constructor(tag) {
    this.nodeType = 1; this.tagName = tag.toUpperCase(); this.attrs = {}; this.childNodes = [];
    this.parentNode = null; this.listeners = {}; this.hidden = false; this.disabled = false; this.type = "";
    this.style = new Style(this); this.rect = null;
    const self = this;
    this.classList = {
      list() { return (self.attrs["class"] || "").split(/\s+/).filter(Boolean); },
      contains(c) { return this.list().indexOf(c) !== -1; },
      add(c) { if (!this.contains(c)) self.attrs["class"] = this.list().concat([c]).join(" "); },
      remove(c) { if (this.contains(c)) self.attrs["class"] = this.list().filter((x) => x !== c).join(" "); },
    };
  }
  set className(v) { this.attrs["class"] = v; }
  get className() { return this.attrs["class"] || ""; }
  get firstChild() { return this.childNodes[0] || null; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.childNodes.splice(0).forEach((c) => { c.parentNode = null; }); this.appendChild(new Text(String(v))); }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
  getAttribute(k) { return this.hasAttribute(k) ? this.attrs[k] : null; }
  setAttribute(k, v) { if (k === "style") this.style.parse(v); this.attrs[k] = String(v); }
  removeAttribute(k) { if (k === "style") this.style.props = new Map(); delete this.attrs[k]; }
  detach(node) { if (node.parentNode) { const kids = node.parentNode.childNodes; kids.splice(kids.indexOf(node), 1); node.parentNode = null; } }
  appendChild(node) { this.detach(node); node.parentNode = this; this.childNodes.push(node); return node; }
  insertBefore(node, ref) {
    this.detach(node); node.parentNode = this;
    const i = this.childNodes.indexOf(ref);
    this.childNodes.splice(i < 0 ? this.childNodes.length : i, 0, node);
    return node;
  }
  removeChild(node) { this.detach(node); return node; }
  contains(node) { for (let n = node; n; n = n.parentNode) { if (n === this) return true; } return false; }
  descendants() { return this.childNodes.filter((c) => c.nodeType === 1).flatMap((c) => [c].concat(c.descendants())); }
  matches(sel) {
    return sel.split(",").some((part) => {
      const s = part.trim();
      const attr = /^\[([a-z-]+)/.exec(s);
      if (attr) return this.hasAttribute(attr[1]);
      return this.tagName === s.toUpperCase();
    });
  }
  querySelectorAll(sel) { return this.descendants().filter((d) => d.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter((x) => x !== f); }
  focus() { document.activeElement = this; }
  getBoundingClientRect() {
    const base = this.rect || [0, 0, 100, 20];
    let left = base[0], top = base[1], width = base[2], height = base[3];
    measures.push({
      id: this.attrs.id || null,
      presenting: html.classList.contains("agnes-presenting"),
      scrollY: window.scrollY,
      hidden: document.querySelectorAll("[data-agnes-slide-hidden]").length,
    });
    const authorWins = this.style.getPropertyValue("transform") && this.style.getPropertyPriority("transform") !== "important";
    if (this.hasAttribute("data-agnes-slide-scale") && !cfg.scaleBlocked && !authorWins) {
      const s = parseFloat(this.style.getPropertyValue("--agnes-present-scale") || "1");
      left += parseFloat(this.style.getPropertyValue("--agnes-present-tx") || "0");
      top += parseFloat(this.style.getPropertyValue("--agnes-present-ty") || "0");
      width *= s; height *= s;
    }
    top -= window.scrollY; left -= window.scrollX;
    return { left, top, width, height, right: left + width, bottom: top + height };
  }
}
function build(spec) {
  if (typeof spec.text === "string") return new Text(spec.text);
  const node = new El(spec.tag);
  if (spec.id) node.setAttribute("id", spec.id);
  if (spec.cls) node.setAttribute("class", spec.cls);
  if (spec.style) node.setAttribute("style", spec.style);
  Object.entries(spec.attrs || {}).forEach(([k, v]) => node.setAttribute(k, v));
  node.rect = spec.rect || null;
  (spec.kids || []).forEach((k) => node.appendChild(build(k)));
  return node;
}
const html = new El("html");
if (cfg.htmlClass !== undefined) html.setAttribute("class", cfg.htmlClass);
const head = html.appendChild(new El("head"));
const body = html.appendChild(build({ tag: "body", kids: cfg.body }));
const script = new El("script");
if (cfg.presentation) script.setAttribute("data-presentation", cfg.presentation);
const docListeners = {};
function on(map, t, f) { (map[t] = map[t] || []).push(f); }
function off(map, t, f) { map[t] = (map[t] || []).filter((x) => x !== f); }
function fire(map, ev) { (map[ev.type] || []).slice().forEach((f) => f(ev)); }
global.document = {
  currentScript: script, documentElement: html, head, body, readyState: "complete",
  activeElement: body, fullscreenEnabled: false, fullscreenElement: null,
  createElement: (t) => new El(t), createTextNode: (t) => new Text(t),
  getElementById: (id) => html.descendants().find((d) => d.attrs.id === id) || null,
  getElementsByTagName: (t) => html.descendants().filter((d) => d.tagName === t.toUpperCase()),
  querySelectorAll: (sel) => html.querySelectorAll(sel),
  addEventListener: (t, f) => on(docListeners, t, f),
  removeEventListener: (t, f) => off(docListeners, t, f),
};
const winListeners = {};
const timers = [];
const urls = [];
global.Event = class { constructor(type) { this.type = type; } };
global.window = {
  innerWidth: cfg.viewport[0], innerHeight: cfg.viewport[1], scrollX: 0, scrollY: cfg.scrollY || 0,
  location: { pathname: "/p/abc", search: "", hash: cfg.hash || "" },
  scrollTo(x, y) { this.scrollX = x; this.scrollY = y; },
  setTimeout(f) { timers.push(f); return timers.length; },
  clearTimeout(id) { if (id) timers[id - 1] = null; },
  addEventListener: (t, f) => on(winListeners, t, f),
  removeEventListener: (t, f) => off(winListeners, t, f),
  dispatchEvent: (ev) => fire(winListeners, ev),
};
const docState = cfg.historyState === undefined ? null : cfg.historyState;
global.history = {
  state: docState,
  replaceState(state, title, url) {
    urls.push({ url, keptState: state === docState });
    const i = url.indexOf("#");
    window.location.hash = i < 0 ? "" : url.slice(i);
  },
};
eval(MODEL);
eval(SRC);
function chromeButton(label) {
  return body.querySelectorAll("button").find((b) => b.textContent === label);
}
function describe(node) { return node.attrs.id || (node.hasAttribute("data-agnes-slide-text") ? "text:" + node.textContent : node.tagName.toLowerCase()); }
function snapshot() {
  const chrome = body.querySelectorAll("[role]").find((d) => d.getAttribute("role") === "toolbar");
  const counter = body.descendants().find((d) => d.className === "agnes-present-counter");
  const fitted = {};
  html.descendants().filter((d) => d.attrs.id).forEach((d) => {
    fitted[d.attrs.id] = {
      style: d.getAttribute("style"),
      scaled: d.hasAttribute("data-agnes-slide-scale"),
      scale: d.style.getPropertyValue("--agnes-present-scale") || null,
      tx: d.style.getPropertyValue("--agnes-present-tx") || null,
      ty: d.style.getPropertyValue("--agnes-present-ty") || null,
    };
  });
  return {
    presenting: html.classList.contains("agnes-presenting"),
    scrolling: html.classList.contains("agnes-present-scroll"),
    htmlClass: html.getAttribute("class"),
    counter: counter ? counter.textContent : null,
    chromeHidden: chrome ? chrome.hidden : null,
    focused: document.activeElement && document.activeElement !== body ? document.activeElement.textContent : null,
    hidden: html.querySelectorAll("[data-agnes-slide-hidden]").map(describe),
    textSpans: html.querySelectorAll("[data-agnes-slide-text]").length,
    bodyText: body.childNodes.filter((c) => c.nodeType === 3).map((c) => c.nodeValue),
    hash: window.location.hash,
    urls: urls.slice(),
    fitted,
    measures: measures.splice(0),
  };
}
const snaps = [snapshot()];
for (const step of cfg.steps || []) {
  const [kind, a, b, c] = step;
  if (kind === "hash") { window.location.hash = a; fire(winListeners, { type: "hashchange" }); }
  else if (kind === "click") chromeButton(a).listeners.click.forEach((f) => f({}));
  else if (kind === "present") fire(docListeners, { type: "agnes:present", detail: { slide: a } });
  else if (kind === "key") fire(docListeners, { type: "keydown", key: a, shiftKey: false, target: document.activeElement, preventDefault() {} });
  else if (kind === "mousemove") fire(docListeners, { type: "mousemove" });
  else if (kind === "timers") timers.splice(0).forEach((f) => f && f());
  else if (kind === "htmlClass") html.classList.add(a);
  else if (kind === "style") document.getElementById(a).style.setProperty(b, c);
  snaps.push(snapshot());
}
console.log(JSON.stringify(snaps));
"""


def _present(body, steps=(), viewport=(800, 600), **cfg):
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
            _PRESENTER_HARNESS,
            str(STATIC / "slide-model.js"),
            str(STATIC / "present.js"),
            json.dumps({"body": body, "steps": [list(s) for s in steps], "viewport": list(viewport), **cfg}),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def _slides(*ids, rect=None):
    return [
        {"tag": "section", "id": i, "cls": "slide", "kids": [{"text": i}], **({"rect": rect} if rect else {})}
        for i in ids
    ]


def test_present_js_skips_never_rendered_tags_when_building_slide_descriptors():
    body = [
        {"tag": "p", "kids": [{"text": "One"}]},
        {"tag": "hr"},
        {"tag": "p", "kids": [{"text": "Two"}]},
        {"tag": "hr"},
        {"tag": "script", "kids": [{"text": "window.x = 1;"}]},
        {"tag": "style", "kids": [{"text": "p { color: red; }"}]},
        {"tag": "template", "kids": [{"text": "later"}]},
        {"tag": "noscript", "kids": [{"text": "no js"}]},
    ]
    (snap,) = _present(body, hash="#present")
    assert snap["presenting"] is True
    assert snap["counter"] == "1 / 2"


def test_read_notice_button_is_marked_as_agnes_chrome():
    """The readership disclosure button must be excluded from the
    presenter's slide-model walk (``isChromeNode`` gates on
    ``data-agnes-chrome``), same as the reader menu and status bars
    (final-review finding B4)."""
    js = (STATIC / "read-notice.js").read_text()
    assert 'note.setAttribute("data-agnes-chrome", "");' in js


def test_present_js_reenters_on_hashchange():
    loaded, entered, left, again = _present(
        _slides("s1", "s2"), steps=[("hash", "#present=2"), ("click", "Exit"), ("hash", "#present")]
    )
    assert loaded["presenting"] is False
    assert entered["presenting"] is True and entered["counter"] == "2 / 2"
    assert left["presenting"] is False
    assert again["presenting"] is True and again["counter"] == "1 / 2"


def test_present_js_keeps_the_documents_history_state():
    *_, last = _present(
        _slides("s1", "s2"),
        steps=[("key", "ArrowRight"), ("click", "Exit")],
        hash="#present",
        historyState={"doc": 1},
    )
    assert [u["url"] for u in last["urls"]] == ["#present=1", "#present=2", "/p/abc"]
    assert all(u["keptState"] for u in last["urls"]), last["urls"]


def test_present_js_auto_starts_only_at_initial_load():
    loaded, left, hash_moved = _present(
        _slides("s1", "s2"), steps=[("click", "Exit"), ("hash", "#notes")], presentation="start"
    )
    assert loaded["presenting"] is True and loaded["counter"] == "1 / 2"
    assert left["presenting"] is False
    assert hash_moved["presenting"] is False

    (available,) = _present(_slides("s1", "s2"), presentation="available")
    assert available["presenting"] is False


def test_menu_present_item_absent_when_presentation_is_off():
    js = _code(STATIC / "reader-menu.js")
    assert "data-presentation" in js
    assert "presentationOff" in js
    guarded = js.split('if (!presentationOff && !isHidden("present")) {', 1)[1]
    assert 'var presentBtn = el("button"' in guarded.split("\n  }", 1)[0]


def test_status_badge_moves_to_the_top_right_corner_while_presenting():
    """The collapsed status badge is the forced "Draft/Expired" signal
    (spec §2) and must stay visible even during a presentation, but it used
    to sit at the same bottom-left corner the presenter toolbar overlays. It
    now moves to a small badge in the top-right corner while
    ``html.agnes-presenting`` is set, clear of both the toolbar and the
    reader-menu button (which hides outright, see the test below) — a real
    demo-deck regression (v3)."""
    status_css = (STATIC / "status-bar.css").read_text()
    rule = re.search(r"html\.agnes-presenting\s+\.pubstatus-badge\s*\{([^}]*)\}", status_css)
    assert rule, "expected a presenting rule for .pubstatus-badge"
    body = rule.group(1)
    assert re.search(r"top:\s*\.6rem", body)
    assert re.search(r"right:\s*\.6rem", body)
    assert "bottom: auto" in body
    assert "left: auto" in body
    assert re.search(r"font-size:\s*\.62rem", body)


def test_reader_menu_button_and_panel_hide_while_presenting():
    """The reader-menu "?" button (and its panel) used to be lifted above
    the presenter toolbar, but the toolbar's own controls already cover that
    corner and offer their own way out — so the menu button and panel simply
    hide while ``html.agnes-presenting`` is set (pure CSS, so both return on
    exit with no JS bookkeeping) rather than staying reachable over slide
    content (a real demo-deck regression, v3)."""
    menu_css = (STATIC / "menu.css").read_text()
    assert re.search(r"html\.agnes-presenting\s+\.pubmenu-btn\s*\{\s*display:\s*none;\s*\}", menu_css)
    assert re.search(r"html\.agnes-presenting\s+\.pubmenu\s*\{\s*display:\s*none;\s*\}", menu_css)


def test_present_toolbar_overlays_rather_than_reserving_body_padding():
    """A slide sized to exactly fill the viewport (e.g. every panel at
    ``min-height: 100vh``) must render full-bleed: the toolbar now overlays
    the slide instead of reserving space via a bottom body padding, which
    used to force every full-viewport slide into an unwanted, top-left
    anchored scale-down (a real demo-deck regression, v3)."""
    css = (STATIC / "present.css").read_text()
    assert "padding-bottom" not in css


def test_present_fit_scales_against_the_full_viewport_and_centers():
    (snap,) = _present(_slides("s1", "s2", rect=[0, 0, 1000, 1200]), hash="#present")
    assert snap["fitted"]["s1"]["scale"] == "0.5"
    assert snap["fitted"]["s1"]["tx"] == "150px"
    assert snap["fitted"]["s1"]["ty"] == "0px"
    assert snap["scrolling"] is False


def test_present_toolbar_auto_hides_and_reappears_on_activity():
    _, idle, moved, _list_open, list_idle, _list_closed, tabbed, focus_idle = _present(
        _slides("s1", "s2"),
        steps=[
            ("timers",),
            ("mousemove",),
            ("click", "Slides"),
            ("timers",),
            ("click", "Slides"),
            ("key", "Tab"),
            ("timers",),
        ],
        hash="#present",
    )
    assert idle["chromeHidden"] is True
    assert moved["chromeHidden"] is False
    assert list_idle["chromeHidden"] is False
    assert tabbed["focused"] == "Prev"
    assert focus_idle["chromeHidden"] is False


def test_present_keydown_shows_toolbar_before_the_tab_trap_runs():
    _, idle, tabbed = _present(_slides("s1", "s2"), steps=[("timers",), ("key", "Tab")], hash="#present")
    assert idle["chromeHidden"] is True
    assert tabbed["chromeHidden"] is False
    assert tabbed["focused"] == "Prev"


def test_status_bar_static_file_registered():
    from app.api.artifacts_reader import _STATIC_FILES

    assert _STATIC_FILES["status-bar.js"] == ("artifacts/status-bar.js", "application/javascript; charset=utf-8")
    assert _STATIC_FILES["status-bar.css"] == ("artifacts/status-bar.css", "text/css; charset=utf-8")


def test_status_bar_root_carries_agnes_chrome_and_the_window_global():
    js = _code(STATIC / "status-bar.js")
    assert "data-agnes-chrome" in js
    assert "window.AgnesStatusBar" in js
    assert "collapse:" in js
    assert "refresh:" in js


def test_status_bar_restores_the_original_body_padding_rather_than_clearing_it():
    """A fixed stack never appears without SOME height, so the naive form
    (``body.style.paddingTop = height + "px"`` / ``""`` when empty) always
    overrides whatever padding the author's own document declared. The fix
    keeps the author's original inline value (or removes the property if
    there was none) once no bar is showing, and adds the bar's height on top
    of the author's own COMPUTED padding rather than replacing it."""
    js = _code(STATIC / "status-bar.js")
    assert "originalPaddingTopInline" in js
    assert "basePaddingTop" in js
    assert "removeProperty" in js
    assert 'bodyEl.style.paddingTop = ""' not in js


def test_status_bar_expiry_date_reads_in_utc_off_by_the_exclusive_instant():
    """``expires_at`` is the EXCLUSIVE boundary (a date-only expiry of the
    26th is stored as the 27th 00:00:00Z); showing that instant directly, or
    in local time, both misdate the "Valid until"/"Expired on" day for a
    reader east of UTC."""
    js = _code(STATIC / "status-bar.js")
    assert 'timeZone: "UTC"' in js
    assert "deadline.getTime() - 1" in js


def test_status_bar_mailto_is_percent_encoded_but_keeps_the_at_sign():
    js = _code(STATIC / "status-bar.js")
    assert "encodeURIComponent(address)" in js
    assert '.replace(/%40/g, "@")' in js


def test_status_bar_tag_carries_expiry_warning_days_and_draft_mode():
    tag = pages.status_bar_script_tag(
        status="final",
        owner_name="Ada Lovelace",
        owner_email=None,
        may_finalize=False,
        detail_url="",
        expires_at="2027-01-01T00:00:00+00:00",
        hold_state=None,
        hold_message=None,
        support_url=None,
        expiry_warning_days=7,
        draft_mode="full",
    )
    assert 'data-expiry-warning-days="7"' in tag
    assert 'data-draft-mode="full"' in tag


def test_status_bar_tag_expiry_warning_days_and_draft_mode_default():
    tag = pages.status_bar_script_tag(
        status="draft",
        owner_name="Ada Lovelace",
        owner_email=None,
        may_finalize=False,
        detail_url="",
        expires_at=None,
        hold_state=None,
        hold_message=None,
        support_url=None,
    )
    assert 'data-expiry-warning-days="14"' in tag
    assert 'data-draft-mode="badge"' in tag


def test_reader_menu_tag_carries_status_and_expires_at_when_present():
    tag = pages.reader_menu_script_tag(SHARE, status="final", expires_at="2027-01-01T00:00:00+00:00")
    assert 'data-status="final"' in tag
    assert 'data-expires-at="2027-01-01T00:00:00+00:00"' in tag


def test_reader_menu_tag_default_still_matches_the_exact_string():
    """Guards the default-args exact-string test above: omitted `status` /
    `expires_at` must add NOTHING to the tag."""
    tag = pages.reader_menu_script_tag(SHARE)
    assert "data-status" not in tag
    assert "data-expires-at" not in tag


def test_menu_tag_carries_discuss_url_for_a_signed_in_reader():
    tag = pages.reader_menu_script_tag(SHARE, discuss_url="https://agnes.example.com/chat?artifact=pub_1")
    assert 'data-discuss="https://agnes.example.com/chat?artifact=pub_1"' in tag


def test_menu_tag_has_no_discuss_url_for_an_anonymous_reader():
    """``_menu_tail`` passes ``discuss_url=None`` for an anonymous reader
    (``ctx.actor is None``) -- the tag then carries no attribute at all."""
    tag = pages.reader_menu_script_tag(SHARE, discuss_url=None)
    assert "data-discuss" not in tag


def test_menu_tag_carries_ask_url_only_when_given():
    tag = pages.reader_menu_script_tag(SHARE, ask_url="https://agnes.example.com/artifacts/sharE1/ask")
    assert 'data-ask="https://agnes.example.com/artifacts/sharE1/ask"' in tag
    assert "data-ask" not in pages.reader_menu_script_tag(SHARE, ask_url=None)
    assert "data-ask" not in pages.reader_menu_script_tag(SHARE)


def test_menu_tag_has_no_discuss_url_in_view_as():
    """``_menu_tail`` passes ``discuss_url=None`` for a view-as (read-only)
    reader session, same as the anonymous case."""
    tag = pages.reader_menu_script_tag(SHARE, view_as=True, discuss_url=None)
    assert "data-discuss" not in tag


def test_discuss_url_is_attribute_escaped():
    nasty = 'https://agnes.example.com/chat?artifact=x" onload="alert(1)'
    tag = pages.reader_menu_script_tag(SHARE, discuss_url=nasty)
    assert 'onload="alert(1)' not in tag
    assert "&quot;" in tag


def test_status_bar_pure_rule_is_exported_before_touching_the_dom():
    """`AgnesStatusBarRules.classify` (the "which bars apply at time T" rule,
    tests/test_artifacts_status_bar_rules.py) must be assigned to the global
    BEFORE the script reads `document.currentScript` -- otherwise loading the
    file in a document-less runtime (node) would throw instead of just
    exporting the rule and returning."""
    js = _code(STATIC / "status-bar.js")
    export_pos = js.find("globalThis.AgnesStatusBarRules")
    doc_pos = js.find("document.currentScript")
    assert export_pos != -1 and doc_pos != -1
    assert export_pos < doc_pos


def test_status_bar_draft_badge_is_an_accessible_toggle_button():
    js = _code(STATIC / "status-bar.js")
    assert 'pubstatus-draft-toggle", "Draft")' in js
    assert 'draftToggle.setAttribute("aria-expanded", "false")' in js
    assert 'draftToggle.setAttribute("aria-label", "Draft — show details")' in js
    assert 'draftToggle.addEventListener("click"' in js


def test_status_bar_reacts_to_the_tab_becoming_visible_again():
    js = _code(STATIC / "status-bar.js")
    assert 'addEventListener("visibilitychange"' in js
    assert "!document.hidden" in js


def test_status_bar_has_a_polite_live_region_for_later_changes():
    js = _code(STATIC / "status-bar.js")
    assert 'aria-live", "polite"' in js
    assert "function announce(" in js


def test_reader_menu_status_block_shows_available_until_for_a_final_artifact_with_expiry():
    """The ONE place an artifact's expiry date is shown outside the status
    bar's own warning/expired window (design 2026-09-25 §2). Redesign (spec
    §8.5 v2): this now lives in the status block, worded "Available until
    {date}" -- the old About-row "Valid until" wording is gone."""
    js = _code(STATIC / "reader-menu.js")
    assert 'pubStatus === "final" && expiresAt' in js
    assert '"Available until "' in js
    assert "Valid until" not in js
    assert 'timeZone: "UTC"' in js
    assert "deadline.getTime() - 1" in js


def test_status_bar_held_bar_stays_visible_while_collapsed_and_presenting():
    """Fix round 1: a viewer-mode hold is a security condition, not merely
    informational, so ``collapse(true)`` (entering presentation mode) must
    NOT fold it into the corner text badge the way draft/expiry do -- it
    stays a full bar, placed above the collapsible draft/expiry group, and
    is never touched by the code that hides that group."""
    js = _code(STATIC / "status-bar.js")
    # The held bar is created OUTSIDE the collapsible group and inserted
    # BEFORE it (i.e. above it), not appended into it like draft/expiry.
    assert "stack.insertBefore(heldBar, collapsibleGroup)" in js
    # `collapse`/`updateBadge` only ever toggle the collapsible group's
    # display, never the held bar's.
    assert "collapsibleGroup.style.display = collapsed && !badgeOpen" in js
    assert "heldBar.style.display" not in js
    assert "heldBar.hidden = " in js  # still hidden/shown by its OWN state
    # The corner text badge itself never mentions "Data held" anymore.
    badge_text_fn = js.split("function badgeText() {", 1)[1].split("\n  }", 1)[0]
    assert "Data held" not in badge_text_fn
    # resize() must account for the held bar's height even while collapsed
    # (the presenter's body padding logic), so it may not special-case
    # `collapsed` to zero out the stack height.
    assert "collapsed ? 0 : stack.getBoundingClientRect().height" not in js
    assert "stack.getBoundingClientRect().height" in js


def test_status_bar_css_has_a_print_rule_for_a_plain_text_summary():
    css = (STATIC / "status-bar.css").read_text()
    assert "@media print" in css
    assert ".pubstatus-print-line" in css
    # Interactive controls are pointless on paper.
    rule = css.split("@media print", 1)[1]
    assert ".pubstatus-badge" in rule
    assert ".pubstatus-draft-toggle" in rule


def test_review_helper_posts_only_to_its_data_origin():
    """A ``postMessage`` target of ``"*"`` in the frame would let any page
    that managed to embed it receive the reader's selections."""
    js = _code(STATIC / "review-helper.js")
    assert 'getAttribute("data-origin")' in js
    assert "parent.postMessage(message, ORIGIN)" in js
    assert 'postMessage(message, "*")' not in js
    # No origin attribute means the script stays silent rather than broadcast.
    assert "if (!ORIGIN) { return; }" in js


def test_review_helper_opens_document_links_in_a_new_tab():
    """A link that navigated the review frame landed on a page that refuses
    to be framed ("refused to connect"). The helper sends every http(s) link
    that is not a same-document fragment to a new tab; fragments still
    scroll in place."""
    js = _code(STATIC / "review-helper.js")
    assert 'link.setAttribute("target", "_blank")' in js
    assert 'raw.charAt(0) === "#"' in js
    assert 'url.indexOf("https:") !== 0 && url.indexOf("http:") !== 0' in js
    # SVG anchors (lower-case nodeName, SVGAnimatedString `href`) count too.
    assert "String(node.nodeName).toLowerCase()" in js
    assert '"xlink:href"' in js
    # A link inside a highlighted quote is rewritten BEFORE the highlight
    # branch returns, or it would still navigate the frame.
    click = js[js.index('document.addEventListener("click"') :]
    assert click.index("linkOf(event.target)") < click.index('post({ type: "pub-open"')


def test_clicking_a_thread_scrolls_the_document_to_its_passage():
    shell = _code(STATIC / "review.js")
    card = shell[shell.index("function threadCard(") : shell.index("function threadActions(")]
    assert "revealInFrame(thread.id)" in card
    assert 'closest("textarea, input, button, a")' in card
    assert '{ type: "pub-reveal", tid: String(tid) }' in shell
    helper = _code(STATIC / "review-helper.js")
    assert 'data.type === "pub-reveal" && typeof data.tid === "string"' in helper
    reveal = helper[helper.index("function reveal(") :]
    assert "getAttribute(ATTR) === tid" in reveal
    assert "scrollIntoView" in reveal


def test_review_helper_never_reads_a_credential():
    """It runs in an opaque origin and has nothing to read, and it must not
    start trying: no cookie access, no storage, no fetch."""
    js = _code(STATIC / "review-helper.js")
    for forbidden in ("document.cookie", "localStorage", "sessionStorage", "fetch(", "XMLHttpRequest"):
        assert forbidden not in js, f"review-helper.js must not touch {forbidden}"


def test_review_js_validates_messages_and_checks_the_source_window():
    js = _code(STATIC / "review.js")
    assert "event.source !== frame.contentWindow" in js
    assert "function readSelection" in js
    assert "function readAnchored" in js
    # `event.origin` is the string "null" for a sandboxed frame, so it cannot
    # be the check — a test that let this become an origin comparison would
    # be locking in a false sense of safety.
    assert "event.origin" not in js


def test_review_js_renders_html_only_through_the_shared_sanitizer():
    js = _code(STATIC / "review.js")
    for forbidden in ("outerHTML", "insertAdjacentHTML", "document.write", "marked.parse"):
        assert forbidden not in js, f"review.js must not use {forbidden}"
    sinks = re.findall(r"innerHTML\s*=\s*([^;]*)", js)
    assert sinks, "comment bodies are expected to render as sanitized Markdown"
    for sink in sinks:
        assert sink.startswith("window.AgnesMarkdown.render("), f"unsanitized innerHTML sink: {sink}"


def test_review_page_loads_the_markdown_sanitizer_before_review_js():
    from app.api.artifacts_reader import _STATIC_FILES

    assert _STATIC_FILES["marked.min.js"][0] == "vendor/marked.min.js"
    assert _STATIC_FILES["markdown-safe.js"][0] == "js/components/markdown_safe.js"
    body = pages.review_page(SHARE, "T", version=3, comments_open=True, signed_in=True, base_url=BASE_URL)
    marked = body.index('src="/_static/marked.min.js"')
    sanitizer = body.index('src="/_static/markdown-safe.js"')
    review = body.index('src="/_static/review.js"')
    assert marked < sanitizer < review


def test_review_js_carries_no_guest_credential():
    """Guest invitations are gone: nothing on the review page reads a URL
    fragment or sends a guest header."""
    js = _code(STATIC / "review.js")
    assert "X-Artifact-Guest" not in js
    assert "invite=" not in js


def test_review_js_shows_document_comments_and_statuses():
    js = _code(STATIC / "review.js")
    assert 'thread.kind === "document"' in js or 'thread.kind !== "document"' in js
    assert '"/status"' in js
    assert "addressed_in_version" in js


def test_review_js_calls_the_reader_host_comment_routes():
    js = _code(STATIC / "review.js")
    assert 'var PATH = "/p/" + encodeURIComponent(SHARE);' in js
    assert 'credentials: "same-origin"' in js
    assert "/api/artifacts" not in js
    assert "/api/artifacts" not in js
    assert "/api/artifacts" not in js


def test_reader_menu_js_builds_its_dom_without_parsing_markup():
    js = _code(STATIC / "reader-menu.js")
    for forbidden in ("innerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js
    assert "data-share" in js
    assert "/api/" not in js  # the menu calls nothing


def test_the_artifact_assets_exist_and_are_the_static_allowlist():
    from app.api.artifacts_reader import _STATIC_FILES

    ours = {name for name, (rel, _ct) in _STATIC_FILES.items() if rel.startswith("artifacts/")}
    assert ours == {
        "reader-menu.js",
        "read-notice.js",
        "agnes-artifact.js",
        "gate.js",
        "embed-gate.js",
        "embed-diff.js",
        "visual-diff.js",
        "review-helper.js",
        "ask-helper.js",
        "review.js",
        "respond.js",
        "review.css",
        "menu.css",
        "present.js",
        "slide-model.js",
        "present.css",
        "status-bar.js",
        "status-bar.css",
    }
    for relative, _ct in _STATIC_FILES.values():
        assert (Path("app/web/static") / relative).is_file(), relative


def test_review_css_uses_only_page_tokens():
    """No literal colour: the palette comes from the page's own inline
    ``:root`` (``pages._CSS``), which declares the dark re-points too."""
    css = (STATIC / "review.css").read_text()
    assert not re.search(r":\s*#[0-9a-fA-F]{3,6}\b", css), "review.css should use var(--token), not a hex literal"


# -- the pages the router actually serves ----------------------------------


def test_versions_html_page_is_served(reader_client):
    response = reader_client.get(f"/p/{SHARE}/versions?format=html")
    assert response.status_code == 200
    assert "Version history" in response.text


def test_review_page_is_served_and_is_not_sandboxed(reader_client):
    response = reader_client.get(f"/p/{SHARE}/review")
    assert response.status_code == 200
    assert "sandbox" not in response.headers["content-security-policy"]
    assert f'src="/p/{SHARE}/review/frame' in response.text


def test_visual_diff_is_served(reader_client, reader_state):
    reader_state["repo"].versions.append(_fx.make_version(2))
    response = reader_client.get(f"/p/{SHARE}/diff/1..2?format=visual")
    assert response.status_code == 200
    assert response.text.count("review/frame?v=") == 2


def test_a_malformed_diff_spec_is_a_400(reader_client):
    response = reader_client.get(f"/p/{SHARE}/diff/not-a-spec")
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_diff_spec"


def test_llms_txt_and_context_describe_the_real_routes(reader_client):
    text = reader_client.get("/llms.txt").text
    assert "/p/<share_id>" in text
    assert "X-Artifact-Guest" not in text
    assert "document comment" in text
    assert "artifact" in text.lower()

    manifest = reader_client.get("/context").json()
    assert manifest["host"] == HOST
    # Built from the registered routes, so it cannot describe a surface that
    # is gone or omit one that is new.
    paths = {row["path"] for row in manifest["routes"]}
    assert "/p/{share_id}" in paths
    assert "/p/{share_id}/review/frame" in paths
    assert not any(path.startswith("/_") for path in paths)
    assert manifest["limits"]["max_concurrent_streams"] >= 1


def test_context_reports_live_limits_not_the_defaults(reader_client, monkeypatch):
    from app.instance_config import artifacts_limits

    limits = artifacts_limits()
    limits["max_exports_per_hour"] = 7
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: limits)
    assert reader_client.get("/context").json()["limits"]["max_exports_per_hour"] == 7


def test_source_is_served_as_text_not_as_a_document(reader_client):
    response = reader_client.get(f"/p/{SHARE}/source")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")


def test_export_markdown_is_an_attachment_naming_its_provenance(reader_client):
    response = reader_client.get(f"/p/{SHARE}/export/markdown")
    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["x-artifact-markdown-source"] == "original"


def test_download_redirects_to_a_presigned_url(reader_client):
    response = reader_client.get(f"/p/{SHARE}/raw?download=1", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("https://signed.example/")


def test_present_tag_on_head_and_version_only(reader_client, reader_state):
    """The presenter script is appended to the head document and to a live
    version page, never to ``/raw``, ``?raw=1`` or ``/review/frame`` (spec
    §3 route matrix)."""
    head = reader_client.get(f"/p/{SHARE}")
    assert "/_static/present.js" in head.text

    version = reader_client.get(f"/p/{SHARE}/v/1")
    assert "/_static/present.js" in version.text

    raw_version = reader_client.get(f"/p/{SHARE}/v/1?raw=1")
    assert "/_static/present.js" not in raw_version.text

    raw = reader_client.get(f"/p/{SHARE}/raw")
    assert "/_static/present.js" not in raw.text

    frame = reader_client.get(f"/p/{SHARE}/review/frame")
    assert "/_static/present.js" not in frame.text


def test_presentation_off_hides_the_menu_present_item_but_keeps_present_js(reader_client, reader_state):
    """Fix round 2 (spec §3 Entry): ``off`` drops the reader-menu "Present"
    row, but ``present.js`` still loads — the ``#present`` fragment must
    keep working even with the menu item gone."""
    reader_state["repo"].artifact["presentation"] = "off"
    response = reader_client.get(f"/p/{SHARE}")
    assert "/_static/present.js" in response.text
    assert 'data-presentation="off"' in response.text


def test_presentation_start_marks_the_present_tag_and_menu(reader_client, reader_state):
    reader_state["repo"].artifact["presentation"] = "start"
    response = reader_client.get(f"/p/{SHARE}")
    text = response.text
    present_tag = text[text.find('src="/_static/present.js"') - 40 :]
    assert 'data-presentation="start"' in present_tag


def test_a_reserved_version_is_not_readable(reader_client, reader_state):
    """Only a live version is served; an upload still in flight is a 404."""
    reader_state["repo"].versions.append(_fx.make_version(2, state="reserved"))
    assert reader_client.get(f"/p/{SHARE}/v/2").status_code == 404
    assert reader_client.get(f"/p/{SHARE}/source?v=2").status_code == 404
    assert reader_client.get(f"/p/{SHARE}/export/markdown?v=2").status_code == 404
    listed = reader_client.get(f"/p/{SHARE}/versions").json()["versions"]
    assert [row["number"] for row in listed] == [1]
    assert reader_client.get(f"/p/{SHARE}/source").status_code == 200


def test_mark_user_grant_seen_skips_an_admin_view_as_open(monkeypatch):
    """``ctx.read_only`` means an admin "view as" open, not the grantee's
    own read — it must never clear the grantee's "New" badge on the
    grantee's behalf (final-review finding B5)."""
    from app.api.artifacts_reader import _mark_user_grant_seen
    from app.artifacts.reader_auth import ReaderContext

    # _mark_user_grant_seen swallows any exception from the repo call (a
    # repo failure must never fail the document response), so a plain call
    # counter -- not an exception -- is what proves the repo was never
    # reached.
    calls = []

    class _FakeRepo:
        def mark_user_grant_seen(self, artifact_id, user_id):
            calls.append((artifact_id, user_id))

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _FakeRepo())
    ctx = ReaderContext(
        artifact={"id": "pub_1"},
        actor={"id": "grantee1", "level": "read"},
        level="read",
        read_only=True,
    )
    _mark_user_grant_seen(ctx)
    assert calls == []


def test_present_js_explicit_path_hides_bare_sibling_text():
    body = [{"text": "Introduction"}, {"text": "  "}, *_slides("s1", "s2")]
    shown, left = _present(body, steps=[("click", "Exit")], hash="#present=2")
    assert shown["hidden"] == ["text:Introduction", "s1"]
    assert shown["textSpans"] == 1
    assert left["hidden"] == []
    assert left["textSpans"] == 0
    assert left["bodyText"] == ["Introduction", "  "]


def test_present_js_exit_restores_the_original_hash():
    _, entered, left = _present(_slides("s1", "s2"), steps=[("present", 1), ("click", "Exit")], hash="#methodology")
    assert entered["hash"] == "#present=1"
    assert left["hash"] == "#methodology"

    _, from_fragment = _present(_slides("s1", "s2"), steps=[("click", "Exit")], hash="#present=2")
    assert from_fragment["hash"] == ""


def test_present_js_content_root_uses_the_model_and_descends_wrappers():
    sections = [
        {"tag": "h2", "kids": [{"text": "A"}]},
        {"tag": "p", "kids": [{"text": "a"}]},
        {"tag": "h2", "kids": [{"text": "B"}]},
        {"tag": "p", "kids": [{"text": "b"}]},
    ]
    (nested,) = _present([{"tag": "main", "kids": [{"tag": "article", "kids": sections}]}], hash="#present")
    assert nested["counter"] == "1 / 2"

    wrapped = [{"tag": "div", "cls": "page", "kids": [{"tag": "div", "kids": sections}]}]
    (descended,) = _present(wrapped, hash="#present")
    assert descended["counter"] == "1 / 2"


def test_present_js_exit_removes_only_what_the_presenter_added():
    body = [
        {"tag": "section", "id": "s1", "cls": "slide", "style": "color: red", "rect": [0, 0, 1600, 1200]},
        *_slides("s2"),
    ]
    _, presenting, left = _present(body, steps=[("htmlClass", "mine"), ("click", "Exit")], hash="#present", htmlClass="author")
    assert presenting["fitted"]["s1"]["scaled"] is True
    assert left["htmlClass"] == "author mine"
    assert left["fitted"]["s1"] == {"style": "color: red", "scaled": False, "scale": None, "tx": None, "ty": None}

    _, untouched = _present(_slides("s1", "s2"), steps=[("click", "Exit")], hash="#present")
    assert untouched["htmlClass"] is None


def test_status_badge_text_delegates_to_the_rule_with_the_latest_expiry():
    """The collapsed badge's text comes from the DOM-free
    ``AgnesStatusBarRules.badgeLabel`` (node-tested in
    tests/test_artifacts_status_bar_rules.py), fed the latest expiry
    classification — so the pre-expiry warning survives presenting
    (PR #2961 review, round 2)."""
    js = _code(STATIC / "status-bar.js")
    body = js.split("function badgeText() {", 1)[1].split("\n  }", 1)[0]
    assert "badgeLabel(status, lastExpiryResult)" in body
    assert "lastExpiryResult = result;" in js


def test_present_fit_anchors_an_overflowing_slide_to_the_top():
    (snap,) = _present(_slides("s1", "s2", rect=[0, 0, 400, 4000]), hash="#present")
    assert snap["fitted"]["s1"]["scale"] == "0.3"
    assert snap["fitted"]["s1"]["ty"] == "0px"
    assert snap["fitted"]["s1"]["tx"] == "340px"
    assert snap["scrolling"] is True


def test_status_expiry_render_recomputes_the_body_padding():
    """The expiry timer can show, restyle or hide the warning bar long after
    load; ``renderExpiry`` re-measures the stack itself so the bar never
    overlaps the document until a window resize (PR #2961 review, round 3)."""
    js = _code(STATIC / "status-bar.js")
    body = js.split("function renderExpiry() {", 1)[1].split("\n  }\n", 1)[0]
    assert "resize();" in body


def test_present_fit_overrides_an_author_inline_transform_and_restores_it():
    body = [
        {"tag": "section", "id": "s1", "cls": "slide", "style": "transform: rotate(0deg)", "rect": [0, 0, 1600, 1200]},
        *_slides("s2"),
    ]
    presenting, left = _present(body, steps=[("click", "Exit")], hash="#present")
    assert "transform: translate(0px, 0px) scale(0.5) !important" in presenting["fitted"]["s1"]["style"]
    assert presenting["scrolling"] is False
    assert left["fitted"]["s1"]["style"] == "transform: rotate(0deg)"

    *_, changed = _present(
        body, steps=[("style", "s1", "transform", "rotate(5deg)"), ("click", "Exit")], hash="#present"
    )
    assert "transform: rotate(5deg);" in changed["fitted"]["s1"]["style"]


def test_present_fit_scrolls_when_the_scale_did_not_take_effect():
    (blocked,) = _present(_slides("s1", "s2", rect=[0, 0, 1600, 1200]), hash="#present", scaleBlocked=True)
    assert blocked["fitted"]["s1"]["scaled"] is True
    assert blocked["scrolling"] is True

    (applied,) = _present(_slides("s1", "s2", rect=[0, 0, 1600, 1200]), hash="#present")
    assert applied["scrolling"] is False


def test_present_show_applies_layout_before_measuring_the_slide():
    body = [{"text": "Intro"}, *_slides("s1", "s2", rect=[0, 2000, 400, 300])]
    _, entered = _present(body, steps=[("hash", "#present=2")], scrollY=1500)
    assert entered["measures"], entered
    assert all(m["presenting"] and m["scrollY"] == 0 and m["hidden"] == 2 for m in entered["measures"]), entered[
        "measures"
    ]


def test_present_fit_scales_the_union_as_one_picture():
    body = [
        {"tag": "h2", "id": "h-a", "kids": [{"text": "A"}], "rect": [0, 0, 800, 100]},
        {"tag": "p", "id": "p-a", "kids": [{"text": "a"}], "rect": [0, 100, 800, 1100]},
        {"tag": "h2", "id": "h-b", "kids": [{"text": "B"}]},
        {"tag": "p", "id": "p-b", "kids": [{"text": "b"}]},
    ]
    (snap,) = _present(body, hash="#present")
    assert snap["hidden"] == ["h-b", "p-b"]
    heading, paragraph = snap["fitted"]["h-a"], snap["fitted"]["p-a"]
    assert heading["scale"] == paragraph["scale"] == "0.5"
    assert (heading["tx"], heading["ty"]) == ("200px", "0px")
    assert (paragraph["tx"], paragraph["ty"]) == ("200px", "-50px")
    assert snap["scrolling"] is False


def test_present_overflow_checks_position_not_just_size():
    (offscreen,) = _present(_slides("s1", "s2", rect=[900, 0, 100, 100]), hash="#present")
    assert offscreen["fitted"]["s1"]["scaled"] is True
    assert offscreen["fitted"]["s1"]["tx"] == "-550px"

    (inside,) = _present(_slides("s1", "s2", rect=[100, 100, 100, 100]), hash="#present")
    assert inside["fitted"]["s1"]["scaled"] is False


@pytest.mark.parametrize(("password", "offered"), [(None, True), ("hashed", False)])
def test_menu_tail_offers_discuss_only_where_the_agent_can_read(monkeypatch, password, offered):
    """A signed-in public-link reader with no grant gets "Discuss in Agnes"
    — the chat it opens resolves through the same ``agent_read_level`` — but
    not on a password-protected link, where the chat would 404."""
    from app.api import artifacts_reader
    from app.artifacts import access
    from app.artifacts.reader_auth import ReaderContext

    monkeypatch.setattr(access, "effective_level", lambda user, pub: None)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "allow"})
    monkeypatch.setattr(artifacts_reader, "main_origin", lambda: "https://agnes.example.com")
    pub = {
        "id": "pub_1",
        "share_id": SHARE,
        "owner_user_id": "owner",
        "visibility": "public",
        "status": "live",
        "reader_menu": True,
        "password_hash": password,
    }
    ctx = ReaderContext(
        artifact=pub,
        actor={"id": "reader1", "level": "read"},
        level="read",
        user={"id": "reader1", "email": "r@test.com"},
    )
    monkeypatch.setattr("app.auth.access.can_access", lambda *a, **k: True)
    tag = artifacts_reader._menu_tail(ctx, _chat_request()).decode()
    assert ("data-discuss" in tag) is offered
    if offered:
        # The share id, never the internal id: only the share id opens a
        # public link, and a rotation must cut the chat off with the link.
        assert f"/chat?artifact={SHARE}" in tag
        assert "pub_1" not in tag


def _chat_request(*, enabled: bool = True, started: bool = True):
    """A request whose app has chat on (or off) — what `_menu_tail` reads the
    chat-enabled check from."""
    from types import SimpleNamespace

    state = SimpleNamespace(
        chat_config=SimpleNamespace(enabled=enabled),
        chat_manager=object() if started else None,
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


def _granted_reader_ctx():
    from app.artifacts.reader_auth import ReaderContext

    pub = {
        "id": "pub_1",
        "share_id": SHARE,
        "owner_user_id": "owner",
        "visibility": "instance",
        "status": "live",
        "reader_menu": True,
    }
    return ReaderContext(
        artifact=pub,
        actor={"id": "reader1", "level": "read"},
        level="read",
        user={"id": "reader1", "email": "r@test.com"},
    )


@pytest.mark.parametrize(
    ("chat_grant", "enabled", "started", "offered"),
    [
        (True, True, True, True),
        # No `chat` grant: the link would land on a no-access page.
        (False, True, True, False),
        # Chat is off on this instance.
        (True, False, True, False),
    ],
)
def test_menu_tail_offers_discuss_only_to_a_reader_who_can_chat(monkeypatch, chat_grant, enabled, started, offered):
    """ "Discuss in Agnes" is offered only where the reader could actually
    start the chat it opens: chat on for the instance, and the reader holding
    the `chat` grant through the SAME `can_access` predicate the chat API's
    `require_chat_access` gates on."""
    from app.api import artifacts_reader
    from app.artifacts import access

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    monkeypatch.setattr(artifacts_reader, "main_origin", lambda: "https://agnes.example.com")
    seen = []

    def _can_access(user_id, resource_type, resource_id, *a, **k):
        seen.append((user_id, resource_type, resource_id))
        return chat_grant

    monkeypatch.setattr("app.auth.access.can_access", _can_access)

    tag = artifacts_reader._menu_tail(_granted_reader_ctx(), _chat_request(enabled=enabled, started=started)).decode()

    assert ("data-discuss" in tag) is offered
    if enabled:
        assert seen == [("reader1", "chat", "chat")]


@pytest.mark.parametrize(
    ("switch", "chat_enabled", "chat_grant", "offered"),
    [
        (True, True, True, True),
        # The instance switch is off: the companion page would refuse.
        (False, True, True, False),
        # The artifact has not opted in.
        (True, False, True, False),
        # Everything Discuss needs still applies (here: no `chat` grant).
        (True, True, False, False),
    ],
)
def test_menu_tail_offers_ask_agnes_under_the_discuss_guard_plus_the_chat_gates(
    monkeypatch, switch, chat_enabled, chat_grant, offered
):
    """ "Ask Agnes" (spec §5.7) is offered under the SAME guard as "Discuss in
    Agnes" — a signed-in, non-view-as reader the agent could read for who may
    start a chat — AND the two chat gates: the instance switch
    ``artifacts.chat.enabled`` (read per call) and the artifact's own
    ``chat_enabled``. It links the main-origin companion page by the share id
    the reader addressed the artifact with, like Discuss does."""
    from app.api import artifacts_reader
    from app.artifacts import access

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    monkeypatch.setattr(artifacts_reader, "main_origin", lambda: "https://agnes.example.com")
    monkeypatch.setattr("app.auth.access.can_access", lambda *a, **k: chat_grant)
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: switch)
    ctx = _granted_reader_ctx()
    ctx.artifact["chat_enabled"] = chat_enabled

    tag = artifacts_reader._menu_tail(ctx, _chat_request()).decode()

    assert ("data-ask" in tag) is offered
    if offered:
        assert f'data-ask="https://agnes.example.com/artifacts/{SHARE}/ask"' in tag
        assert "pub_1" not in tag
    # Discuss keeps its own, wider rule: the chat gates never hide it.
    assert ("data-discuss" in tag) is chat_grant


def test_menu_tail_offers_ask_agnes_to_no_anonymous_or_view_as_reader(monkeypatch):
    from app.api import artifacts_reader
    from app.artifacts import access
    from app.artifacts.reader_auth import ReaderContext

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    monkeypatch.setattr(artifacts_reader, "main_origin", lambda: "https://agnes.example.com")
    monkeypatch.setattr("app.auth.access.can_access", lambda *a, **k: True)
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    granted = _granted_reader_ctx()
    granted.artifact["chat_enabled"] = True
    anonymous = ReaderContext(artifact=granted.artifact, actor=None, level="read", user=None)
    view_as = ReaderContext(
        artifact=granted.artifact, actor=granted.actor, level="read", user=granted.user, read_only=True
    )
    for ctx in (anonymous, view_as):
        tag = artifacts_reader._menu_tail(ctx, _chat_request()).decode()
        assert "data-ask" not in tag and "data-discuss" not in tag


# -- _menu_tail: version / hidden / manage_url (spec §8.5 v2) ---------------


def test_menu_tail_passes_the_shown_version_falling_back_to_head(monkeypatch):
    from app.api import artifacts_reader
    from app.artifacts import access

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    ctx = _granted_reader_ctx()
    ctx.artifact["head_version"] = 4
    # No `number` given (the head route): falls back to head_version.
    tag = artifacts_reader._menu_tail(ctx, _chat_request()).decode()
    assert 'data-version="4"' in tag
    # A numbered route passes its own `number` through, not the head.
    tag2 = artifacts_reader._menu_tail(ctx, _chat_request(), 2).decode()
    assert 'data-version="2"' in tag2


def test_menu_tail_reads_the_stored_hide_list_tolerantly(monkeypatch):
    """An unknown key in the stored deny-list (a row retired since it was
    saved, or a stray value) is dropped, not a reason to fail the response."""
    from app.api import artifacts_reader
    from app.artifacts import access

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    ctx = _granted_reader_ctx()
    ctx.artifact["reader_menu_hidden"] = ["comment", "not-a-real-item", "chat"]
    tag = artifacts_reader._menu_tail(ctx, _chat_request()).decode()
    assert "data-hide" in tag
    assert "not-a-real-item" not in tag
    assert "comment" in tag
    assert "chat" in tag


def test_menu_tail_omits_data_hide_when_the_column_is_absent_or_empty(monkeypatch):
    from app.api import artifacts_reader
    from app.artifacts import access

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    ctx = _granted_reader_ctx()
    # `reader_menu_hidden` simply absent from the row (pre-migration state).
    tag = artifacts_reader._menu_tail(ctx, _chat_request()).decode()
    assert "data-hide" not in tag
    ctx.artifact["reader_menu_hidden"] = []
    tag2 = artifacts_reader._menu_tail(ctx, _chat_request()).decode()
    assert "data-hide" not in tag2


def test_menu_tail_offers_manage_url_only_to_a_manager_not_view_as(monkeypatch):
    from app.api import artifacts_reader
    from app.artifacts import access
    from app.artifacts.reader_auth import ReaderContext

    origin = "https://agnes.example.com"
    monkeypatch.setattr(artifacts_reader, "main_origin", lambda: origin)
    # Discuss/Ask's own gate (`_agent_may_read`) also reads `effective_level`;
    # pin it so this test exercises only the manage-url wiring.
    monkeypatch.setattr(access, "effective_level", lambda user, pub: "manage")

    pub = {
        "id": "pub_1",
        "share_id": SHARE,
        "owner_user_id": "owner",
        "visibility": "instance",
        "status": "live",
        "reader_menu": True,
    }
    manager = ReaderContext(
        artifact=pub, actor={"id": "owner", "level": "manage"}, level="manage", user={"id": "owner"}
    )
    tag = artifacts_reader._menu_tail(manager, _chat_request()).decode()
    assert f'data-manage="{origin}/artifacts/pub_1"' in tag

    reader_only = ReaderContext(artifact=pub, actor={"id": "r", "level": "read"}, level="read", user={"id": "r"})
    assert "data-manage" not in artifacts_reader._menu_tail(reader_only, _chat_request()).decode()

    view_as_manager = ReaderContext(
        artifact=pub, actor=manager.actor, level="manage", user=manager.user, read_only=True
    )
    assert "data-manage" not in artifacts_reader._menu_tail(view_as_manager, _chat_request()).decode()


def test_menu_tail_offers_discuss_after_a_stale_google_group_resyncs(monkeypatch):
    """A reader whose Google Workspace groups just changed sees a first
    `can_access` miss — `user_may_start_chat` must retry after a resync, the
    SAME "check, resync, check again" every other chat route runs through
    `require_chat_access`, instead of taking the miss as final and hiding the
    link from someone who could actually chat."""
    from app.api import artifacts_reader
    from app.artifacts import access

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    monkeypatch.setattr(artifacts_reader, "main_origin", lambda: "https://agnes.example.com")

    calls = {"n": 0}

    def _can_access(user_id, resource_type, resource_id, *a, **k):
        calls["n"] += 1
        return calls["n"] > 1  # miss, then hit after the resync

    monkeypatch.setattr("app.auth.access.can_access", _can_access)
    monkeypatch.setattr("app.auth.access._maybe_resync_google_groups", lambda user_id, email: True)

    tag = artifacts_reader._menu_tail(_granted_reader_ctx(), _chat_request()).decode()

    assert "data-discuss" in tag
    assert calls["n"] == 2


def test_menu_tail_offers_discuss_when_chat_runs_on_another_role(monkeypatch):
    """A role-split deployment: this process has no chat manager because the
    gateway role runs chat elsewhere — chat is still available."""
    from app.api import artifacts_reader
    from app.artifacts import access

    monkeypatch.setattr(access, "effective_level", lambda user, pub: "read")
    monkeypatch.setattr(artifacts_reader, "main_origin", lambda: "https://agnes.example.com")
    monkeypatch.setattr("app.auth.access.can_access", lambda *a, **k: True)
    monkeypatch.setattr("app.roles.role_enabled", lambda role: False)

    tag = artifacts_reader._menu_tail(_granted_reader_ctx(), _chat_request(started=False)).decode()
    assert "data-discuss" in tag


# ---------------------------------------------------------------------------
# ask-helper.js — the selection helper the companion page's frame carries
# ---------------------------------------------------------------------------


def _function_body(js: str, name: str) -> str:
    """The source of ``function <name>(...) { ... }`` (brace-balanced)."""
    start = js.index(f"function {name}(")
    depth = 0
    for i in range(start, len(js)):
        if js[i] == "{":
            depth += 1
        elif js[i] == "}":
            depth -= 1
            if depth == 0:
                return js[start : i + 1]
    raise AssertionError(f"unterminated function {name}")


def test_ask_helper_posts_only_to_its_data_origin():
    js = _code(STATIC / "ask-helper.js")
    assert 'getAttribute("data-origin")' in js
    assert "parent.postMessage(message, ORIGIN)" in js
    assert 'postMessage(message, "*")' not in js
    assert "if (!ORIGIN) { return; }" in js


def test_ask_helper_never_reads_a_credential_or_parses_markup():
    js = _code(STATIC / "ask-helper.js")
    for forbidden in (
        "document.cookie",
        "localStorage",
        "sessionStorage",
        "fetch(",
        "XMLHttpRequest",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
    ):
        assert forbidden not in js, f"ask-helper.js must not touch {forbidden}"


# Mode gating (Off posts nothing; a click posts only in Pick, a drag only in
# Region; an unknown mode is Off; the overlay exists only in Region) and the
# blank/tainted image errors are behaviour tests under node —
# tests/test_ask_helper_behaviour_js.py.


def test_ask_helper_bounds_every_field_it_posts():
    js = _code(STATIC / "ask-helper.js")
    assert "var MAX_EXACT = 2000;" in js
    assert "var CTX = 64;" in js
    assert "var MAX_PICK_TEXT = 2000;" in js
    assert "var MAX_REGION_TEXT = 4000;" in js
    assert "var MAX_QUERY = 64;" in js
    assert "var MAX_KEYS = 20;" in js
    assert "var MAX_KEY = 200;" in js
    assert "var MAX_QUERIES = 10;" in js
    assert "var MAX_SECTION = 200;" in js
    assert 'post({ type: "ask-select", exact: exact, prefix: prefix, suffix: suffix });' in js
    assert "post(pickMessage({" in js
    assert "post(regionMessage({" in js
    assert 'post({ type: "ask-ready" });' in js
    assert 'post({ type: "ask-capture-start", id: id });' in js
    # Nothing else goes out: ready, the capture announcement, and the three
    # selection kinds — every one of the latter through a capping builder.
    assert js.count("post(") == 5 + 1  # the five sends + the function itself
    assert "ask-error" not in js and "spike" not in js


def test_ask_helper_reads_canvas_pixels_only_and_never_rasterises_markup():
    js = _code(STATIC / "ask-helper.js")
    for forbidden in (
        "XMLSerializer",
        "cloneNode(true)",
        "new Image(",
        "createObjectURL",
        "foreignObject",
        "image/svg",
        "fetch(",
        "XMLHttpRequest",
    ):
        assert forbidden not in js, forbidden
    assert 'toDataURL("image/png")' in js
    assert '{ error: "svg_not_captured" }' in js
    assert "position:fixed;inset:0;z-index:2147483647;cursor:crosshair" in js
    assert 'if (e.key === "Escape" && dragFrom) { cancelDrag(); }' in js


def test_ask_helper_shares_the_flatten_logic_with_review_helper():
    """The quote is a slice of the same flattened text the review helper
    builds, so the server's anchor check (``exact in text_of_html``) sees the
    same string from both. The two copies must not drift."""
    ask = _code(STATIC / "ask-helper.js")
    review = _code(STATIC / "review-helper.js")
    for name in ("flatten", "offsetOf", "locateLoose", "post"):
        assert _function_body(ask, name) == _function_body(review, name), name


def test_ask_helper_script_tag_escapes_the_origin():
    tag = pages.ask_helper_script_tag('https://agnes.example.com"><script>')
    assert tag == (
        '<script src="/_static/ask-helper.js" data-origin="https://agnes.example.com&quot;&gt;&lt;script&gt;"></script>'
    )
    assert pages.ask_helper_script_tag("") == '<script src="/_static/ask-helper.js" data-origin=""></script>'


def test_reader_menu_tag_carries_the_instance_brand():
    """Devin review on #3022: the chat row and the AI hand-off text used to
    say "Agnes" on a branded instance. The tag now carries the short brand
    (escaped, omitted when empty) and the script reads it for both."""
    tag = pages.reader_menu_script_tag("sharE1", brand='Acme "Data"')
    assert 'data-brand="Acme &quot;Data&quot;"' in tag
    assert "data-brand" not in pages.reader_menu_script_tag("sharE1")
    js = _code(STATIC / "reader-menu.js")
    assert 'script.getAttribute("data-brand")' in js
    assert '" artifact. Read "' in js and 'brand + " artifact' in js
    assert '"Ask " + brand' in js
    assert '"Open in " + brand + " chat"' in js


def test_menu_focus_loop_skips_controls_that_are_not_rendered():
    """Devin review on #3022: a control kept in the DOM with ``hidden``
    (Refresh data, the copy fallbacks) must not be a Tab-loop stop, and
    Shift-Tab from the panel itself (where focus starts) must wrap."""
    js = _code(STATIC / "reader-menu.js")
    focusable = js[js.index("function focusable()") :]
    focusable = focusable[: focusable.index("function setOpen")]
    assert "getClientRects().length > 0" in focusable
    assert "document.activeElement === panel" in js


def test_menu_live_data_line_keeps_the_exact_refresh_time():
    """Devin review on #3022: ``stale_seconds`` is as of the last manifest,
    so the status line also shows the exact ``refreshed_at``."""
    js = _code(STATIC / "reader-menu.js")
    assert "info.oldest_refreshed_at || info.refreshed_at" in js
    # ...the refresh time of the stalest query, so it never contradicts the
    # age beside it when several queries refreshed at different times.
    helper = _code(STATIC / "agnes-artifact.js")
    assert "oldest_refreshed_at: stalest" in helper
    assert "stalest = q.refreshed_at || null;" in helper
