"""`GET /api/admin/sessions/search` — stage 3 of #2649, second half.

The sessions browser could filter by who, when and how it went, never by
what a session was ABOUT: its `q` matched ids and filenames nobody knows by
heart. This endpoint reads the transcripts on demand — never an index, so no
conversation text is copied into app-state — for the sessions the operator
has already narrowed to.

What these tests pin, beyond "it finds things":

- **A partial answer says so.** Both caps (too many candidate sessions, too
  much text to read) leave part of the window unread, and the marker names
  which bit. "Searched 40 of 900 and found nothing" and "searched everything
  and found nothing" are different answers.
- **Every row says where it matched** — id, the analysis pipeline's own
  summary, or the transcript — because a hit in a filename and a hit in what
  someone actually asked are not the same evidence.
- **The path a row names is not a path a caller chose.** `session_file` is
  stored data, but it reaches the filesystem, so it stays inside the session
  root or it is not read at all.
"""

from __future__ import annotations

import json

import pytest

from tests.test_admin_sessions_cost_and_source import _auth, _seed_session


def _transcript(path, lines: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n")


def _user_line(text: str) -> dict:
    return {"type": "user", "message": {"role": "user", "content": text}}


@pytest.fixture
def searchable(seeded_app, tmp_path, monkeypatch):
    """Three sessions with transcripts on disk, one with nothing to find."""
    from src.db import get_system_db

    root = tmp_path / "user_sessions"
    monkeypatch.setenv("SESSION_DATA_DIR", str(root))
    conn = get_system_db()
    for name, text in (
        ("revenue", "can you reconcile Q3 revenue against the warehouse?"),
        ("latency", "why is the dashboard so slow to load?"),
        ("empty", "hello there"),
    ):
        _seed_session(conn, f"dir-a/{name}.jsonl")
        _transcript(root / "dir-a" / f"{name}.jsonl", [_user_line(text)])
    return seeded_app


def _search(app, q: str, **params) -> dict:
    resp = app["client"].get(
        "/api/admin/sessions/search",
        headers=_auth(app["admin_token"]),
        params={"q": q, "since_minutes": 60, **params},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestItFindsSessionsByWhatTheyWereAbout:
    def test_a_word_from_the_conversation_finds_the_session(self, searchable):
        d = _search(searchable, "reconcile")
        assert [r["session_file"] for r in d["rows"]] == ["dir-a/revenue.jsonl"]

    def test_the_row_carries_the_line_it_matched(self, searchable):
        row = _search(searchable, "warehouse")["rows"][0]
        assert row["match"] == "transcript"
        assert "warehouse" in row["snippet"]
        assert row["match_role"] == "user"

    def test_a_match_on_the_id_needs_no_reading(self, searchable):
        d = _search(searchable, "latency")
        assert [r["match"] for r in d["rows"]] == ["name"]
        # Two transcripts were still read — the other two sessions might have
        # said "latency" in their text, and not reading them would have been
        # a silent miss rather than a cheap answer.
        assert d["search"]["scanned"] == 2

    def test_no_match_is_reported_as_a_complete_answer(self, searchable):
        d = _search(searchable, "kubernetes")
        assert d["rows"] == []
        assert d["search"]["complete"] is True
        assert d["search"]["stopped"] == []
        assert d["search"]["scanned"] == 3

    def test_the_rows_keep_the_listings_own_shape(self, searchable):
        """The page renders these with the same code as `/list`."""
        row = _search(searchable, "reconcile")["rows"][0]
        for key in ("session_file", "session_dir", "username", "total_tokens", "cost_usd", "cost_basis"):
            assert key in row, key

    def test_the_result_keeps_the_listings_own_order(self, searchable):
        """Ordering by HOW a row matched would make the result unreadable
        beside the same rows in the table."""
        # "he" is in all three transcripts ("the warehouse", "the dashboard",
        # "hello there") but in none of the filenames, so the three rows come
        # back from different stages of the classifier.
        from src.db import get_system_db

        _seed_session(get_system_db(), "dir-a/here-by-name.jsonl")
        listed = searchable["client"].get(
            "/api/admin/sessions/list",
            headers=_auth(searchable["admin_token"]),
            params={"since_minutes": 60, "limit": 100},
        ).json()["rows"]
        order = [r["session_file"] for r in listed]

        files = [r["session_file"] for r in _search(searchable, "he")["rows"]]
        assert len(files) == 4
        assert files == [f for f in order if f in set(files)]


class TestTheFiltersStillGovernTheSearch:
    def test_a_filter_narrows_what_is_searched(self, searchable, tmp_path):
        from src.db import get_system_db

        conn = get_system_db()
        _seed_session(conn, "dir-b/other.jsonl", username="bob@example.com")
        _transcript(
            tmp_path / "user_sessions" / "dir-b" / "other.jsonl",
            [_user_line("reconcile revenue too")],
        )
        d = _search(searchable, "reconcile", username="bob@example.com")
        assert [r["session_file"] for r in d["rows"]] == ["dir-b/other.jsonl"]
        assert d["search"]["candidates"] == 1

    def test_the_listings_own_q_is_not_applied(self, searchable):
        """`/list?q=` is an id/filename predicate in SQL. Applying it here
        would drop every row whose match is in its transcript — the rows this
        endpoint exists to find."""
        d = _search(searchable, "warehouse", q2="ignored")
        assert [r["session_file"] for r in d["rows"]] == ["dir-a/revenue.jsonl"]

    def test_a_two_character_query_is_the_floor(self, searchable):
        resp = searchable["client"].get(
            "/api/admin/sessions/search",
            headers=_auth(searchable["admin_token"]),
            params={"q": "x", "since_minutes": 60},
        )
        assert resp.status_code == 422


class TestAPartialAnswerSaysSo:
    def test_the_candidate_cap_is_named(self, searchable, monkeypatch):
        import app.api.admin_sessions as mod

        monkeypatch.setattr(mod, "_SEARCH_CANDIDATE_CAP", 1)
        d = _search(searchable, "reconcile")
        assert d["search"]["considered"] == 1
        assert d["search"]["candidates"] == 3
        assert d["search"]["complete"] is False
        assert d["search"]["stopped"] == ["candidate_cap"]

    def test_a_scan_budget_that_bites_is_named(self, searchable, monkeypatch):
        import app.api.admin_sessions as mod
        from src.session_search import SearchLimits, scan

        monkeypatch.setattr(mod, "scan_transcripts", lambda items, q: scan(items, q, SearchLimits(max_files=1)))
        d = _search(searchable, "reconcile")
        assert d["search"]["complete"] is False
        assert d["search"]["stopped"] == ["file_cap"]

    def test_an_unreadable_transcript_is_counted_not_hidden(self, searchable, tmp_path):
        from src.db import get_system_db

        # Indexed, but its file never arrived.
        _seed_session(get_system_db(), "dir-a/ghost.jsonl")
        d = _search(searchable, "reconcile")
        assert d["search"]["unreadable"] == 1
        assert [r["session_file"] for r in d["rows"]] == ["dir-a/revenue.jsonl"]
        # A file that would not open is an unanswered question, not an empty
        # one — so the answer as a whole is not complete, even though no cap
        # bit and there is no cap to name.
        assert d["search"]["complete"] is False
        assert d["search"]["stopped"] == []

    def test_a_cheap_match_does_not_count_as_unsearched(self, searchable):
        """A row matched by its id already has its answer; counting it as
        unsearched would understate the coverage of every id search."""
        d = _search(searchable, "latency")
        assert d["search"]["unsearched"] == 0
        assert d["search"]["complete"] is True


class TestTheFilesystemStaysContained:
    def test_a_row_naming_an_escaping_path_is_skipped(self, searchable, tmp_path):
        """`session_file` is stored data, not caller input — but it still
        reaches the filesystem, and a row is not a licence to read outside
        the session root."""
        from src.db import get_system_db

        # The needle exists ONLY inside a file outside the session root, and
        # in neither row's name — so a hit here could only come from reading it.
        _transcript(tmp_path / "outside.jsonl", [_user_line("the passphrase is hunter2")])
        _seed_session(get_system_db(), "../outside.jsonl")
        _seed_session(get_system_db(), "dir-a/../../outside.jsonl")

        d = _search(searchable, "passphrase")
        assert d["rows"] == []
        assert d["search"]["scanned"] == 3  # the three legitimate transcripts

    def test_an_unresolvable_row_is_counted_not_dropped(self, searchable):
        """Review of #2686: a legacy basename-only `session_file` entered
        neither the scan nor any counter, so `complete` could certify an
        answer for a session nobody had looked at."""
        from src.db import get_system_db

        _seed_session(get_system_db(), "legacy.jsonl")  # no directory component

        d = _search(searchable, "reconcile")
        assert d["search"]["unreadable"] == 1
        assert d["search"]["complete"] is False
        assert [r["session_file"] for r in d["rows"]] == ["dir-a/revenue.jsonl"]

    def test_a_path_escape_is_counted_the_same_way(self, searchable, tmp_path):
        from src.db import get_system_db

        _seed_session(get_system_db(), "dir-a/../../outside.jsonl")
        assert _search(searchable, "reconcile")["search"]["complete"] is False

    def test_the_resolver_refuses_what_the_root_does_not_contain(self, tmp_path, monkeypatch):
        import app.api.admin_sessions as mod

        monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "root"))
        assert mod._search_path("dir/../../etc/passwd.jsonl") is None
        assert mod._search_path("dir/ok.jsonl") is not None
        assert mod._search_path("no-directory.jsonl") is None
        assert mod._search_path("dir/not-a-transcript.txt") is None


