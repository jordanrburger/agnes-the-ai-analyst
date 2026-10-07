"""GET /api/admin/requests/summary — the queue's read model.

Counts and links come from the same resolvers as the /admin overview cards,
so the page and the cards cannot disagree."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.web import admin_signals
from app.web.admin_signals import REQUEST_SIGNAL_LABELS, Signal, SignalSpec


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _rigged(monkeypatch, outcomes: dict):
    """Replace the resolvers of the request-like signals with canned outcomes."""
    specs = []
    for spec in admin_signals.ADMIN_SIGNALS:
        if spec.key in outcomes:
            outcome = outcomes[spec.key]
            specs.append(
                SignalSpec(
                    key=spec.key,
                    title=spec.title,
                    zone=spec.zone,
                    severity=spec.severity,
                    resolve=(outcome if callable(outcome) else (lambda o=outcome: o)),
                )
            )
        else:
            specs.append(spec)
    monkeypatch.setattr(admin_signals, "ADMIN_SIGNALS", specs)


def test_requires_admin(seeded_app):
    c = seeded_app["client"]
    assert c.get("/api/admin/requests/summary").status_code in (401, 403)
    assert c.get("/api/admin/requests/summary", headers=_auth(seeded_app["analyst_token"])).status_code == 403


def test_reports_each_waiting_type_with_the_signals_count_and_href(seeded_app, monkeypatch):
    oldest = datetime(2026, 10, 3, 8, 0, tzinfo=timezone.utc)
    _rigged(
        monkeypatch,
        {
            "store_submissions": Signal(
                count=2, href="/admin/store/submissions?status=blocked_inline", blurb="", oldest_at=oldest
            ),
            "agent_share_requests": Signal(count=3, href="/admin/requests", blurb=""),
            "memory_items": Signal(count=1, href="/admin/corporate-memory", blurb=""),
            "store_verification": None,
            "studio_suggestions": None,
            # Not a request: must never appear here.
            "ungranted_plugins": Signal(count=9, href="/admin/access", blurb=""),
        },
    )
    r = seeded_app["client"].get("/api/admin/requests/summary", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 6
    by_key = {t["key"]: t for t in body["types"]}
    assert set(by_key) == {"store_submissions", "agent_share_requests", "memory_items"}
    assert by_key["store_submissions"] == {
        "key": "store_submissions",
        "label": "Submissions to review",
        "count": 2,
        "oldest_at": "2026-10-03T08:00:00+00:00",
        "href": "/admin/store/submissions?status=blocked_inline",
    }
    assert by_key["memory_items"]["oldest_at"] is None
    assert by_key["agent_share_requests"]["href"] == "/admin/requests"


def test_total_is_zero_when_nothing_waits(seeded_app, monkeypatch):
    _rigged(monkeypatch, {key: None for key in REQUEST_SIGNAL_LABELS})
    r = seeded_app["client"].get("/api/admin/requests/summary", headers=_auth(seeded_app["admin_token"]))
    assert r.json() == {"total": 0, "types": []}


def test_a_failing_resolver_is_left_out_instead_of_breaking_the_page(seeded_app, monkeypatch):
    def boom():
        raise RuntimeError("repo down")

    _rigged(
        monkeypatch,
        {
            "store_submissions": boom,
            "memory_items": Signal(count=1, href="/admin/corporate-memory", blurb=""),
            "agent_share_requests": None,
            "store_verification": None,
            "studio_suggestions": None,
        },
    )
    r = seeded_app["client"].get("/api/admin/requests/summary", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    assert [t["key"] for t in r.json()["types"]] == ["memory_items"]


@pytest.mark.parametrize("key", sorted(REQUEST_SIGNAL_LABELS))
def test_every_request_type_is_a_declared_needs_you_signal(key):
    spec = next((s for s in admin_signals.ADMIN_SIGNALS if s.key == key), None)
    assert spec is not None, f"{key} is labelled as a request but is not an admin signal"
    assert spec.zone == admin_signals.ZONE_NEEDS_YOU
    assert spec.severity == "action"
