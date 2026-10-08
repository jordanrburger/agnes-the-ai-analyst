"""Named filter sets on the sessions browser — stage 4 of #2649, second half.

The first cut of this stored sessions views inside the audit page's
`user_observability_views`, with the page encoded in the stored NAME. That
table has one `UNIQUE (user_id, name)` namespace, so an audit view somebody
had already called `sessions:Failed` and a sessions view called `Failed`
were the same row and the second save replaced the first — silently, and
unfixably after the fact, because the ambiguity lives in rows that already
exist. Saved views now have their own Postgres-only table.

What is pinned here is what an operator would notice if it broke:

- **A view is the whole filter set, not a patch on what you had open.** A
  view that does not carry `window` applies the DEFAULT window, never the
  one the previous view left behind.
- **Saving a name twice replaces that view**, because two identical names in
  a dropdown are worse than an overwrite — and a replacement is exempt from
  the cap, or a user at the limit could no longer edit what they have.
- **Nothing is stored that the page cannot apply.**
- **Fail clean, never 500** on a DuckDB-backed instance.
"""

from __future__ import annotations

#: The user the `seeded_app_both` fixture mints `admin_token` for.
_ADMIN_ID = "admin1"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _save(client, token, name: str, query: dict | None = None):
    return client.post(
        "/api/admin/sessions/views",
        headers=_h(token),
        json={"name": name, "query": {"window": 1440} if query is None else query},
    )


def _list(client, token):
    resp = client.get("/api/admin/sessions/views", headers=_h(token))
    assert resp.status_code == 200, resp.text
    return resp.json()["views"]


