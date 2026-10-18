"""Activity metrics and display-only team labels, rendered for an analyst."""

from datetime import UTC, datetime, timedelta

import pytest
from bs4 import BeautifulSoup

from app.services import activity_summary as act


@pytest.mark.parametrize(
    ("name", "label", "initials"),
    [
        ("grp_workspace_tax@example.com", "Tax group", "T"),
        ("grp_workspace_product_stakeholders@example.com", "Product stakeholders group", "PS"),
        ("grp_workspace_hr@example.com", "HR group", "HR"),
        ("GRP_workspace_it-qa@example.org", "IT QA group", "IQ"),
        ("grp_workspace_data__and-ai@example.com", "Data and AI group", "DA"),
        ("Data Team", "Data Team", "DT"),
        ("HRIS", "HRIS", "HR"),
        ("grp_workspace__tax--@example.com", "Tax group", "T"),
        ("grp_workspace_---@example.com", "grp_workspace_---@example.com", "GR"),
        ("grp_workspace_@example.com", "grp_workspace_@example.com", "GR"),
        ("person@example.com", "person@example.com", "PE"),
    ],
)
def test_team_label_keeps_identity_and_statistics(name, label, initials):
    team = act._team_stats(name, ["a", "b"], {"a": {"active_days": 4, "tokens": 1500}})
    assert team["name"] == name
    assert team["display_name"] == label
    assert team["initials"] == initials
    assert (team["members"], team["active_members"], team["tokens"], team["participation_pct"]) == (
        2,
        1,
        1500,
        50,
    )


def test_org_unit_is_the_team_else_the_tribe_else_the_empty_label():
    snapshots = [
        {"source": "brain", "imported_at": datetime(2026, 10, 18, tzinfo=UTC)},
        {"source": "hris", "imported_at": datetime(2026, 10, 1, tzinfo=UTC)},
    ]
    members = {
        "a": {"team": "Data Platform", "tribe": "Engineering", "source": "brain"},
        "b": {"team": None, "tribe": "Engineering", "source": "brain"},
        "c": {"team": None, "tribe": None, "source": "hris"},
    }
    users = [{"id": uid} for uid in ("a", "b", "c", "d")]
    assert act._org_unit_teams(snapshots, members, users) == [
        ("Data Platform", ["a"]),
        ("Engineering", ["b"]),
        (act.org_unit_empty_label("hris"), ["c"]),
        (act.org_unit_empty_label("brain"), ["d"]),
    ]


