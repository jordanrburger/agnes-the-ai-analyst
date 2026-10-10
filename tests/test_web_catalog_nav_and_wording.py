"""The Catalog's card wording follows the data, not the key name (#1206).

After the auto-membership reshape, `in_stack` on a catalog entry
means "a local copy exists", not "in the caller's stack". The key name still
says the old thing, so the card macro read it the old way and offered "Add to
stack" on a package listed under My Stack. The projection now states the
semantics (`in_stack_is_local`) and the macro reads the flag.

A wording defect with no server behaviour to assert, so these are template-
level checks: the macro rendered against each entry shape.
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from app.web import vocabulary

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "app" / "web" / "templates"


# ── #1206: the wording follows the flag, not the key name ───────────────────


def _render_card(**entry):
    """Render the legacy `card` macro against one entry dict.

    The macro is loaded from disk with its real filename, so this exercises the
    shipped template rather than a copy.
    """
    # FileSystemLoader rooted at the real templates dir — the macro imports
    # siblings (`macros/_trustmark.html`), so a standalone loader cannot render
    # it, and stubbing those imports would be testing a copy.
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)
    # The macro reads the shared words (app/web/vocabulary). Same one-call
    # completion the stack-card macro tests use — still no FastAPI here.
    vocabulary.install(env)
    tpl = env.from_string('{% from "macros/_stack_card.html" import card %}{{ card(entry) }}')
    base = {"id": "pkg1", "name": "Sales", "description": "d", "drilldown_url": "/x"}
    base.update(entry)
    return tpl.render(entry=base)


def test_downloaded_package_says_downloaded():
    """The reported contradiction: a package under My Stack whose own button
    invited you to add it to your stack."""
    html = _render_card(in_stack=True, in_stack_is_local=True)
    assert "Downloaded" in html
    assert "Remove local copy" in html
    assert "In stack" not in html
    assert "Add to stack" not in html


def test_not_downloaded_package_offers_the_download():
    """"Download locally" named the mechanism (`agnes pull` fetching parquets);
    the vocabulary pass replaced it with the outcome. Both projections now say
    the same thing here, which is fine — this card's job was always to
    distinguish the local-copy question from the access one, and that is
    exactly what the phrase says."""
    html = _render_card(in_stack=False, in_stack_is_local=True)
    assert vocabulary.KEEP_LOCAL in html
    assert "Add to stack" not in html


def test_required_package_says_downloaded_automatic():
    html = _render_card(in_stack=True, in_stack_is_local=True, requirement="required")
    assert "Downloaded (automatic)" in html


def test_projections_without_the_flag_keep_the_old_wording():
    """The flag is opt-in so a consumer that never re-pointed `in_stack` — it
    still means stack membership there — is untouched by this change."""
    html = _render_card(in_stack=True)
    assert vocabulary.HAS in html
    assert "Downloaded" not in html

    html = _render_card(in_stack=False)
    assert vocabulary.ADD in html
    assert "Download locally" not in html


# ---------------------------------------------------------------------------
# What a REMOVAL means also follows the flag, not just what the button says
# ---------------------------------------------------------------------------


def test_the_macro_hands_the_flag_to_the_js():
    """The template alone cannot carry this — the click handler needs it too.

    `_applyStackChange` has to know whether removing means "drop the local
    copy" (stays in the stack) or "leave the stack". Without the flag in the
    DOM it can only implement one of the two.
    """
    macro = (TEMPLATES / "macros" / "_stack_card.html").read_text(encoding="utf-8")
    assert "data-in-stack-is-local=" in macro, (
        "the card must expose `in_stack_is_local` as a data attribute — the JS decides what a removal means from it"
    )
