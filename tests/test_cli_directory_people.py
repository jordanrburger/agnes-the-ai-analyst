from __future__ import annotations

import json

import pytest

from cli.commands.directory import directory_app
from tests._cli import CliRunner


class Reply:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def _run(monkeypatch, name: str, reply: Reply, args: list[str]):
    monkeypatch.setattr(f"cli.commands.directory.{name}", lambda *a, **k: reply)
    return CliRunner().invoke(directory_app, args)


_CARD = {"email": "ann@example.com", "name": "Ann", "in_directory": True, "unit_path": ["Eng"]}
_UNIT = {
    "unit": "Eng",
    "unit_path": ["Eng"],
    "sub_units": [],
    "member_count": 1,
    "direct_member_count": 0,
    "direct_members": [],
}
_ROWS = {"data": [], "has_more": False, "total": 0}


@pytest.mark.parametrize(
    ("name", "body", "args"),
    [
        ("api_get", _CARD, ["person"]),
        ("api_get", _UNIT, ["unit", "Eng"]),
        ("api_get", {"units": []}, ["units"]),
        ("api_get", _ROWS, ["search"]),
        ("api_get", _ROWS, ["capabilities"]),
        ("api_get", {"data": [], "has_more": False, "next_cursor": None, "total": 0}, ["groups"]),
    ],
)
def test_reads_end_with_the_server_label(monkeypatch, name, body, args):
    result = _run(monkeypatch, name, Reply(200, body), args)
    assert result.exit_code == 0, result.output
    assert result.output.rstrip().endswith("source: server")


def test_json_output_has_no_label(monkeypatch):
    result = _run(monkeypatch, "api_get", Reply(200, _UNIT), ["unit", "Eng", "--json"])
    assert "source: server" not in result.output


def test_a_refusal_prints_the_servers_message(monkeypatch):
    error = {
        "error": "correction_name_from_account",
        "message": "The name of ann@example.com comes from their account.",
    }
    result = _run(
        monkeypatch,
        "api_post",
        Reply(409, {"detail": error}),
        ["correction", "ann@example.com", "--field", "name", "--proposed", "Ann"],
    )
    assert result.exit_code == 1
    assert error["message"] in result.output
    assert error["error"] in result.output
    assert "Error (4" not in result.output


def test_a_read_refusal_prints_the_servers_message(monkeypatch):
    detail = {
        "error": "directory_unit_ambiguous",
        "message": "Several units have that name: A / X; B / X.",
        "paths": [],
    }
    result = _run(monkeypatch, "api_get", Reply(409, {"detail": detail}), ["unit", "X"])
    assert result.exit_code == 1
    assert detail["message"] in result.output


def test_a_person_who_is_not_active_carries_a_label_in_every_view_and_json_keeps_the_field(monkeypatch):
    gone = {**_CARD, "status": "deactivated"}
    quiet = {
        **_CARD,
        "email": "bob@example.com",
        "name": "Bob",
        "status": "not_reported",
        "not_reported_by": "Okta",
        "not_reported_since": "2026-11-02T08:00:00Z",
    }
    card = _run(monkeypatch, "api_get", Reply(200, gone), ["person"])
    assert "No longer active" in card.output
    rows = {"data": [gone, quiet], "has_more": False, "total": 2}
    found = _run(monkeypatch, "api_get", Reply(200, rows), ["search"])
    assert "Okta" in found.output
    assert "2026-11-02" in found.output
    unit = {**_UNIT, "direct_member_count": 1, "direct_members": [quiet]}
    assert (
        "Not reported by Okta since 2026-11-02"
        in _run(monkeypatch, "api_get", Reply(200, unit), ["unit", "Eng"]).output
    )
    node = {"id": "person:ann@example.com", "kind": "person", **gone, "level": 0}
    lines = {"nodes": [node], "total": 1, "roots_total": 1, "focus_id": None}
    assert "No longer active" in _run(monkeypatch, "api_get", Reply(200, lines), ["reporting-lines"]).output
    raw = json.loads(_run(monkeypatch, "api_get", Reply(200, quiet), ["person", "--json"]).output)
    assert raw["status"] == "not_reported" and raw["not_reported_by"] == "Okta"