class TestThePageHandlesATermTooShortToSearch:
    """Review of #2686: the debounce fires on the first keystroke and
    `/search` requires two characters, so typing anything began by replacing
    the table with "Could not load these sessions."."""

    def _page(self, seeded_app) -> str:
        return seeded_app["client"].get("/admin/sessions", headers=_auth(seeded_app["admin_token"])).text

    def test_the_page_knows_the_endpoints_minimum(self, seeded_app):
        text = self._page(seeded_app)
        assert "const MIN_SEARCH_CHARS = 2;" in text

    def test_a_short_term_does_not_reach_the_search_endpoint(self, seeded_app):
        text = self._page(seeded_app)
        start = text.index("async function loadTable()")
        body = text[start : text.index("\n  }", start)]
        assert "term.length >= MIN_SEARCH_CHARS" in body
        assert "'search' : 'list'" in body, "the endpoint choice must hang off that check"

    def test_a_short_term_says_what_it_is_matching_instead(self, seeded_app):
        text = self._page(seeded_app)
        assert "Matching session ids and filenames only" in text

    def test_the_endpoint_still_enforces_its_own_minimum(self, seeded_app):
        """The client check is a courtesy; the API stays the boundary."""
        resp = seeded_app["client"].get(
            "/api/admin/sessions/search",
            headers=_auth(seeded_app["admin_token"]),
            params={"q": "x", "since_minutes": 60},
        )
        assert resp.status_code == 422


