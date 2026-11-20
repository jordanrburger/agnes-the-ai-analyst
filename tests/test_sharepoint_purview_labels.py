from __future__ import annotations

import asyncio
from typing import List

import httpx
import pytest

from connectors.sharepoint import graph_client
from connectors.sharepoint import purview_labels as pl

LABEL = "11111111-2222-3333-4444-555555555555"
OTHER = "66666666-7777-8888-9999-000000000000"


def _error(code: str) -> dict:
    return {"error": {"code": code, "message": "m"}}


@pytest.mark.parametrize(
    "status, body, outcome",
    [
        (200, {"@odata.context": "c", "labels": []}, pl.LabelOutcome.NO_LABEL),
        (
            200,
            {"labels": [{"sensitivityLabelId": LABEL, "assignmentMethod": "standard", "tenantId": "t"}]},
            pl.LabelOutcome.LABELLED,
        ),
        (200, {"value": []}, pl.LabelOutcome.ERROR),
        (415, _error("notSupported"), pl.LabelOutcome.UNREADABLE_ENCRYPTED),
        (415, _error("unsupportedMediaType"), pl.LabelOutcome.UNSUPPORTED_TYPE),
        (415, _error("somethingNew"), pl.LabelOutcome.ERROR),
        (423, _error("fileDoubleKeyEncrypted"), pl.LabelOutcome.UNREADABLE_ENCRYPTED),
        (423, _error("fileDecryptionDeferred"), pl.LabelOutcome.UNREADABLE_ENCRYPTED),
        (403, _error("accessDenied"), pl.LabelOutcome.FORBIDDEN),
        (404, _error("itemNotFound"), pl.LabelOutcome.NOT_FOUND),
        (429, None, pl.LabelOutcome.THROTTLED),
        (503, None, pl.LabelOutcome.ERROR),
        (None, None, pl.LabelOutcome.ERROR),
    ],
)
def test_classify_measured_responses(status, body, outcome):
    assert pl.classify(status, body) is outcome


def _settings(mode, excluded=(LABEL,), on_unreadable="keep"):
    return pl.LabelFilterSettings(
        mode=mode,
        excluded_label_ids=frozenset(excluded),
        connection_ids=frozenset(),
        max_reads_per_run=0,
        on_unreadable=on_unreadable,
    )


def _reading(outcome, labels=()):
    return pl.Reading(outcome, 200, "", tuple(labels), 1)


D = pl.LabelDecision
O = pl.LabelOutcome


@pytest.mark.parametrize(
    "mode, on_unreadable, outcome, labels, expected",
    [
        ("off", "skip", O.LABELLED, (LABEL,), D.KEEP),
        ("off", "skip", O.THROTTLED, (), D.KEEP),
        ("audit", "keep", O.LABELLED, (LABEL,), D.AUDIT_ONLY),
        ("audit", "keep", O.LABELLED, (OTHER,), D.KEEP),
        ("audit", "keep", O.NO_LABEL, (), D.KEEP),
        ("audit", "keep", O.UNREADABLE_ENCRYPTED, (), D.KEEP),
        ("audit", "skip", O.UNREADABLE_ENCRYPTED, (), D.AUDIT_ONLY),
        ("audit", "skip", O.ERROR, (), D.KEEP),
        ("enforce", "keep", O.LABELLED, (LABEL,), D.SKIP_LABEL),
        ("enforce", "keep", O.LABELLED, (OTHER, LABEL), D.SKIP_LABEL),
        ("enforce", "keep", O.LABELLED, (OTHER,), D.KEEP),
        ("enforce", "keep", O.NO_LABEL, (), D.KEEP),
        ("enforce", "keep", O.UNSUPPORTED_TYPE, (), D.KEEP),
        ("enforce", "keep", O.UNREADABLE_ENCRYPTED, (), D.KEEP),
        ("enforce", "skip", O.UNREADABLE_ENCRYPTED, (), D.SKIP_UNREADABLE),
        ("enforce", "keep", O.THROTTLED, (), D.SKIP_UNREAD),
        ("enforce", "keep", O.ERROR, (), D.SKIP_UNREAD),
        ("enforce", "skip", O.FORBIDDEN, (), D.SKIP_UNREAD),
        ("enforce", "keep", O.NOT_FOUND, (), D.SKIP_UNREAD),
    ],
)
def test_decide(mode, on_unreadable, outcome, labels, expected):
    assert pl.decide(_settings(mode, on_unreadable=on_unreadable), _reading(outcome, labels)) is expected