def test_reporting_lines_names_a_bad_lens_instead_of_blaming_the_root(monkeypatch):
    invalid = Reply(422, {"detail": [{"loc": ["query", "highlight"], "msg": "Input should be 'my_unit'"}]})
    out = _run(
        monkeypatch,
        "api_get",
        invalid,
        ["reporting-lines", "--highlight", "lead", "--root", "a@x.com", "--focus", "b@x.com"],
    ).output
    assert "not under" not in out
    assert "my_unit, leads, agents, needs_fixing, operations, coverage, away or access_group" in out
    outside = Reply(422, {"detail": {"error": "reporting_lines_focus_outside_root", "message": "x"}})
    out = _run(monkeypatch, "api_get", outside, ["reporting-lines", "--root", "a@x.com", "--focus", "b@x.com"]).output
    assert "b@x.com is not under a@x.com" in out


def test_reporting_lines_passes_the_lens_and_marks_matches(monkeypatch):
    body = {
        "nodes": [
            {"id": "person:a@x.com", "name": "Ann", "level": 0, "highlight_match": True, "highlight_below": 0},
            {
                "id": "person:b@x.com",
                "name": "Bob",
                "level": 1,
                "highlight_match": False,
                "highlight_below": 3,
                "fix_reason": None,
            },
        ],
        "total": 2,
        "highlight_total": 4,
        "highlight_revealed": 0,
    }
    sent: dict = {}

    def fake(path, params=None, **kwargs):
        sent.update(params or {})
        return Reply(200, body)

    monkeypatch.setattr("cli.commands.directory.api_get", fake)
    args = ["reporting-lines", "--highlight", "leads", "--unit", "Eng / Platform", "--reveal", "--reveal-offset", "200"]
    out = CliRunner().invoke(directory_app, args).output
    assert sent["highlight"] == ["leads"]
    assert sent["unit"] == "Eng / Platform"
    assert sent["reveal"] == "true"
    assert sent["reveal_offset"] == 200
    assert "* Ann" in out
    assert "3 matching below" in out
    assert "4 match" in out
    as_json = CliRunner().invoke(directory_app, [*args, "--json"]).output
    assert json.loads(as_json)["nodes"][1]["highlight_below"] == 3


def test_route_prints_who_answers_the_agent_and_the_line_above(monkeypatch):
    body = {
        "topic": "stripe",
        "answers_for": {
            "person": {"email": "ann@example.com", "name": "Ann"},
            "title": "Controller",
            "why": "Responsibility: Stripe reconciliation",
            "source": {"by": "self", "updated_at": None},
        },
        "can_do_now": {
            "agent": {"id": "a1", "name": "Ledger"},
            "accountable": {"email": "ann@example.com", "name": "Ann"},
        },
        "backup": {"person": {"email": "bo@example.com", "name": "Bo"}, "after_hours": 4},
        "escalation": [{"email": "cy@example.com", "name": "Cy"}],
        "sources": {},
        "near": [],
    }
    shown = _run(monkeypatch, "api_get", Reply(200, body), ["route", "stripe"])
    assert shown.exit_code == 0, shown.output
    for line in (
        "Answers for it: Ann",
        "Responsibility: Stripe reconciliation",
        "agent Ledger",
        "Backup: Bo after 4 working hours",
        "Escalation: Cy",
        "source: server",
    ):
        assert line in shown.output
    unknown = _run(monkeypatch, "api_get", Reply(200, {**body, "answers_for": None, "near": []}), ["route", "stripe"])
    assert "Nobody has a Responsibility" in unknown.output
    raw = json.loads(_run(monkeypatch, "api_get", Reply(200, body), ["route", "stripe", "--json"]).output)
    assert raw["topic"] == "stripe"


def test_unit_shows_the_lead_and_the_unit_home_sections(monkeypatch):
    home = {
        **_UNIT,
        "lead": {
            "person": {"email": "ann@example.com", "name": "Ann"},
            "why": "Reports to someone outside the unit.",
            "candidates": [],
        },
        "agent_count": 1,
        "agents": [{"id": "a1", "name": "Ledger", "owner": {"email": "bob@example.com", "name": "Bob"}}],
        "responsibility_count": 1,
        "responsibilities": [{"text": "Forecasts", "person": {"email": "bob@example.com", "name": "Bob"}}],
        "operations": {"questions": 3, "people_asked": 1, "median_answer_seconds": 600.0},
        "coverage": [{"reason": "agent_no_backup", "person": None, "agent": {"id": "a1", "name": "Ledger"}}],
        "owned": [{"kind": "artifact", "id": "x", "name": "Plan"}],
        "owned_hidden_count": 2,
    }
    out = _run(monkeypatch, "api_get", Reply(200, home), ["unit", "Eng"]).output
    assert "lead: Ann" in out and "agent Ledger · Bob" in out and "Forecasts · Bob" in out
    assert "3 questions to 1 person in 7 days, median answer 10 min" in out
    assert "gap: Ledger has no backup" in out and "owns: 1 you may open, 2 you may not" in out


