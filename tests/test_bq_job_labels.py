import re
from connectors.bigquery.labels import build_bq_job_labels
from app.auth.scheduler_token import SCHEDULER_USER_EMAIL

_LABEL_VALUE_RE = re.compile(r"^[a-z0-9_-]{0,63}$")


def test_uppercase_and_dots_are_sanitized():
    labels = build_bq_job_labels({"email": "First.Last@Example.COM"}, "query", "dev")
    assert labels["user_id"] == "first_last"
    assert _LABEL_VALUE_RE.match(labels["user_id"])


def test_long_value_truncated_to_63():
    labels = build_bq_job_labels({"email": "x" * 100 + "@example.com"}, "query", "dev")
    assert len(labels["user_id"]) == 63


def test_scheduler_user_omits_user_id():
    labels = build_bq_job_labels({"email": SCHEDULER_USER_EMAIL}, "sync", "production")
    assert "user_id" not in labels
    assert labels["agent_name"] == "sync"


def test_empty_environment_omitted():
    labels = build_bq_job_labels({"email": "a@b.com"}, "query", "")
    assert "environment" not in labels


def test_all_values_match_bq_grammar():
    labels = build_bq_job_labels({"email": "weird+user.name@x.com"}, "hy brid!", "Prod/Env")
    for k, v in labels.items():
        assert _LABEL_VALUE_RE.match(v), f"{k}={v!r} not BQ-valid"
    assert len(labels) <= 64


def test_non_dict_user_drops_only_the_user_id_label():
    # A non-dict user used to raise inside client_kind_from_user / .get() and
    # take the whole label set down with it via the totality guard. Identity
    # resolution is total now: no user_id, every other label survives.
    labels = build_bq_job_labels(["not", "a", "dict"], "query", "dev")
    assert "user_id" not in labels
    assert labels["workload_type"] == "agnes"
    assert labels["agent_name"] == "query"


def test_totality_guard_still_returns_empty_on_internal_error():
    class Explodes:
        def __bool__(self):
            raise RuntimeError("boom")

    assert build_bq_job_labels(Explodes(), "query", "dev") == {}



# ---------------------------------------------------------------------------
# Restricted principals (V1d). A frozen principal has no `.get`; reaching for
# one inside `_user_id_label` hit `build_bq_job_labels`' totality guard and
# dropped EVERY label, leaving the job unattributable in the billing export.
# ---------------------------------------------------------------------------


def test_agent_principal_labels_the_owner():
    """An agent runs on its owner's behalf (intersection-narrowed), so its BQ
    spend is attributed to the owner — same rule as `identity_for_audit`."""
    from app.auth.session_principal import AgentPrincipal

    p = AgentPrincipal(
        session_id="chat_1",
        agent_id="ag_1",
        owner_user_id="u1",
        owner_email="pcernik@example.com",
        intersection={},
    )
    labels = build_bq_job_labels(p, "scan", "dev")
    assert labels["user_id"] == "pcernik"
    assert labels["workload_type"] == "agnes"
    assert labels["agent_name"] == "scan"
    assert labels["environment"] == "dev"


def test_session_principal_keeps_every_label_but_user_id():
    """A co-session has several live participants, so it reports no single
    identity — but the job must still carry workload/agent/environment."""
    from app.auth.session_principal import SessionPrincipal

    p = SessionPrincipal("chat_ab12", ["ua", "ub"], ["a@example.com", "b@example.com"], {})
    labels = build_bq_job_labels(p, "scan", "dev")
    assert "user_id" not in labels
    assert labels["workload_type"] == "agnes"
    assert labels["agent_name"] == "scan"
    assert labels["environment"] == "dev"
