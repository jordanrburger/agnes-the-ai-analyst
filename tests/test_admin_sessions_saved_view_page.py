"""Saved views on /admin/sessions — stage 4 of #2649, second half.

The server side is pinned in `tests/db_pg/test_admin_sessions_saved_views.py`
(it needs Postgres). These pin the PAGE, and specifically the two ways a
saved-view feature goes quietly wrong:

- **A filter the view carries that the page never sends.** `rating` was in
  the saved key list and in `applyView`, and `buildBase` did not send it —
  so applying a view named "the bad ones" showed every session. Nothing was
  broken enough to notice; the name just stopped being true.
- **A filter the view does NOT carry, inherited from whatever was open.** A
  view holding only `outcome` used to keep the previous window, anchor and
  sort, so the same view showed different rows to different people.

Both are invisible in a screenshot, which is why they are asserted here
rather than left to review.
"""

from __future__ import annotations

import inspect
import re

from app.api.admin_sessions import _SAVED_VIEW_ENUMS, SAVED_VIEW_KEYS, SESSION_SORT_KEYS
from tests.test_admin_sessions_cost_and_source import _auth


def _page(seeded_app) -> str:
    return seeded_app["client"].get("/admin/sessions", headers=_auth(seeded_app["admin_token"])).text


def _block(text: str, header: str) -> str:
    start = text.index(header)
    return text[start : text.index("\n  }", start)]


def _view_keys(text: str) -> list[str]:
    start = text.index("const VIEW_KEYS")
    return re.findall(r"'([a-z_]+)'", text[start : text.index("];", start)])


class TestTheControlIsDeclared:
    def test_the_picker_and_its_dialog_exist(self, seeded_app):
        text = _page(seeded_app)
        assert 'id="sx-view"' in text and 'id="sx-view-dlg"' in text

    def test_it_has_its_own_store_rather_than_a_scope_in_the_audit_pages(self, seeded_app):
        """The first cut encoded the page in the stored NAME of a view in
        `user_observability_views`, whose one `UNIQUE (user_id, name)` then
        let an audit view called `sessions:Failed` and a sessions view
        called `Failed` overwrite each other."""
        text = _page(seeded_app)
        assert "/api/admin/sessions/views" in text
        assert "surface=sessions" not in text
        assert "observability/views" not in text

    def test_the_control_starts_hidden(self, seeded_app):
        """Saved views are Postgres-only, and a dropdown that can never be
        filled is worse than no dropdown — the same rule Review and Tag
        follow."""
        text = _page(seeded_app)
        assert 'id="sx-view-cell" hidden' in text


class TestEveryKeyAViewCarriesIsOneThePageSends:
    def test_the_page_and_the_api_agree_on_the_key_list(self, seeded_app):
        """A key the API stores and the page ignores is a view that applies
        cleanly and filters nothing."""
        assert _view_keys(_page(seeded_app)) == list(SAVED_VIEW_KEYS)

    def test_every_saved_key_reaches_a_request(self, seeded_app):
        """The `rating` defect, pinned: in the saved key list, set by
        `applyView`, and absent from the query the page actually sent."""
        text = _page(seeded_app)
        base = _block(text, "function buildBase()")
        table = _block(text, "async function loadTable(")
        # `window` travels as `since_minutes`; the rest carry their own name.
        assert "p.set('since_minutes', state.window)" in base
        for key in _view_keys(text):
            if key == "window":
                continue
            sent = f"p.set('{key}'" in base or f"p.set('{key}'" in table
            assert sent, f"a saved view may carry `{key}`, but no request ever sends it"

    def test_every_saved_key_survives_a_reload(self, seeded_app):
        """A view applies by writing the URL; a key `writeUrl` drops is lost
        the moment anybody reloads or shares the link."""
        text = _page(seeded_app)
        write = _block(text, "function writeUrl()")
        read = _block(text, "function readUrl()")
        for key in _view_keys(text):
            assert f"state.{key}" in write, f"`{key}` is never written to the URL"
            assert f"{key}:" in read or f"'{key}'" in read, f"`{key}` is never read back"


class TestApplyingAViewLandsOnExactlyWhatWasSaved:
    def test_a_key_the_view_omits_goes_to_its_default(self, seeded_app):
        """Not to whatever the operator had open. A view carrying only
        `outcome` must apply the DEFAULT window, anchor and sort."""
        text = _page(seeded_app)
        body = _block(text, "function applyView(id)")
        assert "VIEW_KEYS.forEach(k => { state[k] = (k in q) ? q[k] : VIEW_DEFAULTS[k]; });" in body

    def test_the_defaults_match_the_ones_a_fresh_page_uses(self, seeded_app):
        """A second set of defaults that drifts from `readUrl`'s is how a
        view applies a window nobody chose."""
        text = _page(seeded_app)
        defaults = _block(text, "const VIEW_DEFAULTS = {")
        assert "window: 10080" in defaults
        assert "anchor: 'uploaded'" in defaults
        assert "sort: 'started_at:desc'" in defaults
        read = _block(text, "function readUrl()")
        assert "parseInt(p.get('window'), 10) || 10080" in read
        assert "p.get('anchor') === 'started' ? 'started' : 'uploaded'" in read
        assert "p.get('sort') || 'started_at:desc'" in read

    def test_applying_a_view_repaints_every_control(self, seeded_app):
        """The paired ds-dropdowns would otherwise show the previous filters
        beside rows selected by the new ones."""
        text = _page(seeded_app)
        body = _block(text, "function applyView(id)")
        for sel in ("winSel", "fUser", "fModel", "fSource", "fOutcome", "fReview", "fTag", "fRating"):
            assert f"setSelect({sel}" in body, f"{sel} must be repainted when a view is applied"

    def test_touching_a_filter_stops_the_picker_claiming_a_view(self, seeded_app):
        """Otherwise the control names a saved view beside results that are
        no longer that view — the same contradiction `setSelect` exists to
        prevent elsewhere on this page."""
        text = _page(seeded_app)
        assert "function dropViewSelection()" in text
        start = text.index("function dropViewSelection()")
        wiring = text[start : start + 700]
        for sel in ("winSel", "fUser", "fModel", "fSource", "fOutcome", "fReview", "fTag", "fRating", "fErr"):
            assert sel in wiring, f"changing {sel} must drop the picker's claim"
        assert "fQ.addEventListener('input', dropViewSelection)" in wiring
        assert "th[data-sort]" in wiring, "sorting changes the view too"

    def test_a_view_does_not_store_the_page_offset(self, seeded_app):
        """A view that opens on page 3 of a list nobody has seen page 1 of."""
        assert "offset" not in _view_keys(_page(seeded_app))


