"""`agnes admin sessions search` — the CLI half of stage 3's search (#2649).

The command-UX standard wants three things of a find surface, and the
coverage line is the one this feature cannot do without: a bounded search
that prints only its hits is indistinguishable from a complete one, so the
terminal says what it did not read — on a hit and on a miss alike.
"""

from __future__ import annotations

from typer.testing import CliRunner

runner = CliRunner()


class _Resp:
    status_code = 200

    def __init__(self, payload: dict):
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def _run(monkeypatch, payload: dict, args: list[str]):
    from cli.commands.admin_sessions import sessions_app

    captured: dict = {}

    def _fake_get(path, params=None, **kwargs):
        captured["path"] = path
        captured.update(params or {})
        return _Resp(payload)

    monkeypatch.setattr("cli.commands.admin_sessions.api_get", _fake_get)
    result = runner.invoke(sessions_app, args)
    return result, captured


def _payload(rows: list[dict], **search) -> dict:
    base = {
        "q": "revenue",
        "candidates": 3,
        "considered": 3,
        "scanned": 3,
        "scanned_bytes": 100,
        "unreadable": 0,
        "unsearched": 0,
        "matched": len(rows),
        "complete": True,
        "stopped": [],
    }
    base.update(search)
    return {"rows": rows, "search": base, "outcomes": {"available": False}, "limit": 50}


def _row(**kw) -> dict:
    row = {
        "started_at": "2026-09-20T10:00:00+00:00",
        "username": "alice@example.com",
        "session_file": "dir/abc.jsonl",
        "match": "transcript",
        "snippet": "reconcile Q3 revenue against the warehouse",
    }
    row.update(kw)
    return row


class TestTheTermIsPositionalAndTheFiltersTravel:
    def test_the_search_term_is_a_positional_argument(self, monkeypatch):
        result, captured = _run(monkeypatch, _payload([_row()]), ["search", "revenue"])
        assert result.exit_code == 0, result.output
        assert captured["path"] == "/api/admin/sessions/search"
        assert captured["q"] == "revenue"

    def test_the_listing_filters_narrow_the_search_too(self, monkeypatch):
        _, captured = _run(
            monkeypatch,
            _payload([]),
            ["search", "revenue", "--user", "alice@example.com", "--source", "cli", "--errors"],
        )
        assert captured["username"] == "alice@example.com"
        assert captured["source"] == "cli"
        assert captured["only_errors"] == "true"


class TestEveryAnswerSaysWhatItRead:
    def test_a_complete_search_says_so(self, monkeypatch):
        result, _ = _run(monkeypatch, _payload([_row()]), ["search", "revenue"])
        assert "Searched every session in this window (3)." in result.output

    def test_a_partial_search_names_what_it_skipped(self, monkeypatch):
        payload = _payload([_row()], complete=False, unsearched=97, candidates=100, stopped=["candidate_cap"], scanned=3)
        result, _ = _run(monkeypatch, payload, ["search", "revenue"])
        assert "Partial:" in result.output
        assert "97 of 100 session(s) NOT searched" in result.output
        assert "too many sessions in this window" in result.output

    def test_unreadable_transcripts_are_named_too(self, monkeypatch):
        payload = _payload([_row()], complete=False, unreadable=4)
        result, _ = _run(monkeypatch, payload, ["search", "revenue"])
        assert "4 transcript(s) could not be read" in result.output

    def test_a_miss_still_reports_its_coverage_and_the_next_step(self, monkeypatch):
        """"Not found" has to hint the next step — and a miss over a partly
        read window is the case where that matters most."""
        payload = _payload([], complete=False, unsearched=50, candidates=60, stopped=["deadline"])
        result, _ = _run(monkeypatch, payload, ["search", "ghost"])
        assert "No session in this window mentions 'ghost'." in result.output
        assert "Partial:" in result.output
        assert "--since" in result.output


class TestTheRowSaysWhereItMatched:
    def test_each_row_carries_its_match_kind(self, monkeypatch):
        rows = [
            _row(match="transcript"),
            _row(match="summary", snippet="Quarterly revenue pull", session_file="dir/def.jsonl"),
            _row(match="name", snippet=None, session_file="dir/revenue-run.jsonl"),
        ]
        result, _ = _run(monkeypatch, _payload(rows), ["search", "revenue"])
        assert "transcript" in result.output
        assert "summary" in result.output
        # The header names the column, so the id kind must be visible as a value.
        assert "Match" in result.output

    def test_json_mode_hands_back_the_whole_payload(self, monkeypatch):
        """stdout stays parseable: the `[scope]` note goes to stderr, which
        Click's test runner merges into `output` but a shell pipeline does
        not."""
        import json

        result, _ = _run(monkeypatch, _payload([_row()]), ["search", "revenue", "--json"])
        parsed = json.loads(result.stdout)
        assert parsed["search"]["complete"] is True
        assert parsed["rows"][0]["match"] == "transcript"


class TestTheOriginIsStatedNotAssumed:
    """Review of #2686: the command-UX standard asks a find surface to label
    where its results came from. This one has a single scope — other users'
    transcripts exist only on the server — so there is no `--scope` to
    choose with, but "always server" is a fact the output should carry
    rather than one the reader has to know."""

    def test_the_scope_note_names_the_server(self, monkeypatch):
        result, _ = _run(monkeypatch, _payload([_row()]), ["search", "revenue"])
        assert "[scope] server" in result.output

    def test_the_note_stays_off_stdout(self, monkeypatch):
        """A `--json` consumer pipes stdout; prose belongs on stderr."""
        result, _ = _run(monkeypatch, _payload([_row()]), ["search", "revenue", "--json"])
        assert "[scope]" not in result.stdout
        assert "[scope] server" in result.stderr

    def test_there_is_no_scope_flag_to_get_wrong(self, monkeypatch):
        """Never a new boolean scope flag, and no `--scope` where there is
        only one place to look — an empty `--scope local` would be a search
        result rather than an error."""
        import click
        import typer

        from cli.commands.admin_sessions import sessions_app

        # The OPTION list, not the help prose — the docstring names `--scope`
        # precisely to explain why the flag is absent.
        group = typer.main.get_command(sessions_app)
        cmd = group.commands["search"]  # type: ignore[attr-defined]
        flags = {opt for p_ in cmd.params if isinstance(p_, click.Option) for opt in p_.opts}
        assert not flags & {"--scope", "--local", "--remote"}, flags
