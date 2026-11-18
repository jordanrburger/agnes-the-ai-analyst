from datetime import UTC, date, datetime, timedelta

from src.session_analysis import history


def test_range_weeks_follow_launch_and_first_conversation():
    now = datetime(2026, 11, 18, 12, tzinfo=UTC)
    first = now - timedelta(days=60)
    assert history.range_weeks("4w", until=now, launch=None, first_conversation=first) == 4
    assert history.range_weeks("3m", until=now, launch=None, first_conversation=first) == 13
    assert history.range_weeks("all", until=now, launch=date(2026, 11, 1), first_conversation=first) == 9
    assert history.range_weeks("launch", until=now, launch=date(2026, 11, 1), first_conversation=first) == 3
    assert history.range_weeks("launch", until=now, launch=None, first_conversation=None) == 4


def test_weekly_series_is_oldest_first_and_marks_small_samples():
    now = datetime(2026, 11, 18, tzinfo=UTC)
    series = history.weekly_series(
        {0: {"conversations": 12, "people": 3, "succeeded": 9}, 2: {"conversations": 2, "people": 1, "succeeded": 0}},
        until=now,
        weeks=3,
    )
    assert [week["conversations"] for week in series] == [2, 0, 12]
    assert [week["small_sample"] for week in series] == [True, True, False]
    assert series[-1]["until"] == now and series[-1]["success_rate"] == 0.75


def _payload(themes):
    return history.build_snapshot_payload(
        as_of=datetime(2026, 11, 18, tzinfo=UTC),
        since=None,
        launch={"date": None, "source": None},
        adoption={"conversations": sum(t["conversations"] for t in themes), "people": 2, "succeeded": 1},
        recent_adoption={"conversations": 0, "people": 0, "succeeded": 0},
        themes=themes,
        recent_themes=[],
    )


def test_compare_never_maps_a_changed_theme_onto_another():
    before = _payload([{"node_id": "a", "name": "Billing", "conversations": 4, "users": 2, "succeeded": 1}])
    after = _payload(
        [
            {"node_id": "b", "name": "Billing questions", "conversations": 9, "users": 3, "succeeded": 6},
            {"node_id": "c", "name": "Empty", "conversations": 0, "users": 0, "succeeded": 0},
        ]
    )
    compared = history.compare_payloads(before, after)
    assert [(row["theme_id"], row["status"]) for row in compared["themes"]] == [("b", "new"), ("a", "gone")]
    assert compared["adoption"]["conversations_change"] == 5


def test_exports_carry_counts_and_neutralise_formula_names():
    snapshot = {
        "label": None,
        "taken_at": datetime(2026, 11, 18, tzinfo=UTC),
        "backdated": True,
        "payload": _payload([{"node_id": "a", "name": "=SUM(A1)", "conversations": 4, "users": 2, "succeeded": 1}]),
    }
    csv_text = history.render_csv(snapshot)
    assert csv_text.splitlines()[2].startswith("a,'=SUM(A1),4,2,1,0.25,true")
    markdown = history.render_markdown(snapshot)
    assert "Back-dated" in markdown and "25% (small sample)" in markdown