class TestAFailedSaveSaysWhyItFailed:
    def test_the_dialog_shows_the_servers_own_reason(self, seeded_app):
        """"The name may already be taken" was wrong on its face — a
        repeated name REPLACES the view — and it hid the one detail worth
        acting on, such as being at the per-user cap."""
        text = _page(seeded_app)
        assert "async function viewError(resp, fallback)" in text
        save = _block(text, "async function saveView()")
        assert "await viewError(resp" in save
        assert "name may already be taken" not in text

    def test_a_delete_failure_says_its_own_reason_too(self, seeded_app):
        text = _page(seeded_app)
        assert "await viewError(resp" in _block(text, "async function deleteView()")


class TestTheStoredVocabularyMatchesTheFilterItFeeds:
    """A third way this goes quietly wrong: a view storing a value `/list`
    will not accept. The stored value reaches the list request unchanged,
    `/list` answers 422, and every loader on the page swallows it — so the
    page sits on "Loading…" with nothing saying why."""

    def test_each_enum_matches_the_list_endpoints_own_pattern(self):
        import re

        from app.api.admin_sessions import list_sessions

        params = inspect.signature(list_sessions).parameters

        def _pattern(query) -> str | None:
            # FastAPI keeps a Query's `pattern=` in its pydantic metadata
            # rather than as an attribute of its own.
            for meta in getattr(query, "metadata", None) or []:
                found = getattr(meta, "pattern", None)
                if found:
                    return found
            return None

        for key, allowed in _SAVED_VIEW_ENUMS.items():
            pattern = _pattern(params[key].default)
            assert pattern, f"/list no longer constrains `{key}` — the saved-view enum is now a guess"
            for value in allowed:
                assert re.fullmatch(pattern, value), f"/list would refuse a saved `{key}={value}`"

    def test_the_sort_columns_come_from_the_repository_that_sorts(self):
        """Both backends must offer the same sortable columns, or a saved
        sort means one thing on Postgres and another on DuckDB."""
        from src.repositories.usage import UsageRepository

        assert set(SESSION_SORT_KEYS) == set(UsageRepository._SESSION_SORT_KEYS)


class TestAControlNeverReadsAnyBesideFilteredRows:
    """Review of #2690, twice over. Both selects could end up stating
    something other than the filter actually in force — the window because
    its option list is static, the facet selects because they are rebuilt
    from a vocabulary that may not contain the applied value. In both cases
    `sel.value = <absent>` silently becomes `''` and the control reads "Any"
    beside rows that are still filtered."""

    def test_a_window_outside_the_selector_is_added_as_an_option(self, seeded_app):
        """A saved view created through the API, or a hand-edited link, can
        carry a window the five-option selector does not offer."""
        text = _page(seeded_app)
        assert "function ensureWindowOption(minutes)" in text
        body = _block(text, "function ensureWindowOption(minutes)")
        assert "winSel.appendChild(o)" in body
        # And both paths that paint the window from state go through it.
        assert text.count("ensureWindowOption(state.window)") == 2

    def test_the_custom_window_label_is_exact_not_bucketed(self, seeded_app):
        """`winLabel` buckets — anything up to 10080 reads "last 7d" — which
        is right for prose and wrong for a control naming its own value."""
        text = _page(seeded_app)
        body = _block(text, "function exactWindowLabel(minutes)")
        assert "m / 1440" in body and "m / 60" in body

    def test_an_applied_facet_value_survives_a_vocabulary_that_omits_it(self, seeded_app):
        """The facets load after the filters are painted, and a saved view can
        name a user with no sessions in the window."""
        text = _page(seeded_app)
        body = _block(text, "function fillSelect(sel, items, current, labels)")
        assert "sel.appendChild(o)" in body
        assert "![...sel.options].some(o => o.value === current)" in body
        assert body.index("![...sel.options].some") < body.index("sel.value = current;"), (
            "the missing option has to be added BEFORE the value is applied"
        )

    def test_the_declaration_order_still_holds(self, seeded_app):
        """`ensureWindowOption` closes over `winSel`; a call placed above that
        `const` throws before the page renders anything."""
        text = _page(seeded_app)
        assert text.index("const winSel") < text.index("ensureWindowOption(state.window)")

