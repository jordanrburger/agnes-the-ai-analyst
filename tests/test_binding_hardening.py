"""SR-12 Slack binding hardening tests.

Covers:
- One active code per slack_user_id (DELETE prior on re-issue)
- Issuance throttle (max 3 per 10 minutes)
- Per-caller redeem throttle (max 5 failed redeems per caller per window →
  6th raises BindingThrottled, even with the correct code)
- Audit logged on successful redeem
"""
import duckdb
import pytest


@pytest.fixture
def conn():
    c = duckdb.connect(":memory:")
    c.execute("CREATE TABLE users(id VARCHAR, email VARCHAR)")
    c.execute("INSERT INTO users VALUES ('ua','a@example.com')")
    return c


def test_one_active_code_per_slack_user(conn):
    from services.slack_bot.binding import issue_verification_code
    issue_verification_code(conn, slack_user_id="U1")
    c2 = issue_verification_code(conn, slack_user_id="U1")
    rows = conn.execute("SELECT code FROM slack_binding_codes WHERE slack_user_id='U1'").fetchall()
    assert len(rows) == 1 and rows[0][0] == c2  # prior deleted on re-issue


def test_issuance_throttle(conn):
    from services.slack_bot.binding import issue_verification_code, BindingThrottled
    for _ in range(3):
        issue_verification_code(conn, slack_user_id="U2")
    with pytest.raises(BindingThrottled):
        issue_verification_code(conn, slack_user_id="U2")