@pytest.fixture
def activity_page(seeded_app):
    def render(days=30, query=""):
        response = seeded_app["client"].get(
            f"/_legacy/me/activity?days={days}{query}",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert response.status_code == 200
        return BeautifulSoup(response.text, "html.parser")

    return render


@pytest.mark.parametrize("days", [7, 30, 90])
def test_empty_period_still_has_all_metrics_and_utc_dates(activity_page, days):
    page = activity_page(days)
    assert [el.text for el in page.select(".act-metrics .stat-card__label")] == [
        "Tokens",
        "Active days",
        "Sessions",
        "Tools explored",
        "Data you read",
    ]
    assert page.select_one("#act-tokens-kpi [data-token-value]").text == "…"
    assert page.select_one("#act-tokens-kpi [data-token-note]").text == "Loading token usage…"
    assert page.select_one('[name="activity-rhythm"][checked]')["value"] == "tokens"
    for metric in ("sessions", "tokens", "prompts"):
        panel = page.select_one(f"#act-rhythm-{metric}")
        rows = panel.select("tbody tr")
        assert len(rows) == days
        assert rows[0].td.text == (datetime.now(UTC).date() - timedelta(days=days - 1)).isoformat()
        assert rows[-1].td.text == datetime.now(UTC).date().isoformat()
    assert "A fresh start" in page.text


def test_group_labels_are_escaped_in_the_real_template(activity_page, monkeypatch):
    name = "grp_workspace_<img-src=x-onerror=alert(1)>@example.com"
    monkeypatch.setattr(
        "app.web.router.build_activity_leaderboard",
        lambda *args, **kw: {
            "state": "ready",
            "rows": [],
            "current_user": None,
            "teams": [act._team_stats(name, ["analyst1"], {})],
        },
    )
    page = activity_page()
    team = page.select_one(".act-team__name strong")
    assert team is not None
    assert "<img" in team.text
    assert not team.find("img")


def run_page(page, steps, query=""):
    import json
    import shutil
    import subprocess
    from pathlib import Path

    from bs4 import NavigableString

    node = shutil.which("node")
    if not node:
        pytest.skip("node is required to execute the page script")

    def tree(el):
        if isinstance(el, NavigableString):
            return str(el)
        return {
            "tag": el.name,
            "attrs": {k: " ".join(v) if isinstance(v, list) else v for k, v in el.attrs.items()},
            "children": [tree(child) for child in el.children],
        }

    script = next(
        el.string for el in page.find_all("script") if el.string and "const DAYS = root.dataset.days" in el.string
    )
    result = subprocess.run(
        [node, str(Path(__file__).parent / "fixtures/activity_rhythm.js")],
        input=json.dumps(
            {
                "script": script,
                "tree": [tree(page.select_one(".act-head")), tree(page.select_one(".activity-page"))],
                "url": "https://example.com/me/activity?days=" + page.select_one(".activity-page")["data-days"] + query,
                "steps": steps,
            }
        ),
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def token_data(day, total=1600):
    return {
        "totals": {
            "input": total // 2,
            "output": total // 4,
            "cache_read": total // 8,
            "cache_creation": total // 8,
            "sessions": int(total > 0),
            "cost_usd": 0,
        },
        "daily": [{"day": day, "total": total}],
        "by_model": [],
        "top_sessions": [],
    }


@pytest.mark.parametrize("days", [7, 30, 90])
def test_shared_tokens_complete_while_another_metric_is_selected(activity_page, days):
    today = datetime.now(UTC).date().isoformat()
    states = run_page(
        activity_page(days),
        [
            ["metric", "sessions"],
            ["resolve", token_data(today)],
            ["metric", "tokens"],
            ["hover", "tokens"],
            ["metric", "prompts"],
            ["view", "tokens"],
        ],
    )
    assert states[0]["metric"] == "tokens" and states[0]["kpi"] == "…" and not states[0]["ready"]
    assert states[2]["visible"] == ["sessions"]
    done = states[4]
    assert done["kpi"] == done["total"] == "1.6k"
    assert done["ready"]
    tokens = done["charts"]["tokens"]
    assert tokens["values"] == [0] * (days - 1) + [1600]
    assert [int(row[1]) for row in tokens["rows"]] == tokens["values"]
    assert tokens["heights"][-1] == "100%"
    assert tokens["ticks"] == ["1.6k", "800", "0"]
    assert "1600 tokens" in tokens["tooltip"]
    assert "tokens" in tokens["caption"] and "Tokens per day" in tokens["aria"]
    assert states[-1]["visible"] == ["prompts"] and states[-1]["view"] == "tokens"
    assert states[-1]["requests"].count(f"/api/me/stats/tokens?days={days}") == 1


@pytest.mark.parametrize("metric", ["sessions", "tokens", "prompts"])
def test_history_and_range_links_preserve_two_independent_selections(activity_page, metric):
    states = run_page(
        activity_page(),
        [
            ["metric", metric],
            ["view", "tokens"],
            ["back"],
            ["back"],
            ["forward"],
            ["forward"],
        ],
        query="&view=sessions&rhythm=invalid",
    )
    for index in (1, 2, 3, 5, 6):
        assert states[index]["metric"] == metric
        assert all(f"rhythm={metric}" in link for link in states[index]["links"])
    assert states[4]["metric"] == "tokens"
    assert states[3]["view"] == "sessions"
    assert states[6]["view"] == "tokens"
    assert all("view=tokens" in link for link in states[6]["links"])


@pytest.mark.parametrize(
    "query, expected",
    [
        ("", "tokens"),
        ("&rhythm=bad", "tokens"),
        ("&rhythm=prompts", "prompts"),
        ("&rhythm=sessions", "sessions"),
        ("&rhythm=tokens", "tokens"),
    ],
)
def test_bookmark_selects_rhythm_independently(activity_page, query, expected):
    state = run_page(activity_page(query="&view=tokens"), [], query="&view=tokens" + query)[0]
    assert state["metric"] == expected and state["visible"] == [expected]
    assert state["view"] == "tokens"


def test_error_and_zero_are_distinct_and_do_not_disable_other_metrics(activity_page):
    page = activity_page()
    error = run_page(page, [["reject"], ["metric", "sessions"]])
    assert error[1]["kpi"] == "—" and error[1]["note"] == "Token usage unavailable"
    assert not error[1]["ready"] and "unavailable" in error[1]["loading"]
    assert error[2]["visible"] == ["sessions"]
    zero = run_page(page, [["resolve", token_data(datetime.now(UTC).date().isoformat(), 0)]])[-1]
    assert zero["kpi"] == zero["total"] == "0" and zero["ready"]
    assert zero["charts"]["tokens"]["values"] == [0] * 30


@pytest.mark.parametrize("days", [7, 30, 90])
def test_all_daily_metrics_match_scoped_period_totals(activity_page, seeded_app, days):
    from src.db import get_system_db

    conn = get_system_db()
    start = act.period_start(days)
    for i, (user, when) in enumerate(
        [
            ("analyst1", start),
            ("analyst1", datetime.now(UTC)),
            ("analyst1", start - timedelta(seconds=1)),
            ("admin1", datetime.now(UTC)),
        ]
    ):
        conn.execute(
            """INSERT INTO usage_session_summary
            (session_file, session_id, user_id, username, started_at, ended_at, user_messages,
             input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, processor_version)
            VALUES (?, ?, ?, ?, ?, ?, 3, 800, 400, 200, 200, 2)""",
            [f"rhythm-{i}", f"rhythm-{i}", user, f"{user}@example.com", when, when],
        )
    conn.close()
    page = activity_page(days)
    response = seeded_app["client"].get(
        f"/api/me/stats/tokens?days={days}", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert response.status_code == 200
    result = run_page(page, [["resolve", response.json()]])[-1]
    assert result["kpi"] == result["total"] == "3.2k"
    for metric, total in [("sessions", 2), ("prompts", 6), ("tokens", 3200)]:
        chart = result["charts"][metric]
        assert len(chart["values"]) == days
        assert sum(chart["values"]) == total
        assert [int(row[1]) for row in chart["rows"]] == chart["values"]
        assert chart["values"][0] > 0 and chart["values"][-1] > 0


def test_tooltip_escapes_labels(activity_page):
    page = activity_page(7)
    page.select("#act-rhythm-sessions .act-chart__track")[-1]["data-label"] = "<img src=x onerror=alert(1)>"
    state = run_page(page, [["metric", "sessions"], ["hover", "sessions"]])[-1]
    tooltip = state["charts"]["sessions"]["tooltip"]
    assert "&lt;img" in tooltip and "<img" not in tooltip


@pytest.mark.parametrize("days", [7, 30, 90])
def test_failed_session_read_keeps_page_and_independent_tokens_available(activity_page, monkeypatch, days):
    from app.services import usage_stats

    def unavailable(*args, **kwargs):
        raise RuntimeError("session summary unavailable")

    monkeypatch.setattr(usage_stats, "sessions_for_user", unavailable)
    page = activity_page(days)
    assert "Sessions data unavailable" in page.select_one("#act-rhythm-sessions").text
    assert "Prompts data unavailable" in page.select_one("#act-rhythm-prompts").text
    result = run_page(page, [["resolve", token_data(datetime.now(UTC).date().isoformat())]])[-1]
    assert result["kpi"] == "1.6k" and result["ready"]
    assert len(result["charts"]["tokens"]["values"]) == days
    assert result["charts"]["sessions"] is None
    assert result["charts"]["prompts"] is None


@pytest.mark.parametrize("parameter", ["view", "tab"])
@pytest.mark.parametrize("alias", [*act._LEGACY_VIEW_ALIASES, " ToKeN ", "invalid", "__proto__"])
def test_history_matches_server_view_normalization(activity_page, parameter, alias):
    from urllib.parse import urlencode

    query = "&" + urlencode({parameter: alias, "rhythm": "prompts"})
    states = run_page(activity_page(query=query), [["view", "sessions"], ["back"]], query=query)
    assert states[-1]["view"] == act.resolve_activity_view(alias)
    assert states[-1]["metric"] == "prompts"


def test_team_labels_match_the_leaderboard_without_merging_identities(seeded_app, monkeypatch):
    from src.db import get_system_db

    conn = get_system_db()
    for i, name in enumerate(["grp_workspace_tax@example.com", "grp_finance_tax@example.org"]):
        conn.execute("INSERT INTO user_groups (id, name, is_system) VALUES (?, ?, FALSE)", [f"team-{i}", name])
        conn.execute(
            "INSERT INTO user_group_members (user_id, group_id, source) VALUES ('analyst1', ?, 'admin')", [f"team-{i}"]
        )
    conn.execute("""INSERT INTO usage_session_summary
        (session_file, session_id, user_id, username, started_at, ended_at, processor_version)
        VALUES ('team-labels', 'team-labels', 'analyst1', 'analyst@test.com', current_timestamp, current_timestamp, 2)""")
    conn.close()
    monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
    response = seeded_app["client"].get(
        "/_legacy/me/activity", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert response.status_code == 200
    page = BeautifulSoup(response.text, "html.parser")
    row = page.select_one(".act-lb-you")
    assert "Tax group" in row.text and "grp_workspace_" not in row.text
    names = page.select(".act-team__name strong")
    assert len([name for name in names if name.text == "Tax group"]) == 2
    assert {name["title"] for name in names if name.text == "Tax group"} == {
        "grp_workspace_tax@example.com",
        "grp_finance_tax@example.org",
    }


@pytest.mark.parametrize("days", [7, 30, 90])
@pytest.mark.parametrize("empty", [False, True])
def test_utc_midnight_refreshes_before_showing_tokens_for_a_different_window(activity_page, days, empty):
    page = activity_page(days, query="&rhythm=prompts&view=tokens")
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    response_date = datetime.combine(tomorrow, datetime.min.time(), UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")
    data = token_data(tomorrow.isoformat(), total=0 if empty else 1600)
    if empty:
        data["daily"] = []
    states = run_page(page, [["resolve", data, response_date]], query="&rhythm=prompts&view=tokens")
    assert states[-1]["reloads"] == 1
    assert states[-1]["url"] == states[0]["url"]
    assert states[-1]["metric"] == "prompts" and states[-1]["view"] == "tokens"
    assert not states[-1]["ready"]
    assert states[-1]["total"] == states[0]["total"]
    assert states[-1]["kpi"] == "—"


def test_same_utc_day_response_keeps_token_data_visible(activity_page):
    today = datetime.now(UTC)
    state = run_page(
        activity_page(),
        [["resolve", token_data(today.date().isoformat()), today.strftime("%a, %d %b %Y %H:%M:%S GMT")]],
    )[-1]
    assert state["reloads"] == 0
    assert state["ready"] and state["kpi"] == "1.6k"
