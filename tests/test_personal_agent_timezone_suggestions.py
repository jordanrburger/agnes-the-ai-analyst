from src.personal_agent.settings import suggest_timezones


def test_last_segment_matches_case_insensitively():
    assert suggest_timezones("prague") == ["Europe/Prague"]
    assert suggest_timezones("Europe/Prag")[0] == "Europe/Prague"
    assert suggest_timezones("New York") == ["America/New_York"]


def test_nothing_close_gives_no_suggestions():
    assert suggest_timezones("") == []
    assert suggest_timezones("zzzqq") == []
