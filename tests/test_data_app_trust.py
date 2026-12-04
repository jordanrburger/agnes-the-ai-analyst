"""An app tells Agnes whether a month's data can be trusted (the app page's Old data bar and Not ready stop read it)."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from src.data_apps import views_service
from src.data_apps.views import ViewsError, parse_views_file

CHECK = {
    "name": "get-data-trust",
    "description": "Whether the month's data can be trusted.",
    "method": "POST",
    "path": "/api/agent/data-trust",
    "read_only": True,
    "parameters": [{"name": "period", "type": "string", "required": True}],
}
WRITE = {**CHECK, "name": "certify", "path": "/api/agent/certify", "read_only": False}
TABS = [
    {"id": "income", "label": "Income statement", "path": "/income"},
    {"id": "closing", "label": "Month-end close", "path": "/closing"},
    {"id": "sources", "label": "Data sources", "path": "/sources"},
]
TRUST = {
    "action": "get-data-trust",
    "period_parameter": "period",
    "period_format": "YYYYMM",
    "tabs": ["income"],
    "month_parameter": "month",
    "details_tab": "closing",
    "sources_tab": "sources",
    "labels": {"ACME_CZ_01": "ACME Czechia", "ACME_DE_01": "ACME Germany"},
    "currency": "CZK",
}


def _file(trust, actions=(CHECK, WRITE)) -> str:
    return json.dumps(
        {
            "views": [{"name": "orders", "sql": "SELECT 1 AS n"}],
            "tabs": TABS,
            "actions": list(actions),
            "identity_headers": {"x-user-code": "{email}"},
            "trust": trust,
        }
    )


def test_an_app_declares_its_data_check_and_the_pages_it_covers():
    trust = parse_views_file(_file(TRUST)).trust
    assert trust is not None
    assert trust.action == "get-data-trust" and trust.tabs == ("income",)
    assert trust.label("ACME_CZ_01") == "ACME Czechia" and trust.label("OTHER") == "OTHER"
    # The page learns which pages, which parameter carries the month and where to send people; labels stay server-side.
    assert trust.public() == {
        "tabs": ["income"],
        "month_parameter": "month",
        "details_tab": "closing",
        "sources_tab": "sources",
    }
    assert parse_views_file(_file(None)).trust is None


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"action": "nope"}, "trust_action_unknown"),
        ({"action": "certify"}, "trust_action_not_read_only"),
        ({"period_parameter": "month"}, "trust_parameter_mismatch"),
        ({"period_format": "Q"}, "trust_invalid"),
        ({"tabs": ["cash"]}, "trust_tab_unknown"),
        ({"tabs": ["income", "closing"]}, "trust_invalid"),
        ({"details_tab": "cash"}, "trust_tab_unknown"),
        ({"currency": "Kč"}, "trust_invalid"),
        ({"labels": {"A": ""}}, "trust_invalid"),
        ({"extra": 1}, "trust_invalid"),
    ],
)
def test_a_check_agnes_cant_run_is_refused_when_the_app_syncs(change, code):
    with pytest.raises(ViewsError) as raised:
        parse_views_file(_file({**TRUST, **change}))
    assert raised.value.code == code


def _trust():
    trust = parse_views_file(_file(TRUST)).trust
    assert trust is not None
    return trust


def test_old_tables_are_named_in_words():
    shaped = views_service.trust_shape(
        {
            "verdict": "stale",
            "reason": "journal not imported within the last 36 hours.",
            "tables": [
                {"key": "journal", "last_import": "2026-12-01T04:00:00Z", "stale": True},
                {"key": "balance_sheet", "last_import": "2026-12-03T04:00:00Z", "stale": False},
            ],
            "data_version": {"present": True, "missing_subunits": [], "versions": [{"subunit": "ACME_CZ_01"}]},
            "failed_checks": [],
            "source": {"freshness_measured": True},
        },
        _trust(),
    )
    assert shaped == {
        "verdict": "stale",
        "stale_tables": [{"key": "journal", "label": "Journal", "last_import": "2026-12-01T04:00:00Z"}],
        "missing": [],
        "no_data": False,
        "failed_count": 0,
        "reasons": [],
        "freshness_measured": True,
    }


def test_failed_checks_become_plain_sentences_with_company_names_and_money():
    shaped = views_service.trust_shape(
        {
            "verdict": "blocked",
            "reason": "4 data-quality checks failed: ACME_CZ_01 (difference 12400.5, status unbalanced) and 3 more.",
            "tables": [],
            "data_version": {"present": True, "missing_subunits": [], "versions": [{"subunit": "ACME_CZ_01"}]},
            "failed_checks": [
                {"source": "trial_balance", "check": "ACME_CZ_01", "detail": "difference -12,400.5, status unbalanced"},
                {"source": "completeness", "check": "invoices", "detail": "14 missing of 220, status incomplete"},
                {"source": "score", "check": "bank_feed", "detail": "Bank import ran late"},
                {"source": "score", "check": "fx_rates", "detail": "Rates missing"},
            ],
        },
        _trust(),
    )
    assert shaped is not None
    assert shaped["failed_count"] == 4
    assert shaped["reasons"] == [
        "ACME Czechia: the trial balance is off by Kč12,400.",
        "14 of 220 expected invoices are missing.",
        "Bank feed: Bank import ran late",
    ]
    assert "reason" not in shaped  # the app's agent-facing text is never passed on
    other = views_service.trust_shape(
        {"verdict": "blocked", "failed_checks": [{"source": "custom", "check": "fx_rates", "detail": "x 0.62 < 0.8"}]},
        _trust(),
    )
    assert other is not None and other["reasons"] == ["Fx rates check failed."]  # only the app's own score text is shown


def test_missing_books_name_the_companies():
    shaped = views_service.trust_shape(
        {
            "verdict": "blocked",
            "tables": [],
            "data_version": {
                "present": True,
                "missing_subunits": ["ACME_DE_01", "ACME_XX_01"],
                "versions": [{"subunit": "ACME_DE_01", "version": ""}],
            },
            "failed_checks": [],
        },
        _trust(),
    )
    assert shaped is not None
    assert shaped["missing"] == [
        {"entity": "ACME_DE_01", "label": "ACME Germany"},
        {"entity": "ACME_XX_01", "label": "ACME_XX_01"},
    ]
    assert shaped["no_data"] is False
    nothing = views_service.trust_shape(
        {"verdict": "blocked", "data_version": {"present": False, "missing_subunits": [], "versions": []}}, _trust()
    )
    assert nothing is not None and nothing["no_data"] is True


@pytest.mark.parametrize("body", [{"verdict": "maybe"}, {"rows": []}, "ok", None])
def test_an_answer_outside_the_shape_is_refused(body):
    assert views_service.trust_shape(body, _trust()) is None


def test_odd_fields_from_the_app_are_dropped_not_crashed_on():
    shaped = views_service.trust_shape({"verdict": "blocked", "failed_checks": 3, "tables": "x"}, _trust())
    assert shaped is not None and shaped["failed_count"] == 0 and shaped["stale_tables"] == []


def test_an_amount_in_another_format_is_not_guessed():
    shaped = views_service.trust_shape(
        {"verdict": "blocked", "failed_checks": [{"source": "trial_balance", "check": "ACME_CZ_01", "detail": "difference 1.234,56"}]},
        _trust(),
    )
    assert shaped is not None and shaped["reasons"] == ["ACME Czechia: the trial balance doesn't balance."]


def _runner(body, calls=None):
    def run(row, action, parameters, caller, *, declaration, require_read_only):
        if calls is not None:
            calls.append((action, parameters, caller, require_read_only))
        return {"ok": True, "truncated": False, "status_code": 200, "body": body}, SimpleNamespace(kind="person")

    return run


OK = {"verdict": "ok", "tables": [], "data_version": {"present": True, "versions": [{"subunit": "A"}]}}


def test_agnes_asks_the_app_for_the_month_in_its_own_format_and_as_the_person():
    declaration = parse_views_file(_file(TRUST))
    calls: list = []
    out, identity = views_service.read_trust(
        {"slug": "fin"}, "2026-11", "income", "person", declaration=declaration, runner=_runner(OK, calls)
    )
    assert calls == [("get-data-trust", {"period": "202611"}, "person", True)]
    assert out["applies"] is True and out["verdict"] == "ok" and out["period"] == "2026-11"
    assert out["details_tab"] == "closing" and out["sources_tab"] == "sources"
    assert identity is not None


def test_a_page_the_check_doesnt_cover_isnt_asked_about():
    declaration = parse_views_file(_file(TRUST))
    calls: list = []
    out, identity = views_service.read_trust(
        {"slug": "fin"}, "2026-11", "closing", "person", declaration=declaration, runner=_runner(OK, calls)
    )
    assert calls == [] and identity is None
    assert out == {
        "app": "fin",
        "period": "2026-11",
        "applies": False,
        "details_tab": "closing",
        "sources_tab": "sources",
    }


def test_without_a_month_the_check_asks_about_the_month_being_closed():
    assert views_service.default_trust_period(date(2026, 12, 3)) == "2026-11"
    assert views_service.default_trust_period(date(2027, 1, 2)) == "2026-12"


@pytest.mark.parametrize(
    ("trust", "period", "body", "code"),
    [
        (None, "2026-11", OK, "trust_not_declared"),
        (TRUST, "November", OK, "period_invalid"),
        (TRUST, "2026-13", OK, "period_invalid"),
        (TRUST, "2026-11", {"rows": []}, "trust_unavailable"),
    ],
)
def test_a_check_the_app_cant_give_is_an_error_not_a_guess(trust, period, body, code):
    declaration = parse_views_file(_file(trust))
    with pytest.raises(views_service.ViewAccessError) as raised:
        views_service.read_trust({"slug": "fin"}, period, "income", "p", declaration=declaration, runner=_runner(body))
    assert raised.value.code == code
