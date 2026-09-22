"""`agnes admin sessions annotate` — the CLI half of stage 4 (#2649).

The property worth pinning is the one that is easy to get wrong in a CLI:
a flag the operator did not pass must not be sent as "clear this". Rating a
session from the terminal has to leave somebody else's tags alone, and an
explicit empty string has to mean something different from silence.
"""

from __future__ import annotations

import json

from typer.testing import CliRunner

runner = CliRunner()


class _Resp:
    status_code = 200

    def __init__(self, payload: dict):
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def _run(monkeypatch, args: list[str], payload: dict | None = None):
    from cli.commands.admin_sessions import sessions_app

    seen: dict = {}

    def _fake_put(path, **kwargs):
        seen["method"] = "PUT"
        seen["path"] = path
        seen["json"] = kwargs.get("json")
        return _Resp(payload or {"session_file": "d/s.jsonl", "tags": [], "updated_by_email": "a@x"})

    def _fake_delete(path, **kwargs):
        seen["method"] = "DELETE"
        seen["path"] = path
        return _Resp({"deleted": True})

    monkeypatch.setattr("cli.commands.admin_sessions.api_put", _fake_put)
    monkeypatch.setattr("cli.commands.admin_sessions.api_delete", _fake_delete)
    result = runner.invoke(sessions_app, args)
    return result, seen


class TestOnlyWhatWasAskedForIsSent:
    def test_a_rating_alone_sends_only_the_rating(self, monkeypatch):
        result, seen = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--rating", "bad"])
        assert result.exit_code == 0, result.output
        assert seen["json"] == {"rating": "bad"}, "tags and note must not be touched"

    def test_an_empty_string_clears_where_silence_leaves_alone(self, monkeypatch):
        _, seen = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--note", ""])
        assert seen["json"] == {"note": None}

    def test_tags_are_repeatable(self, monkeypatch):
        _, seen = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--tag", "billing", "--tag", "urgent"])
        assert seen["json"] == {"tags": ["billing", "urgent"]}

    def test_nothing_to_set_is_refused_rather_than_stamped(self, monkeypatch):
        result, seen = _run(monkeypatch, ["annotate", "a@x", "s.jsonl"])
        assert result.exit_code == 2
        assert "Nothing to set" in result.output
        assert not seen

    def test_remove_deletes_rather_than_clearing_every_field(self, monkeypatch):
        result, seen = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--remove"])
        assert seen["method"] == "DELETE"
        assert "removed" in result.output.lower()

    def test_the_path_segments_are_encoded(self, monkeypatch):
        """An e-mail in a path segment must arrive as one segment."""
        _, seen = _run(monkeypatch, ["annotate", "a+b@x.com", "chat-1.jsonl", "--rating", "good"])
        assert seen["path"] == "/api/admin/sessions/a%2Bb%40x.com/chat-1.jsonl/annotation"


class TestTheOutputCarriesTheSignature:
    def test_who_and_when_are_printed(self, monkeypatch):
        payload = {
            "session_file": "d/s.jsonl",
            "tags": ["billing"],
            "review_state": "reviewed",
            "rating": "good",
            "note": "looked fine",
            "updated_by_email": "admin@example.com",
            "updated_at": "2026-09-21T10:00:00+00:00",
        }
        result, _ = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--rating", "good"], payload)
        assert "admin@example.com" in result.output
        assert "2026-09-21" in result.output
        assert "billing" in result.output

    def test_json_mode_hands_back_the_payload(self, monkeypatch):
        payload = {"session_file": "d/s.jsonl", "tags": ["x"], "rating": "bad"}
        result, _ = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--rating", "bad", "--json"], payload)
        assert json.loads(result.stdout)["rating"] == "bad"

    def test_json_mode_answers_a_removal_too(self, monkeypatch):
        """Review of #2688 (🟡). `--remove` returned before `--json` was
        consulted, so a caller that asked for a parseable answer got the
        sentence "Annotation removed." and `jq` fell over. A flag the
        command keeps only on some paths is worse than no flag."""
        result, _ = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--remove", "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == {"removed": True, "session_file": "s.jsonl"}

    def test_removal_without_json_still_reads_as_a_sentence(self, monkeypatch):
        result, _ = _run(monkeypatch, ["annotate", "a@x", "s.jsonl", "--remove"])
        assert "removed" in result.output.lower()
        assert not result.stdout.strip().startswith("{")


class TestTheListingFiltersReachTheApi:
    def test_the_queue_filters_travel(self, monkeypatch):
        from cli.commands.admin_sessions import sessions_app

        captured: dict = {}

        def _fake_get(path, params=None, **kwargs):
            captured.update(params or {})
            return _Resp({"rows": [], "total": 0})

        monkeypatch.setattr("cli.commands.admin_sessions.api_get", _fake_get)
        result = runner.invoke(
            sessions_app, ["list", "--review", "needs_review", "--tag", "billing", "--rating", "bad"]
        )
        assert result.exit_code == 0, result.output
        assert captured["review"] == "needs_review"
        assert captured["tag"] == "billing"
        assert captured["rating"] == "bad"


class TestTheSearchTakesTheSameFilters:
    """Review of #2688: the API accepts tag/review/rating on `/search` too,
    and a filter that exists on the listing but not the search sends the
    operator back to the page to do half the job."""

    def test_the_annotation_filters_reach_the_search_endpoint(self, monkeypatch):
        from cli.commands.admin_sessions import sessions_app

        captured: dict = {}

        def _fake_get(path, params=None, **kwargs):
            captured["path"] = path
            captured.update(params or {})
            return _Resp({"rows": [], "search": {"complete": True, "candidates": 0}})

        monkeypatch.setattr("cli.commands.admin_sessions.api_get", _fake_get)
        result = runner.invoke(
            sessions_app, ["search", "revenue", "--tag", "billing", "--review", "reviewed", "--rating", "good"]
        )
        assert result.exit_code == 0, result.output
        assert captured["path"] == "/api/admin/sessions/search"
        assert captured["tag"] == "billing"
        assert captured["review"] == "reviewed"
        assert captured["rating"] == "good"
