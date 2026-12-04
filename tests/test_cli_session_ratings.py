from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()

ESTIMATE = {"sessions": 12, "chunks_estimate": 30, "estimated_usd": 0.42, "provider": "builtin"}


def _response(status, body):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body
    resp.headers = {"content-type": "application/json"}
    return resp


def test_backfill_shows_the_estimate_and_runs_only_after_yes():
    args = ["admin", "sensitivity-backfill", "--from", "2026-01-01", "--to", "2026-02-01"]
    with patch("cli.client.api_post", return_value=_response(200, ESTIMATE)) as post:
        result = runner.invoke(app, args, input="n\n")
    assert result.exit_code == 1
    assert "12 sessions" in result.output
    assert [call.args[0] for call in post.call_args_list] == [
        "/api/admin/session-analysis/sensitivity/backfill/estimate"
    ]
    responses = [_response(200, ESTIMATE), _response(200, {"status": "enqueued", "job_id": "j1"})]
    with patch("cli.client.api_post", side_effect=responses) as post:
        result = runner.invoke(app, [*args, "--yes"])
    assert result.exit_code == 0, result.output
    assert post.call_args_list[1].args[0] == "/api/admin/session-analysis/sensitivity/backfill"
    assert post.call_args_list[1].kwargs["json"] == {"from": "2026-01-01", "to": "2026-02-01"}


def test_report_posts_the_reason_for_a_chat_and_prints_the_issue_number():
    filed = {"id": "iss_1", "number": 7, "source": "chat", "thread_id": "abc"}
    with patch("cli.client.api_post", return_value=_response(201, filed)) as post:
        result = runner.invoke(app, ["sessions", "report", "chat/abc", "-m", "x"])
    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == "/api/me/sessions/ratings/chat/abc/report"
    assert post.call_args.kwargs["json"] == {"reason": "x"}
    assert "Filed #7" in result.output
    missing = _response(404, {"detail": {"error": "rating_not_found"}})
    with patch("cli.client.api_post", return_value=missing):
        result = runner.invoke(app, ["sessions", "report", "nope", "-m", "x"])
    assert result.exit_code == 1
    assert "agnes sessions ratings" in result.output


def _history_row(row_id, thread_id):
    return {
        "id": row_id,
        "rated_at": "2026-01-01T00:00:00+00:00",
        "source": "analyst",
        "thread_id": thread_id,
        "user_id": "u1",
        "provider": "builtin",
        "status": "ok",
        "decision": "normal",
        "categories": {"mnpi": {"score": 0.1, "decision": "no"}},
        "versions": {"questions": "v1"},
    }


def test_history_csv_pages_the_route_and_guards_formulas():
    import csv
    import io

    pages = [
        _response(200, {"limit": 200, "next_cursor": "c2", "rows": [_history_row(3, "=cmd"), _history_row(2, "t2")]}),
        _response(200, {"limit": 200, "next_cursor": None, "rows": [_history_row(1, "t1")]}),
    ]
    with patch("cli.client.api_get", side_effect=pages) as get:
        result = runner.invoke(app, ["sessions", "ratings", "--history", "--all", "--csv"])
    assert result.exit_code == 0, result.output
    assert [call.kwargs["params"].get("cursor") for call in get.call_args_list] == [None, "c2"]
    assert not any("offset" in call.kwargs["params"] for call in get.call_args_list)
    assert get.call_args_list[0].args[0] == "/api/admin/session-analysis/sensitivity/history"
    rows = list(csv.reader(io.StringIO(result.stdout)))
    assert len(rows) == 4
    assert rows[0][0] == "id"
    assert rows[1][3] == "'=cmd"


def test_history_flags_are_refused_in_bad_mixes():
    for flags in (
        ["--csv"],
        ["--source", "chat"],
        ["--history", "--csv", "--json"],
        ["--cursor", "c2"],
        ["--history", "--csv", "--cursor", "c2"],
        ["--history", "--offset", "5"],
    ):
        with patch("cli.client.api_get") as get:
            result = runner.invoke(app, ["sessions", "ratings", *flags])
        assert result.exit_code == 2, flags
        get.assert_not_called()


def test_history_without_all_reads_the_own_route_and_with_all_the_admin_route():
    page = _response(200, {"limit": 50, "next_cursor": None, "rows": [_history_row(1, "t1")]})
    for flags, path in (
        (["--history"], "/api/me/sessions/ratings/history"),
        (["--history", "--all"], "/api/admin/session-analysis/sensitivity/history"),
    ):
        with patch("cli.client.api_get", return_value=page) as get:
            result = runner.invoke(app, ["sessions", "ratings", *flags, "--source", "analyst", "--thread", "t1"])
        assert result.exit_code == 0, result.output
        assert get.call_args.args[0] == path
        assert get.call_args.kwargs["params"]["thread_id"] == "t1"
        assert result.output.startswith("1  ")


def test_history_text_names_the_cursor_of_the_next_page():
    page = _response(200, {"limit": 1, "next_cursor": "c2", "rows": [_history_row(2, "t2")]})
    with patch("cli.client.api_get", return_value=page) as get:
        result = runner.invoke(app, ["sessions", "ratings", "--history", "--limit", "1", "--cursor", "c1"])
    assert result.exit_code == 0, result.output
    assert get.call_args.kwargs["params"] == {"limit": 1, "cursor": "c1"}
    assert "pass --cursor c2 for more" in result.output


def test_ratings_and_history_text_escape_control_characters_from_the_server():
    row = {**_history_row(1, "t\x1b[2J\nsource: server"), "user_id": "u\x07", "provider": "p\r"}
    pages = {"rows": [row], "next_cursor": "c\x1b]0;x\x07"}
    for args, body in (
        (["sessions", "ratings", "--all"], {"total": 1, "offset": 0, "limit": 50, "rows": [row]}),
        (["sessions", "ratings", "--history", "--all"], pages),
    ):
        with patch("cli.client.api_get", return_value=_response(200, body)):
            result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        assert not any(ch in result.output.replace("\n", "") for ch in "\x1b\x07\r")
        assert result.output.count("\n") == 2 + ("--history" in args)


def test_errors_estimates_and_report_ids_escape_control_characters_from_the_server():
    bad = "x\x1b[2J\x07\ry"
    estimate = {**ESTIMATE, "provider": bad}
    queued = _response(200, {"status": "enqueued", "job_id": bad})
    for invoke in (
        lambda: runner.invoke(app, ["sessions", "ratings"]),
        lambda: runner.invoke(app, ["admin", "sensitivity-backfill", "--from", "a", "--to", "b", "--yes"]),
        lambda: runner.invoke(app, ["sessions", "report", "t", "-m", "x"]),
    ):
        with (
            patch("cli.client.api_get", return_value=_response(500, {"detail": bad})),
            patch("cli.client.api_post", side_effect=[_response(200, estimate), queued]),
        ):
            result = invoke()
        assert not any(ch in result.output for ch in "\x1b\x07\r"), result.output
    filed = _response(201, {"id": bad, "number": 7})
    with patch("cli.client.api_post", return_value=filed):
        result = runner.invoke(app, ["sessions", "report", "t", "-m", "x"])
    assert not any(ch in result.output for ch in "\x1b\x07\r"), result.output
