"""The annotation editor on /admin/sessions — stage 4 of #2649.

The server side is pinned in `tests/db_pg/test_admin_sessions_annotations.py`
(it needs Postgres). These pin the page: that it degrades where annotations
cannot be read, that clicking the cell edits instead of navigating, and that
the editor sends a PARTIAL write — the property a form naturally gets wrong,
because a form knows every field and is happy to send them all.
"""

from __future__ import annotations

from tests.test_admin_sessions_cost_and_source import _auth


def _page(seeded_app) -> str:
    return seeded_app["client"].get("/admin/sessions", headers=_auth(seeded_app["admin_token"])).text


class TestTheColumnAndFiltersAreDeclared:
    def test_the_review_column_and_its_editor_exist(self, seeded_app):
        text = _page(seeded_app)
        assert "annotationCell" in text
        assert 'id="sx-annot"' in text

    def test_both_filters_start_hidden(self, seeded_app):
        """Annotations are Postgres-only; an always-empty filter is worse
        than no filter, so the controls are absent until the listing says
        they can be served."""
        text = _page(seeded_app)
        assert 'id="sx-review-cell" hidden' in text
        assert 'id="sx-tag-cell" hidden' in text

    def test_the_column_count_follows_both_optional_columns(self, seeded_app):
        """A hard-coded colspan leaves the empty state short by a cell the
        moment either optional column appears."""
        text = _page(seeded_app)
        assert "return 9 + (outcomesAvailable ? 1 : 0) + (annotationsAvailable ? 1 : 0)" in text


class TestTheEditorWritesOnlyWhatChanged:
    def test_the_save_diffs_against_what_it_opened_with(self, seeded_app):
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        # Every field is compared with the value the dialog opened with…
        for field in ("before.tags", "before.note", "before.review_state", "before.rating"):
            assert field in body, f"{field} must be diffed, not sent unconditionally"
        # …and an unchanged form sends nothing at all.
        assert "if (!Object.keys(body).length)" in body

    def test_a_failed_save_keeps_the_dialog_open(self, seeded_app):
        """A dialog that closes on a failed save loses what was typed."""
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        catch = body[body.index("catch (e)") :]
        assert "close()" not in catch
        assert "sx-annot-error" in catch

    def test_a_write_refreshes_the_tag_vocabulary(self, seeded_app):
        """Tagging a session and then not finding the tag in the filter is
        the obvious bug here: the dropdown is built from a separate read."""
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        assert "refreshAll()" in body and "refreshOnFilter()" not in body


class TestClickingTheCellEditsRatherThanNavigates:
    def test_the_row_click_defers_to_the_annotation_button(self, seeded_app):
        text = _page(seeded_app)
        assert "e.target.closest('[data-annot]')" in text
        assert "openAnnotation(r); return;" in text


class TestTheUnsupportedFilterRecoveryCoversBothFamilies:
    def test_a_link_carrying_either_postgres_only_filter_recovers(self, seeded_app):
        """A 501 can come from the verdict filter, the annotation filters, or
        a link carrying both — dropping only one would re-issue the same
        doomed request forever."""
        text = _page(seeded_app)
        start = text.index("function recoverFromUnsupportedOutcome")
        body = text[start : text.index("\n  }", start)]
        assert "state.outcome" in body
        assert "state.review" in body and "state.tag" in body


class TestTheEditorDoesNotRewriteWhatItDidNotEdit:
    def test_the_note_is_diffed_raw_and_sent_trimmed(self, seeded_app):
        """Comparing a trimmed value against the stored one made a note with
        trailing whitespace "changed" on every open, so saving a rating
        rewrote somebody else's note to a trimmed copy of itself."""
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        assert "const note = $('sx-annot-note').value;" in body
        assert "if (note !== (before.note || '')) body.note = note.trim() || null;" in body


class TestTheAnnotationWritesSitBehindTheAppWideCsrfGate:
    """Review of #2688 raised CSRF on the cookie-authenticated PUT/DELETE.
    The gate exists app-wide (`CsrfOriginMiddleware`) and covers exactly
    these methods; this pins that rather than leaving it to inspection."""

    def test_the_middleware_covers_the_annotation_methods(self, seeded_app):
        from app.middleware.csrf_origin import _UNSAFE_METHODS

        assert {"PUT", "DELETE"} <= set(_UNSAFE_METHODS)

    def test_a_cross_origin_cookie_write_is_refused(self, seeded_app):
        client = seeded_app["client"]
        resp = client.put(
            "/api/admin/sessions/d/s.jsonl/annotation",
            json={"rating": "good"},
            headers={
                "Origin": "https://evil.example",
                "Sec-Fetch-Site": "cross-site",
                "Cookie": "access_token=whatever",
            },
        )
        assert resp.status_code == 403, resp.text


class TestTheEditorAssertsTheVersionItOpened:
    """Review of #2688: two reviewers editing the same field. The dialog
    says which version its edit was made against, and shows what is stored
    now rather than overwriting it."""

    def test_the_save_sends_the_version_it_opened_with(self, seeded_app):
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        assert "body.expected_updated_at = before.updated_at" in body

    def test_a_conflict_keeps_both_the_typed_edit_and_the_stored_values(self, seeded_app):
        """Discarding either would be the silent overwrite the check exists
        to prevent."""
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        conflict = body[body.index("resp.status === 409") :]
        # The dialog stays open (no close) and re-bases on what is stored…
        assert "annotDlg.close()" not in conflict.split("if (!resp.ok)")[0]
        assert "annotEditing = { row: row, before: now || {} }" in conflict
        # …and says who moved it.
        assert "Changed by" in conflict

    def test_opening_an_empty_annotation_asserts_that_too(self, seeded_app):
        """Most sessions have none, so without this the commonest case is
        the one that races unchecked."""
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        assert "else body.expect_absent = true;" in body


class TestTheClientDoesNotHideWhatTheOperatorTyped:
    """Review of #2688, twice over: both findings are the page quietly
    dropping or masking something the operator asked for, which is the same
    class of lie the API stopped telling when it started refusing input it
    would otherwise have silently altered."""

    def test_the_tag_input_is_not_truncated_before_it_is_sent(self, seeded_app):
        text = _page(seeded_app)
        start = text.index("function parseTags(text)")
        body = text[start : text.index("\n  }", start)]
        assert "slice(" not in body, "the API refuses over-cap input and says why; the client must let it"

    def test_a_refused_save_shows_the_servers_own_reason(self, seeded_app):
        """"at most 12 tags" is actionable where "could not save" is not."""
        text = _page(seeded_app)
        start = text.index("async function saveAnnotation()")
        body = text[start : text.index("\n  }", start)]
        assert "b && b.detail" in body
        assert "typeof detail === 'string'" in body

    def test_an_applied_tag_outside_the_vocabulary_still_shows(self, seeded_app):
        """`known_tags()` returns the most-used 50. A deep link to a rarer
        tag left the control reading "Any" beside a filtered table — a
        filter nobody can see and nobody can clear."""
        text = _page(seeded_app)
        start = text.index("const tagOptions = ")
        body = text[start : start + 400]
        assert "tagOptions.unshift({ value: state.tag, count: null })" in body

    def test_a_countless_option_renders_without_a_number(self, seeded_app):
        text = _page(seeded_app)
        start = text.index("function fillSelect(sel, items, current, labels)")
        body = text[start : text.index("\n  }", start)]
        assert "it.count == null ? label" in body
