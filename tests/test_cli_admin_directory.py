from __future__ import annotations

import json

from cli.commands.admin_directory import admin_directory_app
from cli.commands.admin_directory_sync import admin_directory_sync_app
from tests._cli import CliRunner


class Reply:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def _source(name, kind="import", rows=1, at="2026-11-01T00:00:00Z"):
    return {
        "source": name,
        "kind": kind,
        "generated_at": at,
        "imported_at": at,
        "row_count": rows,
        "matched_count": rows,
        "unmatched_count": 0,
    }


def _plan(guards=None, **summary):
    counts = {"added": 1, "changed": 0, "removed": 1, "unchanged": 2, "without_account": 0, **summary}
    return {
        "plan_id": "p1",
        "source": "hr",
        "mode": "replace",
        "status": "planned",
        "no_change": False,
        "summary": counts,
        "guards": guards or [],
        "notices": [],
        "changes": [
            {"email": "dan@x.com", "kind": "removed", "has_account": True},
            {"email": "new@x.com", "kind": "added", "has_account": True},
        ],
        "has_more_changes": False,
    }


def _wire(monkeypatch, plan):
    sent = {"posts": []}

    def post(path, **kwargs):
        sent["posts"].append((path, kwargs.get("json")))
        if path.endswith("/imports"):
            return Reply(201, plan)
        return Reply(200, {**plan, "status": "applied", "summary": {**plan["summary"], "result": {"version": 3}}})

    monkeypatch.setattr("cli.commands.admin_directory.api_post", post)
    return sent


def test_a_guard_refuses_the_import_and_names_the_accept_code(tmp_path, monkeypatch):
    guard = {"code": "mass_removal", "message": "Would remove 53 of 65.", "accept": "mass_removal"}
    sent = _wire(monkeypatch, _plan([guard]))
    file = tmp_path / "rows.csv"
    file.write_text("email,unit\n")

    result = CliRunner().invoke(admin_directory_app, ["import", str(file), "--source", "hr"])

    assert result.exit_code == 1
    assert "--accept mass_removal" in result.output
    assert [p for p, _ in sent["posts"]] == ["/api/admin/directory/sources/hr/imports"]
    assert sent["posts"][0][1]["csv"] == "email,unit\n"