class TestSavingAndListing:
    def test_a_saved_view_comes_back_with_its_filters(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        query = {"window": 10080, "outcome": "failed", "review": "needs_review"}
        saved = _save(c, token, "Failed, needs review", query)
        assert saved.status_code == 200, saved.text
        assert saved.json()["name"] == "Failed, needs review"
        assert saved.json()["query"] == query

        views = _list(c, token)
        assert [v["name"] for v in views] == ["Failed, needs review"]
        assert views[0]["query"] == query

    def test_one_users_views_are_invisible_to_another(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from src.repositories import session_saved_views_repo

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # Same authority, different person: a saved view is a working habit,
        # not an instance-wide definition, so the caller sees only their own.
        session_saved_views_repo().upsert("somebody-else", "Theirs", {"window": 1440}, limit=100)
        _save(c, token, "Mine")
        assert [v["name"] for v in _list(c, token)] == ["Mine"]

    def test_saving_a_name_twice_replaces_that_view(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        first = _save(c, token, "Last week", {"window": 10080})
        second = _save(c, token, "Last week", {"window": 1440})
        assert first.status_code == 200 and second.status_code == 200
        assert first.json()["id"] == second.json()["id"], "the same name is one view"
        views = _list(c, token)
        assert len(views) == 1
        assert views[0]["query"] == {"window": 1440}


class TestWhatMayBeStored:
    def test_a_filter_the_page_cannot_apply_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # The failure this prevents: a view that stores a key nothing reads
        # applies cleanly and shows unfiltered results under a name that
        # promises otherwise.
        resp = _save(c, token, "Bad key", {"window": 1440, "offset": 100})
        assert resp.status_code == 422, resp.text
        assert "offset" in resp.json()["detail"]

    def test_every_annotation_filter_may_be_saved(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # `rating` in particular: it was accepted into storage while the page
        # never sent it on, so applying such a view showed every session.
        resp = _save(c, token, "Bad ones", {"review": "reviewed", "tag": "billing", "rating": "bad"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["query"]["rating"] == "bad"

    def test_a_value_the_listing_would_refuse_is_refused_here(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # Stored unchecked, this value rides into the list request, `/list`
        # answers 422, and every loader on the page swallows it — so one bad
        # view leaves the page on "Loading…" with nothing saying why.
        resp = _save(c, token, "Nonsense", {"outcome": "probably"})
        assert resp.status_code == 422, resp.text
        assert "succeeded" in resp.json()["detail"]

    def test_a_sort_the_query_would_ignore_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # An unknown sort column falls back to `started_at` rather than
        # erroring, so storing one gives a view a name it does not keep.
        assert _save(c, token, "By vibes", {"sort": "vibes:desc"}).status_code == 422
        assert _save(c, token, "Sideways", {"sort": "started_at:sideways"}).status_code == 422
        assert _save(c, token, "Fine", {"sort": "total_tokens:asc"}).status_code == 200

    def test_a_window_outside_the_listings_range_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        assert _save(c, token, "Forever", {"window": 0}).status_code == 422
        assert _save(c, token, "Wordy", {"window": "a week"}).status_code == 422

    def test_a_nameless_view_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        assert _save(c, token, "   ").status_code == 422

    def test_an_overlong_name_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from src.models.session_saved_views import MAX_VIEW_NAME_LENGTH

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = _save(c, token, "x" * (MAX_VIEW_NAME_LENGTH + 1))
        assert resp.status_code == 422
        # The message says what is wrong, because the dialog shows it verbatim.
        assert str(MAX_VIEW_NAME_LENGTH) in resp.json()["detail"]


class TestTheCap:
    def test_the_cap_refuses_a_new_view_and_says_why(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from src.models.session_saved_views import MAX_VIEWS_PER_USER
        from src.repositories import session_saved_views_repo

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        store = session_saved_views_repo()
        user_id = _ADMIN_ID  # the id `admin_token` is minted for
        for i in range(MAX_VIEWS_PER_USER):
            store.upsert(user_id, f"view {i}", {"window": 1440}, limit=MAX_VIEWS_PER_USER)

        refused = _save(c, token, "one too many")
        assert refused.status_code == 409, refused.text
        # Actionable, not "something went wrong": the dialog shows this text.
        assert str(MAX_VIEWS_PER_USER) in refused.json()["detail"]

    def test_a_user_at_the_cap_can_still_edit_the_views_they_have(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from src.models.session_saved_views import MAX_VIEWS_PER_USER
        from src.repositories import session_saved_views_repo

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        store = session_saved_views_repo()
        user_id = _ADMIN_ID  # the id `admin_token` is minted for
        for i in range(MAX_VIEWS_PER_USER):
            store.upsert(user_id, f"view {i}", {"window": 1440}, limit=MAX_VIEWS_PER_USER)

        # A replacement adds nothing, so refusing it would leave a capped user
        # able only to delete.
        again = _save(c, token, "view 0", {"window": 10080})
        assert again.status_code == 200, again.text
        assert again.json()["query"] == {"window": 10080}


class TestDeleting:
    def test_deleting_removes_it_from_the_listing(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        view_id = _save(c, token, "Temporary").json()["id"]
        resp = c.delete(f"/api/admin/sessions/views/{view_id}", headers=_h(token))
        assert resp.status_code == 204, resp.text
        assert _list(c, token) == []

    def test_deleting_a_view_that_is_already_gone_is_success(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # Two operators, one Remove each. The second must not see an error
        # for the outcome they asked for.
        resp = c.delete("/api/admin/sessions/views/does-not-exist", headers=_h(token))
        assert resp.status_code == 204, resp.text

    def test_one_user_cannot_delete_anothers_view(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from src.repositories import session_saved_views_repo

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        store = session_saved_views_repo()
        stranger = store.upsert("somebody-else", "Theirs", {"window": 1440}, limit=100)
        resp = c.delete(f"/api/admin/sessions/views/{stranger['id']}", headers=_h(token))
        assert resp.status_code == 204
        assert [v["name"] for v in store.list_for_user("somebody-else")] == ["Theirs"]


class TestNonAdminsAndOtherBackends:
    def test_an_analyst_cannot_read_or_write_views(self, seeded_app_both):
        c = seeded_app_both["client"]
        token = seeded_app_both.get("analyst_token")
        if not token:
            return
        assert c.get("/api/admin/sessions/views", headers=_h(token)).status_code in (401, 403)
        assert _save(c, token, "Nope").status_code in (401, 403)

    def test_duckdb_refuses_cleanly_rather_than_500ing(self, seeded_app_both):
        if seeded_app_both["backend"] == "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        listed = c.get("/api/admin/sessions/views", headers=_h(token))
        assert listed.status_code == 501, listed.text
        assert listed.json()["error"] == "requires_postgres_backend"
        assert _save(c, token, "Nope").status_code == 501


class TestAViewCannotStoreWhatApplyingItWouldRefuse:
    """Review of #2690. The allowlist checked which KEYS a view may carry and
    then, for some of them, nothing about the value. A view storing a `q`
    longer than `/search` accepts, or a `name` that is not a string, is the
    read-refuses-what-the-write-accepted shape again — clean on save, broken
    on apply, or a 500 on the way in."""

    def test_a_search_term_longer_than_search_accepts_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from src.session_listing import MAX_SEARCH_TERM_LENGTH

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = _save(c, token, "Long", {"q": "x" * (MAX_SEARCH_TERM_LENGTH + 1)})
        assert resp.status_code == 422, resp.text
        assert str(MAX_SEARCH_TERM_LENGTH) in resp.json()["detail"]

    def test_a_search_term_too_short_to_scan_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        assert _save(c, token, "Tiny", {"q": "x"}).status_code == 422

    def test_a_term_at_the_limit_is_accepted(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from src.session_listing import MAX_SEARCH_TERM_LENGTH

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = _save(c, token, "At the limit", {"q": "x" * MAX_SEARCH_TERM_LENGTH})
        assert resp.status_code == 200, resp.text

    def test_a_non_string_name_is_refused_rather_than_500(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # `.strip()` on a truthy non-string raises; every other field here was
        # already type-checked.
        for bad in (123, True, {"a": 1}, ["x"]):
            resp = c.post(
                "/api/admin/sessions/views",
                headers=_h(token),
                json={"name": bad, "query": {"window": 1440}},
            )
            assert resp.status_code == 422, f"name={bad!r}: {resp.status_code} {resp.text}"

    def test_a_non_string_q_is_refused(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        assert _save(c, token, "Numeric", {"q": 42}).status_code == 422


class TestTheCapHoldsUnderConcurrentSaves:
    """Review of #2690. A conditional insert alone is not enough: under READ
    COMMITTED two saves at 99 both see 99 and both commit, leaving 101. I had
    documented that as acceptable; it is cheaper to make it true than to
    explain why it is not."""

    def test_parallel_saves_cannot_push_past_the_cap(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            return
        from concurrent.futures import ThreadPoolExecutor

        from src.models.session_saved_views import MAX_VIEWS_PER_USER
        from src.repositories import session_saved_views_repo
        from src.repositories.session_saved_views_pg import SavedViewLimitReached

        store = session_saved_views_repo()
        user = "cap-race-user"
        for i in range(MAX_VIEWS_PER_USER - 1):
            store.upsert(user, f"seed {i}", {"window": 1440}, limit=MAX_VIEWS_PER_USER)

        def save(n):
            try:
                store.upsert(user, f"racer {n}", {"window": 1440}, limit=MAX_VIEWS_PER_USER)
                return True
            except SavedViewLimitReached:
                return False

        # Two new names, one slot. Exactly one may win.
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, range(2)))

        assert sum(results) == 1, f"both saves took the last slot: {results}"
        assert len(store.list_for_user(user)) == MAX_VIEWS_PER_USER