class TestTheTilesAreNotLabelledAsTheSearch:
    """Review of #2686: `/kpis` is deliberately asked without `q`, but the
    narrative listed the term among its filters — so whole-window totals sat
    under a label claiming they described the matches, contradicting the
    search note directly below them."""

    def test_the_narrative_does_not_list_the_term_as_a_filter(self, seeded_app):
        text = seeded_app["client"].get("/admin/sessions", headers=_auth(seeded_app["admin_token"])).text
        start = text.index("function renderNarrative")
        body = text[start : text.index("\n  }", start)]
        assert "'search: \"'" not in body
        assert "whole window, not the text search" in body


class TestBothCapsAreNamedWhenBothFire:
    """Review of #2686: two independent limits can bite in one request —
    the candidate cap before the scan starts, a scan budget during it — and
    naming only the second attributed ALL of `unsearched` to it. "600 not
    searched because the file budget ran out" hid the 500 the window never
    offered the scanner, and a reader narrowing on that advice fixes the
    wrong cap."""

    def test_the_marker_lists_every_cap_that_fired(self, searchable, monkeypatch):
        import app.api.admin_sessions as mod
        from src.session_search import SearchLimits, scan

        # Both: only one session considered, and the scan stops inside it.
        monkeypatch.setattr(mod, "_SEARCH_CANDIDATE_CAP", 1)
        monkeypatch.setattr(mod, "scan_transcripts", lambda items, q: scan(items, q, SearchLimits(max_files=0)))

        d = _search(searchable, "reconcile")
        assert set(d["search"]["stopped"]) == {"candidate_cap", "file_cap"}
        assert d["search"]["complete"] is False

    def test_one_cap_still_reads_as_one(self, searchable, monkeypatch):
        import app.api.admin_sessions as mod

        monkeypatch.setattr(mod, "_SEARCH_CANDIDATE_CAP", 1)
        assert _search(searchable, "reconcile")["search"]["stopped"] == ["candidate_cap"]

    def test_a_complete_search_names_none(self, searchable):
        assert _search(searchable, "kubernetes")["search"]["stopped"] == []