def test_resolve_prints_the_person_and_why_and_a_refusal_exits_nonzero(monkeypatch):
    body = {
        "address": "lead:Finance",
        "kind": "lead",
        "person": {"email": "ann@example.com", "name": "Ann"},
        "since": "2026-11-01T08:00:00Z",
        "why": "Leads Finance.",
    }
    shown = _run(monkeypatch, "api_get", Reply(200, body), ["resolve", "lead:Finance"])
    assert shown.exit_code == 0, shown.output
    for line in ("lead:Finance is Ann", "since 2026-11-01", "Leads Finance.", "source: server"):
        assert line in shown.output
    refused = _run(
        monkeypatch,
        "api_get",
        Reply(404, {"detail": {"error": "role_unresolved", "message": "nobody active leads Finance."}}),
        ["resolve", "lead:Finance"],
    )
    assert refused.exit_code == 1


def test_changes_prints_one_line_per_change_and_turns_7d_into_a_time(monkeypatch):
    body = {
        "since": "2026-11-09T00:00:00Z",
        "data": [
            {
                "email": "bo@example.com",
                "name": "Bo",
                "kind": "title",
                "before": "Analyst",
                "after": "Lead",
                "at": "2026-11-12T09:00:00Z",
            },
            {
                "email": "cy@example.com",
                "name": None,
                "kind": "joined",
                "before": None,
                "after": {"unit": "Finance"},
                "at": "2026-11-10T09:00:00Z",
            },
        ],
    }
    seen: dict = {}

    def fake(path, params=None):
        seen.update(params or {})
        return Reply(200, body)

    monkeypatch.setattr("cli.commands.directory.api_get", fake)
    shown = CliRunner().invoke(directory_app, ["changes", "--since", "7d"])
    assert shown.exit_code == 0, shown.output
    assert "2026-11-12 Bo title: Analyst -> Lead" in shown.output
    assert "2026-11-10 cy@example.com joined" in shown.output
    assert seen["since"].endswith("+00:00") or seen["since"].endswith("Z")


def _group_row(group_id, label, **extra):
    return {
        "id": group_id,
        "name": label,
        "label": label,
        "origin": "agnes",
        "description": None,
        "member_count": 1,
        "unlisted": False,
        **extra,
    }


def test_groups_lists_each_group_with_its_id_source_and_count(monkeypatch):
    calls = []

    def fake(path, params=None):
        calls.append((path, params))
        row = _group_row("g1", "Sales EMEA", origin="okta", member_count=3, unlisted=True)
        return Reply(200, {"data": [row], "has_more": False, "next_cursor": None, "total": 1})

    monkeypatch.setattr("cli.commands.directory.api_get", fake)
    result = CliRunner().invoke(directory_app, ["groups", "sal"])
    assert result.exit_code == 0, result.output
    assert calls[0][0] == "/api/directory/groups" and calls[0][1]["q"] == "sal"
    assert "Sales EMEA (g1) · Okta · 3 people · unlisted" in result.output
    assert result.output.rstrip().endswith("source: server")