def test_an_empty_excluded_list_excludes_nothing_even_under_enforce():
    assert pl.decide(_settings("enforce", excluded=()), _reading(O.LABELLED, (LABEL,))) is D.KEEP


@pytest.mark.parametrize(
    "patch, valid",
    [
        ({"mode": "enforce", "excluded_label_ids": [LABEL], "max_reads_per_run": 0, "on_unreadable": "skip"}, True),
        ({"mode": "block"}, False),
        ({"excluded_label_ids": ["not-a-guid"]}, False),
        ({"excluded_label_ids": LABEL}, False),
        ({"max_reads_per_run": -1}, False),
        ({"max_reads_per_run": True}, False),
        ({"on_unreadable": "drop"}, False),
        ({"connection_ids": [""]}, False),
        ({"mode": "enforce", "max_reads_per_run": 10}, False),
        ({"mode": "audit", "max_reads_per_run": 10}, True),
        ({"mode": None, "max_reads_per_run": None, "on_unreadable": None, "excluded_label_ids": None}, True),
        ({"mode": "enforce", "max_reads_per_run": None}, True),
    ],
)
def test_validate_label_filter_patch(patch, valid):
    assert (pl.validate_label_filter_patch(patch) == []) is valid


class _Auth:
    def __init__(self):
        self.refreshed: List[str] = []

    async def token(self):
        return "tok-new" if self.refreshed else "tok-old"

    async def refresh_stale(self, observed):
        self.refreshed.append(observed)
        return "tok-new"