def test_dry_run_plans_and_prints_who_would_leave_without_applying(tmp_path, monkeypatch):
    sent = _wire(monkeypatch, _plan())
    file = tmp_path / "rows.json"
    file.write_text(json.dumps([{"email": "a@x.com"}]))

    result = CliRunner().invoke(admin_directory_app, ["import", str(file), "--source", "hr", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "1 person removed" in result.output
    assert "removed: dan@x.com" in result.output
    assert len(sent["posts"]) == 1


def test_force_accepts_the_guards_and_applies(tmp_path, monkeypatch):
    guard = {"code": "older_snapshot", "message": "Older.", "accept": "older_snapshot"}
    sent = _wire(monkeypatch, _plan([guard]))
    file = tmp_path / "rows.json"
    file.write_text(json.dumps([{"email": "a@x.com"}]))

    result = CliRunner().invoke(admin_directory_app, ["import", str(file), "--source", "hr", "--force"])

    assert result.exit_code == 0, result.output
    assert sent["posts"][1][1] == {"accept": ["older_snapshot"]}
    assert "version 3" in result.output


def test_sources_lists_every_row_in_precedence_with_the_webs_wording(monkeypatch):
    sources = {"sources": [_source("hr", rows=1), _source("admin", "admin", rows=2)]}
    providers = {
        "providers": [
            {
                "label": "Okta",
                "source": "sync:okta",
                "configured": True,
                "groups": {"state": "ok", "summary": "Syncing.", "missing_permission": None},
                "people": {"state": "ok", "summary": "Syncing.", "missing_permission": None},
                "last_run_at": None,
                "counts": {"people": 1},
            },
            {
                "label": "Google Workspace",
                "source": "sync:google",
                "configured": False,
                "groups": {"state": "ok", "summary": "Syncing.", "missing_permission": None},
                "people": {"state": "ok", "summary": "Syncing.", "missing_permission": None},
                "last_run_at": None,
                "counts": {"people": 0},
            },
        ]
    }
    monkeypatch.setattr(
        "cli.commands.admin_directory.api_get",
        lambda path, **kw: Reply(200, providers if path.endswith("/sync") else sources),
    )

    result = CliRunner().invoke(admin_directory_app, ["sources"])

    lines = result.output.splitlines()
    assert result.exit_code == 0, result.output
    assert lines[0].startswith("1. Admin edits")
    assert "2 people" in lines[0]
    assert lines[1].startswith("2. hr") and "1 person," in lines[1]
    assert lines[2].startswith("3. Okta sync")
    assert lines[3] == "-. Google Workspace sync (sync:google): Not connected"


def _part(state, summary, missing_permission=None, where_to_grant=None, provider_message=None):
    return {
        "state": state,
        "summary": summary,
        "missing_permission": missing_permission,
        "where_to_grant": where_to_grant,
        "without_it": None,
        "provider_message": provider_message,
    }


def _sync_row(source, groups, people):
    return {
        "provider": source,
        "source": f"sync:{source}",
        "label": "Okta",
        "configured": True,
        "groups": groups,
        "people": people,
        "last_run_at": None,
        "last_sweep_at": None,
        "interval_minutes": 60,
        "last_error": None,
        "last_error_message": None,
        "counts": {
            "people": 1,
            "owned": 0,
            "filled": 0,
            "shadowed": 0,
            "stale": 0,
            "departures_pending": 0,
            "unmatched": 0,
        },
    }


def test_sync_status_prints_groups_and_people_and_how_to_grant(monkeypatch):
    row = _sync_row(
        "okta",
        groups=_part("ok", "Syncing."),
        people=_part(
            "missing_permission",
            "Okta refused the read. Groups and imports keep working.",
            missing_permission="okta.users.read",
            where_to_grant="Applications -> the Agnes app -> Okta API Scopes -> Grant",
            provider_message="invalid_scope",
        ),
    )
    monkeypatch.setattr(
        "cli.commands.admin_directory_sync.api_get", lambda path, **kw: Reply(200, {"providers": [row]})
    )

    out = CliRunner().invoke(admin_directory_sync_app, ["status"]).output

    assert "  Groups: Syncing." in out
    assert "  People: Okta refused the read." in out
    assert "  Grant okta.users.read: Applications -> the Agnes app -> Okta API Scopes -> Grant" in out
    assert "  In Okta's words: invalid_scope" in out

    row["groups"] = {**row["people"], "summary": "Okta refused the group read."}
    out = CliRunner().invoke(admin_directory_sync_app, ["status"]).output
    assert out.count("  Grant okta.users.read") == 1
    assert "  Grant okta.users.read (groups and people): Applications -> the Agnes app" in out
    assert out.count("invalid_scope") == 1


def test_sources_puts_the_main_source_first_and_providers_in_their_rank_with_held_fields(monkeypatch):
    def provider(name, label):
        return {
            "label": label,
            "source": f"sync:{name}",
            "configured": True,
            "people": {
                "state": "ok",
                "summary": "Syncing.",
                "missing_permission": None,
                "where_to_grant": None,
                "without_it": None,
                "provider_message": None,
            },
            "last_run_at": None,
            "counts": {"people": 1},
        }

    sources = {
        "sources": [
            {**_source("lms"), "rank": 2},
            {**_source("hr"), "rank": 1, "main": True},
            {**_source("sync:google", "sync"), "rank": 1},
            {**_source("sync:entra", "sync"), "rank": 2, "held_empty": ["title"]},
            {**_source("sync:okta", "sync"), "rank": 3},
        ]
    }
    providers = {"providers": [provider("okta", "Okta"), provider("entra", "Microsoft Entra ID")]}
    monkeypatch.setattr(
        "cli.commands.admin_directory.api_get",
        lambda path, **kw: Reply(200, providers if path.endswith("/sync") else sources),
    )

    result = CliRunner().invoke(admin_directory_app, ["sources"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0].startswith("1. hr MAIN SOURCE") and lines[1].startswith("2. lms")
    assert lines[2].startswith("3. Microsoft Entra ID sync (sync:entra, rank 2 among the providers)")
    assert lines[3] == "   holds when empty: title"
    assert lines[4].startswith("4. Okta sync (sync:okta, rank 3 among the providers)")


def test_remove_source_asks_unless_yes(monkeypatch):
    calls = []

    def delete(path, **kw):
        calls.append(path)
        return Reply(
            200,
            {
                "source": "lms",
                "plan_id": "p9",
                "removed_count": 1,
                "removed_emails": ["a@x.com"],
                "removed_truncated": False,
            },
        )

    monkeypatch.setattr("cli.commands.admin_directory.api_delete", delete)

    declined = CliRunner().invoke(admin_directory_app, ["remove-source", "lms"], input="n\n")
    assert declined.exit_code == 1 and calls == []

    done = CliRunner().invoke(admin_directory_app, ["remove-source", "lms", "--yes"])
    assert done.exit_code == 0, done.output
    assert calls == ["/api/admin/directory/sources/lms"]
    assert "1 person left the directory" in done.output


def _blocked_reply(remaining: int):
    row = {
        "provider": "okta",
        "skipped": False,
        "read": 1,
        "updated": 0,
        "unchanged": 0,
        "gone": 0,
        "failed": 1,
        "not_eligible": 0,
        "remaining": remaining,
        "blocked": 1,
        "recently_read": 0,
        "missing_scope": "okta.users.read",
        "message": "1 could not be read until okta.users.read is granted in the provider.",
    }
    return Reply(200, {"providers": [row], "timed_out": False})


def test_sync_run_with_only_blocked_people_says_what_to_grant_and_not_to_run_again(monkeypatch):
    for remaining in (0, 1):
        monkeypatch.setattr(
            "cli.commands.admin_directory_sync.api_post", lambda path, _r=remaining, **kwargs: _blocked_reply(_r)
        )
        result = CliRunner().invoke(admin_directory_sync_app, ["run"])
        assert result.exit_code == 0, result.output
        assert "okta.users.read" in result.output
        assert "Run it again" not in result.output


def test_sync_run_sends_the_person_and_says_when_the_run_stopped_at_its_time_limit(monkeypatch):
    reply = _blocked_reply(0)
    reply.json()["providers"][0].update(updated=2, failed=0, blocked=0, missing_scope=None, message=None)
    reply.json()["timed_out"] = True
    sent = {}

    def post(path, **kwargs):
        sent.update(kwargs["json"])
        return reply

    monkeypatch.setattr("cli.commands.admin_directory_sync.api_post", post)
    result = CliRunner().invoke(admin_directory_sync_app, ["run", "--email", "a@x.com"])
    assert sent["email"] == "a@x.com"
    assert "stopped at its time limit" in result.output


def test_unmatched_link_unlink_alias_and_departed_call_the_routes(monkeypatch):
    person = {"person_id": "p1", "email": "a@x.com", "aliases": ["old@x.com"], "linked": []}
    calls = []

    def get(path, **kwargs):
        calls.append(("GET", path))
        if path.endswith("/unmatched"):
            item = {
                "id": "u1",
                "provider": "entra",
                "kind": "sync",
                "email": "a@x.com",
                "reason": "duplicate_email",
                "candidates": [{"person_id": "p1", "email": "a@x.com"}],
            }
            return Reply(200, {"data": [item], "has_more": False, "next_cursor": None})
        item = {"email": "b@x.com", "departed_at": "2026-11-01", "grace_ends_at": "2026-12-01", "past_grace": False}
        return Reply(200, {"data": [item], "has_more": False, "next_cursor": None})

    def post(path, **kwargs):
        calls.append(("POST", path, kwargs["json"]))
        return Reply(200, person)

    def delete(path, **kwargs):
        calls.append(("DELETE", path, kwargs.get("params")))
        return Reply(200, person)

    monkeypatch.setattr("cli.commands.admin_directory.api_get", get)
    monkeypatch.setattr("cli.commands.admin_directory.api_post", post)
    monkeypatch.setattr("cli.commands.admin_directory.api_delete", delete)
    run = lambda *args: CliRunner().invoke(admin_directory_app, list(args))  # noqa: E731

    listed = run("unmatched")
    assert listed.exit_code == 0 and "u1  entra [sync]  a@x.com  (duplicate_email)" in listed.output
    assert run("link", "a@x.com", "--account", "u9", "--unmatched", "u1").exit_code == 0
    assert run("unlink", "a@x.com", "--unmatched", "u1").exit_code == 0
    assert run("alias", "add", "a@x.com", "old@x.com").exit_code == 0
    assert run("alias", "remove", "a@x.com", "old@x.com").exit_code == 0
    assert "in the chart until" in run("departed").output
    assert ("POST", "/api/admin/directory/people/a%40x.com/link", {"user_id": "u9", "unmatched_id": "u1"}) in calls
    assert ("DELETE", "/api/admin/directory/people/a%40x.com/link", {"unmatched_id": "u1"}) in calls
    assert ("POST", "/api/admin/directory/people/a%40x.com/aliases", {"email": "old@x.com"}) in calls
    assert ("DELETE", "/api/admin/directory/people/a%40x.com/aliases/old%40x.com", None) in calls


def test_person_show_reads_the_person_and_prints_aliases(monkeypatch):
    person = {
        "person_id": "p1",
        "email": "a@x.com",
        "status": "active",
        "hidden": False,
        "record": None,
        "edits": [],
        "aliases": ["old@x.com"],
        "linked": [{"id": "l1", "source": "sync:entra", "external_id": "e1", "email": "a@x.com"}],
    }
    seen = []

    def get(path, **kwargs):
        seen.append(path)
        return Reply(200, person)

    monkeypatch.setattr("cli.commands.admin_directory.api_get", get)
    shown = CliRunner().invoke(admin_directory_app, ["person", "show", "a@x.com"])
    assert shown.exit_code == 0 and "Aliases: old@x.com" in shown.output and "sync:entra e1" in shown.output
    assert seen == ["/api/admin/directory/people/a%40x.com"]
    as_json = CliRunner().invoke(admin_directory_app, ["person", "show", "a@x.com", "--json"])
    assert json.loads(as_json.output)["aliases"] == ["old@x.com"]


def test_person_set_sends_only_the_options_given_and_release_maps_manager(monkeypatch):
    person = {"person_id": "p1", "email": "a@x.com", "status": "active", "hidden": False, "record": None, "edits": []}
    sent = {}
    deleted = []

    def patch(path, **kwargs):
        sent.update(kwargs["json"])
        return Reply(200, person)

    def delete(path, **kwargs):
        deleted.append(path)
        return Reply(200, person)

    monkeypatch.setattr("cli.commands.admin_directory.api_patch", patch)
    monkeypatch.setattr("cli.commands.admin_directory.api_delete", delete)

    result = CliRunner().invoke(admin_directory_app, ["person", "set", "a@x.com", "--title", "Lead", "--manager", ""])
    assert result.exit_code == 0, result.output
    assert sent == {"title": "Lead", "manager_email": None}

    assert CliRunner().invoke(admin_directory_app, ["person", "set", "a@x.com"]).exit_code == 1
    released = CliRunner().invoke(admin_directory_app, ["person", "release", "a@x.com", "manager"])
    assert released.exit_code == 0, released.output
    assert deleted == ["/api/admin/directory/people/a%40x.com/edits/manager_email"]


def test_person_set_and_release_label_each_field_with_the_source_it_came_from(monkeypatch):
    record = {
        "source": "hr",
        "unit": "Finance",
        "unit_path": ["Finance", "Controlling"],
        "manager_email": "boss@x.com",
        "title": "VP",
        "name": "Ana",
        "filled_from": {"title": "admin", "name": "account"},
    }
    person = {"person_id": "p1", "email": "a@x.com", "status": "active", "hidden": False, "record": record, "edits": []}
    monkeypatch.setattr("cli.commands.admin_directory.api_patch", lambda path, **kwargs: Reply(200, person))
    monkeypatch.setattr("cli.commands.admin_directory.api_delete", lambda path, **kwargs: Reply(200, person))

    attributed = {"Finance / Controlling": "hr", "boss@x.com": "hr", "VP": "admin", "Ana": "account"}
    for args in (["person", "set", "a@x.com", "--title", "VP"], ["person", "release", "a@x.com", "title"]):
        result = CliRunner().invoke(admin_directory_app, args)
        assert result.exit_code == 0, result.output
        for value, origin in attributed.items():
            assert f"{value} ({origin})" in result.output


def test_sources_order_moves_each_named_source_to_its_position(monkeypatch):
    moved = []

    def patch(path, **kwargs):
        moved.append((path, kwargs["json"]["rank"]))
        return Reply(200, {"sources": []})

    monkeypatch.setattr("cli.commands.admin_directory.api_patch", patch)
    monkeypatch.setattr(
        "cli.commands.admin_directory.api_get",
        lambda path, **kw: Reply(200, {"sources": [_source("lms"), _source("hr")], "providers": []}),
    )

    result = CliRunner().invoke(admin_directory_app, ["sources", "--order", "lms,hr"])

    assert result.exit_code == 0, result.output
    assert moved == [("/api/admin/directory/sources/lms", 1), ("/api/admin/directory/sources/hr", 2)]


def test_set_source_sends_columns_with_not_imported_and_the_limits(monkeypatch, tmp_path):
    sent = []

    def patch(path, **kwargs):
        sent.append((path, kwargs["json"]))
        return Reply(200, {"sources": []})

    monkeypatch.setattr("cli.commands.admin_directory.api_patch", patch)
    mapping = tmp_path / "map.yaml"
    mapping.write_text("Work Email: email\nNotes: null\n")

    result = CliRunner().invoke(
        admin_directory_app,
        [
            "set-source",
            "hr",
            "--columns",
            str(mapping),
            "--stale-after-hours",
            "48",
            "--mass-removal-threshold",
            "30",
            "--clear",
            "mass-removal-threshold",
        ],
    )
    assert result.exit_code == 1

    result = CliRunner().invoke(
        admin_directory_app,
        [
            "set-source",
            "hr",
            "--columns",
            str(mapping),
            "--stale-after-hours",
            "48",
            "--clear",
            "mass-removal-threshold",
        ],
    )

    assert result.exit_code == 0, result.output
    assert sent == [
        (
            "/api/admin/directory/sources/hr",
            {
                "columns": {"Work Email": "email", "Notes": None},
                "stale_after_hours": 48,
                "mass_removal_threshold": None,
            },
        )
    ]


def _main_plan(leaving=2, edited=0):
    def group(count):
        return {"count": count, "sample": [{"person_id": f"p{i}", "email": f"u{i}@x.com"} for i in range(count)]}

    return {
        "source": "hr",
        "current": None,
        "plan_id": "p" * 64,
        "leaving": group(leaving),
        "edited_leaving": group(edited),
        "returning": group(0),
        "departures": group(0),
        "primary_emails": group(0),
    }


def test_main_source_set_previews_asks_and_sends_the_plan_id(monkeypatch):
    sent = []
    monkeypatch.setattr("cli.commands.admin_directory_main.api_post", lambda path, **kw: Reply(200, _main_plan(2, 1)))
    monkeypatch.setattr(
        "cli.commands.admin_directory_main.api_put",
        lambda path, **kw: sent.append((path, kw["json"])) or Reply(200, {"source": "hr"}),
    )

    result = CliRunner().invoke(admin_directory_app, ["main-source", "set", "hr"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "2 people leave the directory" in result.output
    assert "1 person with an admin edit leave the directory too" in result.output
    assert sent == [("/api/admin/directory/main-source", {"source": "hr", "plan_id": "p" * 64})]

    declined = CliRunner().invoke(admin_directory_app, ["main-source", "set", "--none"], input="n\n")
    assert declined.exit_code == 1 and len(sent) == 1
    assert CliRunner().invoke(admin_directory_app, ["main-source", "set"]).exit_code == 1


def test_main_source_set_with_json_shows_the_plan_before_asking(monkeypatch):
    sent = []
    monkeypatch.setattr("cli.commands.admin_directory_main.api_post", lambda path, **kw: Reply(200, _main_plan()))
    monkeypatch.setattr(
        "cli.commands.admin_directory_main.api_put",
        lambda path, **kw: sent.append(kw["json"]) or Reply(200, {"source": "hr"}),
    )
    result = CliRunner().invoke(admin_directory_app, ["main-source", "set", "hr", "--json"], input="n\n")
    assert result.exit_code == 1 and sent == []
    assert result.output.index('"plan_id"') < result.output.index("Apply this?")


def test_main_source_set_reports_a_stale_plan(monkeypatch):
    monkeypatch.setattr("cli.commands.admin_directory_main.api_post", lambda path, **kw: Reply(200, _main_plan()))
    monkeypatch.setattr(
        "cli.commands.admin_directory_main.api_put",
        lambda path, **kw: Reply(409, {"detail": {"error": "main_source_plan_stale", "message": "changed"}}),
    )
    result = CliRunner().invoke(admin_directory_app, ["main-source", "set", "hr", "--yes"])
    assert result.exit_code == 1
    assert "Something changed since the preview; run the command again." in result.output


def test_person_include_ignore_and_left_patch_the_person(monkeypatch):
    patched = []
    person = {"person_id": "p1", "email": "a@x.com", "status": "active", "hidden": False, "record": None, "edits": []}
    monkeypatch.setattr(
        "cli.commands.admin_directory.api_patch",
        lambda path, **kw: patched.append(kw["json"]) or Reply(200, person),
    )
    for args in (["include", "a@x.com"], ["ignore", "a@x.com"], ["left", "a@x.com"], ["left", "a@x.com", "--undo"]):
        assert CliRunner().invoke(admin_directory_app, ["person", *args]).exit_code == 0
    assert patched == [{"included": True}, {"ignored": True}, {"left": True}, {"left": False}]


def test_only_in_provider_and_notices_list_people_and_end_with_the_origin(monkeypatch):
    page = {"data": [], "has_more": False, "next_cursor": None}
    item = {
        "email": "a@x.com",
        "providers": [{"source": "sync:okta", "account_status": "active"}],
        "edited": False,
        "held_by": "hr",
        "admin_held": True,
    }
    seen = []
    monkeypatch.setattr(
        "cli.commands.admin_directory.api_get",
        lambda path, **kw: seen.append(path) or Reply(200, {**page, "data": [item]}),
    )
    only = CliRunner().invoke(admin_directory_app, ["only-in-provider"])
    notices = CliRunner().invoke(admin_directory_app, ["provider-notices"])
    assert "a@x.com: sync:okta active" in only.output and only.output.strip().endswith("source: server")
    assert "kept by hr (admin)" in notices.output
    assert seen == ["/api/admin/directory/only-in-provider", "/api/admin/directory/provider-notices"]
