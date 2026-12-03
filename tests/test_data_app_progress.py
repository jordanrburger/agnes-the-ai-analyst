"""An app tells Agnes how far along a report is for a month (Home's close card reads it)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.data_apps import views_service
from src.data_apps.views import ViewsError, parse_views_file

STATUS = {
    "name": "get-close-progress",
    "description": "How far along the month-end close is.",
    "method": "POST",
    "path": "/api/agent/close-progress",
    "read_only": True,
    "parameters": [{"name": "period", "type": "string", "required": True}],
}
WRITE = {**STATUS, "name": "certify", "path": "/api/agent/certify", "read_only": False}


def _file(progress, actions=(STATUS, WRITE)) -> str:
    return json.dumps(
        {
            "views": [{"name": "orders", "sql": "SELECT 1 AS n"}],
            "actions": list(actions),
            "identity_headers": {"x-user-code": "{email}"},
            "progress": progress,
        }
    )


def test_an_app_declares_which_read_action_reports_a_reports_progress():
    declaration = parse_views_file(
        _file(
            [
                {
                    "report": "close",
                    "action": "get-close-progress",
                    "period_parameter": "period",
                    "period_format": "YYYYMM",
                }
            ]
        )
    )
    progress = declaration.get_progress("close")
    assert progress is not None and progress.action == "get-close-progress" and progress.period_format == "YYYYMM"
    assert declaration.get_progress("cash_flow") is None


@pytest.mark.parametrize(
    ("entry", "code"),
    [
        ({"report": "close", "action": "nope", "period_parameter": "period"}, "progress_action_unknown"),
        ({"report": "close", "action": "certify", "period_parameter": "period"}, "progress_action_not_read_only"),
        (
            {"report": "close", "action": "get-close-progress", "period_parameter": "month"},
            "progress_parameter_mismatch",
        ),
        (
            {"report": "close", "action": "get-close-progress", "period_parameter": "period", "period_format": "Q"},
            "progress_invalid",
        ),
        ({"report": "Close!", "action": "get-close-progress", "period_parameter": "period"}, "progress_invalid"),
    ],
)
def test_a_progress_agnes_cant_run_is_refused_when_the_app_syncs(entry, code):
    with pytest.raises(ViewsError) as raised:
        parse_views_file(_file([entry]))
    assert raised.value.code == code


GOOD = {
    "total": 6,
    "unit": "companies",
    "counts": {"done": 2, "ready": 0, "open": 1, "blocked": 3},
    "labels": {"done": "Certified", "ready": "Ready to certify", "open": "To decide", "blocked": "Blocked"},
    "to_decide": 3,
}


def test_the_apps_answer_is_kept_only_in_the_agreed_shape():
    assert views_service.progress_shape(GOOD) == {**GOOD, "items": []}
    assert views_service.progress_shape({**GOOD, "counts": {"done": 7}}) is None  # more done than there are
    assert views_service.progress_shape({**GOOD, "counts": {"finished": 1}}) is None
    assert views_service.progress_shape({**GOOD, "total": "6"}) is None
    long = views_service.progress_shape({**GOOD, "labels": {"done": "x" * 80, "nope": "y"}})
    assert long is not None and long["labels"] == {"done": "x" * 30}


def test_agnes_asks_the_app_for_the_month_in_its_own_format_and_as_the_person():
    declaration = parse_views_file(
        _file(
            [
                {
                    "report": "close",
                    "action": "get-close-progress",
                    "period_parameter": "period",
                    "period_format": "YYYYMM",
                }
            ]
        )
    )
    calls = []

    def runner(row, action, parameters, caller, *, declaration, require_read_only):
        calls.append((action, parameters, caller, require_read_only))
        return {"ok": True, "truncated": False, "status_code": 200, "body": GOOD}, SimpleNamespace(kind="person")

    out, _ = views_service.read_progress(
        {"slug": "fin"}, "close", "2026-11", "person", declaration=declaration, runner=runner
    )
    assert calls == [("get-close-progress", {"period": "202611"}, "person", True)]
    assert out["total"] == 6 and out["report"] == "close" and out["period"] == "2026-11"


@pytest.mark.parametrize(
    ("report", "period", "body", "code"),
    [
        ("cash_flow", "2026-11", GOOD, "progress_not_declared"),
        ("close", "November", GOOD, "period_invalid"),
        ("close", "2026-11", {"rows": []}, "progress_unavailable"),
    ],
)
def test_a_progress_the_app_cant_give_is_an_error_not_a_guess(report, period, body, code):
    declaration = parse_views_file(
        _file([{"report": "close", "action": "get-close-progress", "period_parameter": "period"}])
    )

    def runner(*_a, **_k):
        return {"ok": True, "truncated": False, "status_code": 200, "body": body}, SimpleNamespace(kind="person")

    with pytest.raises(views_service.ViewAccessError) as raised:
        views_service.read_progress({"slug": "fin"}, report, period, "p", declaration=declaration, runner=runner)
    assert raised.value.code == code


def test_each_item_keeps_its_state_and_owner_only_when_plain():
    shaped = views_service.progress_shape(
        {
            **GOOD,
            "items": [
                {"entity": "ACME-CZ", "state": "blocked", "owner": {"name": " Ada  Owner ", "email": "ada@example.com"}},
                {"entity": "ACME-DE", "state": "done", "owner": {"name": "Bo", "email": "not an email"}},
                {"entity": "ACME-UK", "state": "finished"},
                {"entity": "", "state": "open"},
                "nope",
            ],
        }
    )
    assert shaped is not None
    assert shaped["items"] == [
        {"entity": "ACME-CZ", "state": "blocked", "owner": {"name": "Ada Owner", "email": "ada@example.com"}},
        {"entity": "ACME-DE", "state": "done", "owner": {"name": "Bo", "email": None}},
    ]