def test_group_resolves_a_name_and_asks_for_the_id_when_two_share_it(monkeypatch):
    rows = [_group_row("g1", "Finance"), _group_row("g2", "Finance")]
    detail = {
        **_group_row("g1", "Finance", description="Money people"),
        "members": {
            "data": [{"email": "ann@example.com", "name": "Ann", "in_directory": False, "status": "active"}],
            "has_more": False,
            "next_cursor": None,
            "total": 1,
        },
    }

    def fake_for(listed):
        def fake(path, params=None):
            if path == "/api/directory/groups/Finance":
                return Reply(404, {"detail": {"error": "people_group_not_found", "message": "No such group."}})
            if path == "/api/directory/groups":
                assert params["q"] == "Finance" and params["limit"] == 200
                return Reply(200, {"data": listed, "has_more": False, "next_cursor": None, "total": len(listed)})
            assert path == "/api/directory/groups/g1"
            return Reply(200, detail)

        return fake

    monkeypatch.setattr("cli.commands.directory.api_get", fake_for(rows))
    result = CliRunner().invoke(directory_app, ["group", "Finance"])
    assert result.exit_code == 1
    assert "Several groups are named Finance" in result.output
    assert "(g1)" in result.output and "(g2)" in result.output
    monkeypatch.setattr("cli.commands.directory.api_get", fake_for(rows[:1]))
    result = CliRunner().invoke(directory_app, ["group", "Finance"])
    assert result.exit_code == 0, result.output
    assert "Finance · Agnes · 1 person" in result.output
    assert "Ann · not in the directory" in result.output
    assert result.output.rstrip().endswith("source: server")
    monkeypatch.setattr("cli.commands.directory.api_get", fake_for([]))
    result = CliRunner().invoke(directory_app, ["group", "Finance"])
    assert result.exit_code == 1
    assert "No group you can see is named Finance" in result.output


def test_group_names_with_a_slash_and_later_pages_are_resolved_by_name(monkeypatch):
    detail = {
        **_group_row("g9", "Finance / EMEA"),
        "members": {"data": [], "has_more": False, "next_cursor": None, "total": 0},
    }
    pages = {
        None: {"data": [_group_row("g1", "Finance / EMEA extra")], "has_more": True, "next_cursor": "c2"},
        "c2": {"data": [_group_row("g9", "Finance / EMEA")], "has_more": False, "next_cursor": None},
    }
    seen = []

    def fake(path, params=None):
        seen.append(path)
        if path == "/api/directory/groups":
            return Reply(200, pages[params.get("cursor")])
        assert path == "/api/directory/groups/g9"
        return Reply(200, detail)

    monkeypatch.setattr("cli.commands.directory.api_get", fake)
    result = CliRunner().invoke(directory_app, ["group", "Finance / EMEA"])
    assert result.exit_code == 0, result.output
    assert seen[0] == "/api/directory/groups"


def test_reporting_lines_access_group_implies_the_lens(monkeypatch):
    seen = {}

    def fake(path, params=None):
        seen.update(params)
        return Reply(200, {"nodes": [], "total": 0})

    monkeypatch.setattr("cli.commands.directory.api_get", fake)
    result = CliRunner().invoke(directory_app, ["reporting-lines", "--access-group", "g1"])
    assert result.exit_code == 0, result.output
    assert seen["highlight"] == ["access_group"] and seen["access_group"] == ["g1"]
    result = CliRunner().invoke(directory_app, ["reporting-lines", "--access-group", "g1", "--access-group", "g2"])
    assert result.exit_code == 0, result.output
    assert seen["access_group"] == ["g1", "g2"]
    result = CliRunner().invoke(directory_app, ["reporting-lines", "--highlight", "access_group"])
    assert result.exit_code == 2


def test_a_unit_answered_without_the_people_section_lists_its_members(monkeypatch):
    unit = {"unit": "Eng", "unit_path": ["Eng"], "sub_units": [], "member_count": 1, "members": [_CARD]}
    result = _run(monkeypatch, "api_get", Reply(200, unit), ["unit", "Eng"])
    assert result.exit_code == 0, result.output
    assert "1 directly in it" in result.output
    assert "Ann" in result.output


def test_several_views_say_what_each_row_is_lit_for_and_warn_on_an_older_server(monkeypatch):
    row = {**_CARD, "kind": "person", "key": "ann@example.com", "responsibilities": []}
    lit = {"data": [{**row, "matched_views": ["leads", "away"]}], "total": 1, "views": ["leads", "away"]}
    out = _run(monkeypatch, "api_get", Reply(200, lit), ["search", "--view", "leads", "--view", "away"])
    assert "lit for leads, away" in out.output
    old = _run(
        monkeypatch, "api_get", Reply(200, {"data": [], "total": 0}), ["search", "--view", "leads", "--view", "away"]
    )
    assert "answers one --view at a time" in old.output
