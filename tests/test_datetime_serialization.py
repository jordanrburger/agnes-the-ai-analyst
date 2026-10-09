"""FastAPI default response class labels naive datetimes as UTC on the wire.

See `docs/superpowers/specs/2026-05-26-frontend-timezone-fix-design.md`.
"""

import re
from datetime import datetime, timezone, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.serialization import AgnesJSONResponse, _encode_dt

ISO_WITH_OFFSET = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+\-]\d{2}:\d{2})$"
)


def test_encode_naive_assumes_utc_emits_offset():
    assert _encode_dt(datetime(2026, 5, 26, 12, 0, 0)) == "2026-05-26T12:00:00+00:00"


def test_encode_aware_utc_keeps_offset():
    assert _encode_dt(datetime(2026, 5, 26, 12, 0, 0, tzinfo=timezone.utc)) == "2026-05-26T12:00:00+00:00"


def test_encode_aware_offset_preserves_offset():
    dt = datetime(2026, 5, 26, 15, 0, 0, tzinfo=timezone(timedelta(hours=3)))
    out = _encode_dt(dt)
    assert out.endswith("+03:00")


def test_response_renders_nested_datetimes_with_offset():
    app = FastAPI(default_response_class=AgnesJSONResponse)

    @app.get("/probe")
    def probe():
        return {
            "naive": datetime(2026, 5, 26, 12, 0, 0),
            "aware": datetime(2026, 5, 26, 12, 0, 0, tzinfo=timezone.utc),
            "nested": {"items": [{"ts": datetime(2026, 5, 26, 12, 0, 0)}]},
        }

    body = TestClient(app).get("/probe").json()
    assert body["naive"] == "2026-05-26T12:00:00+00:00"
    assert body["aware"] == "2026-05-26T12:00:00+00:00"
    assert body["nested"]["items"][0]["ts"] == "2026-05-26T12:00:00+00:00"


def test_response_passes_through_strings_unchanged():
    app = FastAPI(default_response_class=AgnesJSONResponse)

    @app.get("/probe")
    def probe():
        return {"label": "2026-05-26T12:00:00Z"}

    assert TestClient(app).get("/probe").json()["label"] == "2026-05-26T12:00:00Z"


def test_the_app_labels_naive_datetimes_as_utc(shared_app):
    from fastapi.encoders import jsonable_encoder

    assert shared_app.router.default_response_class is AgnesJSONResponse
    assert jsonable_encoder({"ts": datetime(2026, 5, 26, 12, 0, 0)}) == {"ts": "2026-05-26T12:00:00+00:00"}