def _wire(monkeypatch, responses):
    calls: List[httpx.Request] = []
    queue = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return next(queue)

    monkeypatch.setattr(graph_client, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return calls


async def _no_sleep(_seconds):
    return None


def test_read_labels_retries_throttling_then_reads_and_refreshes_a_stale_token_once(monkeypatch):
    calls = _wire(
        monkeypatch,
        [
            httpx.Response(401, json=_error("InvalidAuthenticationToken")),
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(200, json={"labels": [{"sensitivityLabelId": LABEL.upper()}]}),
        ],
    )
    auth = _Auth()

    reading = asyncio.run(pl.read_labels(auth, "b!d", "i1", sleep=_no_sleep))

    assert (reading.outcome, reading.label_ids) == (pl.LabelOutcome.LABELLED, (LABEL,))
    assert auth.refreshed == ["tok-old"]
    assert [c.headers["Authorization"] for c in calls] == ["Bearer tok-old", "Bearer tok-new", "Bearer tok-new"]
    assert all(c.method == "POST" and c.content == b"" for c in calls)


def test_read_labels_gives_up_on_persistent_throttling_without_raising(monkeypatch):
    calls = _wire(monkeypatch, [httpx.Response(429, headers={"Retry-After": "1"}) for _ in range(pl.MAX_READ_ATTEMPTS)])

    reading = asyncio.run(pl.read_labels(_Auth(), "b!d", "i1", sleep=_no_sleep))

    assert (reading.outcome, reading.status, len(calls)) == (pl.LabelOutcome.THROTTLED, 429, pl.MAX_READ_ATTEMPTS)


def _overlay(tmp_path, monkeypatch, label_filter):
    import yaml

    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    overlay = _state_dir() / "instance.yaml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(yaml.safe_dump({"sharepoint": {"label_filter": label_filter}}))
    reset_cache()
    return reset_cache


@pytest.mark.parametrize("mode, cap", [("audit", 5), ("enforce", 0)])
def test_the_read_cap_only_bounds_audit(tmp_path, monkeypatch, mode, cap):
    monkeypatch.setattr(pl, "use_pg", lambda: True)
    reset = _overlay(tmp_path, monkeypatch, {"mode": mode, "max_reads_per_run": 5})
    try:
        assert pl.label_filter_settings().max_reads_per_run == cap
    finally:
        reset()


@pytest.mark.parametrize("postgres, mode", [(True, "enforce"), (False, "off")])
def test_a_mode_set_by_hand_is_off_on_the_duckdb_backend(tmp_path, monkeypatch, postgres, mode):
    monkeypatch.setattr(pl, "use_pg", lambda: postgres)
    reset = _overlay(tmp_path, monkeypatch, {"mode": "enforce", "excluded_label_ids": [LABEL]})
    try:
        assert pl.label_filter_settings().mode == mode
    finally:
        reset()


class _Limiter:
    def __init__(self):
        self.acquired = 0
        self.throttles: List[float] = []

    async def acquire(self, units):
        self.acquired += units

    def on_throttle(self, wait):
        self.throttles.append(wait)


class _Stats:
    def __init__(self):
        self.counts = {}

    def add(self, **deltas):
        for key, value in deltas.items():
            self.counts[key] = self.counts.get(key, 0) + value


def test_label_reads_go_through_the_resource_unit_limiter_and_report_only_waits_they_took(monkeypatch):
    _wire(
        monkeypatch,
        [
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(429, headers={"Retry-After": "4"}),
        ],
    )
    limiter, stats = _Limiter(), _Stats()

    reading = asyncio.run(pl.read_labels(_Auth(), "b!d", "i1", sleep=_no_sleep, stats=stats, limiter=limiter))

    assert reading.outcome is pl.LabelOutcome.THROTTLED
    assert limiter.acquired == pl.MAX_READ_ATTEMPTS
    assert limiter.throttles == [2.0, 3.0, 4.0]
    assert (stats.counts["requests"], stats.counts["http_429"], stats.counts["throttle_wait_s"]) == (3, 2, 5.0)


def test_saving_a_label_filter_mode_without_postgres_is_the_typed_refusal(monkeypatch):
    from app.api import admin
    from src.repositories import RequiresPostgresBackend

    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    with pytest.raises(RequiresPostgresBackend):
        admin._validate_sharepoint_label_filter({"label_filter": {"mode": "audit"}})
    admin._validate_sharepoint_label_filter({"label_filter": {"mode": "off"}})


@pytest.mark.parametrize(
    "static, patch, postgres, refusal",
    [
        ({"mode": "audit", "max_reads_per_run": 100}, {"mode": "enforce", "max_reads_per_run": None}, True, 422),
        ({"mode": "audit", "max_reads_per_run": 100}, {"mode": "enforce"}, True, 422),
        ({"mode": "enforce"}, {"max_reads_per_run": 5}, True, 422),
        ({"mode": "audit"}, {"mode": None}, False, 501),
        ({"mode": "audit"}, {"mode": None}, True, None),
        ({"mode": "audit", "max_reads_per_run": 100}, {"mode": "off"}, False, None),
        ({"excluded_label_ids": ["not-a-guid"]}, {"mode": "off", "max_reads_per_run": None}, True, 422),
        ({}, {"mode": "audit", "max_reads_per_run": None}, True, None),
    ],
)
def test_a_label_filter_save_is_judged_on_the_config_the_reset_leaves_behind(
    tmp_path, monkeypatch, static, patch, postgres, refusal
):
    from fastapi import HTTPException

    from app.api import admin
    from app.instance_config import reset_cache
    from src.repositories import RequiresPostgresBackend

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("config.loader.load_instance_config", lambda: {"sharepoint": {"label_filter": static}})
    monkeypatch.setattr("src.repositories.use_pg", lambda: postgres)
    reset_cache()
    try:
        if refusal is None:
            admin._validate_sharepoint_label_filter({"label_filter": patch})
            return
        expected = HTTPException if refusal == 422 else RequiresPostgresBackend
        with pytest.raises(expected):
            admin._validate_sharepoint_label_filter({"label_filter": patch})
    finally:
        reset_cache()
