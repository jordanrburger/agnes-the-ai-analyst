"""The reader-host half of artifact visits, on the in-memory reader fixtures.

Exception used: a security property. This route is the one write path author
code holds (``docs/artifacts.md`` -> ART-6), so these tests pin who gets a token
and what a token can do. The state machine is in
``tests/db_pg/test_artifact_visits_pg.py``.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from html import unescape
from urllib.parse import urlencode

import pytest
from starlette.datastructures import QueryParams

from app.artifacts.reader_auth import ReaderContext, mint_data_token
from src.artifacts import engagement
from src.artifacts.secrets import mint_engagement_token, read_data_token, read_engagement_token
from src.artifacts.utm import UTM_PARAMS, build_utm_link, parse_utm
from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
_TAG = re.compile(rb'<script src="/_static/engagement\.js"[^>]*>')


class _Visits:
    def __init__(self) -> None:
        self.reports: list[dict] = []

    def report(self, **fields) -> bool:
        self.reports.append(fields)
        return True


@pytest.fixture
def visits(monkeypatch):
    fake = _Visits()
    monkeypatch.setattr("src.repositories.artifact_visits_repo", lambda: fake)
    return fake


@pytest.fixture
def measured(reader_state, monkeypatch):
    monkeypatch.setattr("src.artifacts.engagement._on_postgres", lambda: True)
    reader_state["artifact"].update(readership_enabled=True, share_generation=0)
    return reader_state


def _attr(tag: bytes, name: str) -> str:
    found = re.search(rb" " + name.encode() + rb'="([^"]*)"', tag)
    assert found is not None
    return unescape(found.group(1).decode())


def _load_token(client, query: str = "") -> str:
    tag = _TAG.search(client.get(f"/p/{SHARE}{query}").content)
    assert tag is not None
    return _attr(tag.group(0), "data-token")


def _post(client, token: str, *, share: str = SHARE, seq: int = 1, **headers):
    body = {
        "token": token,
        "seq": seq,
        "active_seconds": 12,
        "scroll_pct": 40,
        "scroll_mode": "document",
        "interacted": True,
    }
    return client.post(
        f"/p/{share}/engagement",
        content=json.dumps(body),
        headers={"content-type": "text/plain", "origin": "null", **headers},
    )


def test_only_the_measured_routes_carry_the_tag(reader_client, measured):
    for path in (f"/p/{SHARE}", f"/p/{SHARE}/v/1"):
        assert _TAG.search(reader_client.get(path).content), path
    for path in (f"/p/{SHARE}/raw", f"/p/{SHARE}/v/1?raw=1", f"/p/{SHARE}/review/frame"):
        assert not _TAG.search(reader_client.get(path).content), path
    assert reader_client.get("/_static/engagement.js").status_code == 200


def test_no_tag_with_readership_off_or_a_link_that_is_not_measured(reader_client, measured, artifacts_on):
    measured["artifact"]["readership_enabled"] = False
    assert not _TAG.search(reader_client.get(f"/p/{SHARE}").content)

    measured["artifact"]["readership_enabled"] = True
    artifacts_on["external_access"] = "deny"
    assert not engagement.link_open(measured["artifact"])


def test_no_tag_when_app_state_is_not_postgres(reader_client, measured, monkeypatch):
    monkeypatch.setattr("src.artifacts.engagement._on_postgres", lambda: False)
    assert not _TAG.search(reader_client.get(f"/p/{SHARE}").content)


def test_no_tag_past_the_token_limit(reader_client, measured, monkeypatch):
    monkeypatch.setattr("app.api.artifacts_reader._under_limit", lambda *args: False)
    assert not _TAG.search(reader_client.get(f"/p/{SHARE}").content)


@pytest.mark.parametrize("standing", [{"actor": {"id": "u1", "level": "read"}, "level": "read"}, {"read_only": True}])
def test_a_signed_in_or_view_as_reader_is_never_minted_a_token(reader_client, measured, standing):
    from app.api.artifacts_reader import _engagement_tail

    ctx = ReaderContext(artifact=measured["artifact"], **standing)

    assert _engagement_tail(ctx, object(), 1) == b""


def test_a_report_writes_only_what_the_token_says(reader_client, measured, visits):
    token = _load_token(reader_client, "?utm_content=acme-jana")

    response = _post(reader_client, token, cookie="pub_session=not-a-session")

    assert (response.status_code, response.content) == (204, b"")
    report = visits.reports[0]
    assert report["artifact_id"] == "pub_1" and report["utm"] == {"utm_content": "acme-jana"}
    assert report["visit_id"] == read_engagement_token(token)["vis"]
    assert report["version_number"] == 1 and report["active_seconds"] == 12
    assert report["started_epoch"] == read_engagement_token(token)["iat"]


def test_each_load_is_its_own_visit(reader_client, measured):
    first, second = _load_token(reader_client), _load_token(reader_client)
    assert read_engagement_token(first)["vis"] != read_engagement_token(second)["vis"]


def test_a_token_from_another_artifact_writes_nothing(reader_client, measured, visits):
    token = mint_engagement_token(
        {"id": "pub_other", "share_id": "shareB"}, visit_id="v", version_number=1, page_id=None, utm={}
    )
    assert _post(reader_client, token).status_code == 204
    same_id_other_share = mint_engagement_token(
        {"id": "pub_1", "share_id": "shareB"}, visit_id="v", version_number=1, page_id=None, utm={}
    )
    assert _post(reader_client, same_id_other_share).status_code == 204
    assert visits.reports == []


@pytest.mark.parametrize(
    "change",
    [
        {"password_epoch": 1},
        {"share_generation": 1},
        {"readership_enabled": False},
        {"visibility": "instance"},
        {"status": "trashed"},
    ],
    ids=["password_added", "link_rotated", "readership_off", "link_closed", "trashed"],
)
def test_a_change_after_mint_stops_the_writes(reader_client, measured, visits, change):
    token = _load_token(reader_client)
    measured["artifact"].update(change)

    assert _post(reader_client, token).status_code == 204

    assert visits.reports == []


def test_an_expired_but_readable_artifact_is_still_measured(reader_client, measured, visits):
    token = _load_token(reader_client)
    measured["artifact"]["expires_at"] = "2020-01-01T00:00:00+00:00"

    _post(reader_client, token)

    assert len(visits.reports) == 1


def test_a_data_token_writes_nothing_on_the_engagement_route(reader_client, measured, visits):
    data_token = mint_data_token(
        measured["artifact"],
        user_id="u1",
        queries_hash="",
        binding={"sb": "cookie", "sms": int(time.time() * 1000), "sadm": "u1"},
    )

    assert _post(reader_client, data_token).status_code == 204

    assert visits.reports == []


def test_an_engagement_token_is_not_a_data_token(reader_client, measured):
    assert read_data_token(_load_token(reader_client)) is None


def test_a_tampered_engagement_token_writes_nothing(reader_client, measured, visits):
    assert _post(reader_client, _load_token(reader_client) + "x").status_code == 204
    assert visits.reports == []


@pytest.mark.parametrize("streamed", [False, True], ids=["declared", "chunked"])
def test_an_oversized_body_writes_nothing(reader_client, measured, visits, streamed):
    token = _load_token(reader_client)
    body = json.dumps(
        {
            "token": token,
            "seq": 1,
            "active_seconds": 1,
            "scroll_pct": 1,
            "scroll_mode": "document",
            "interacted": True,
            "padding": "x" * engagement.REPORT_MAX_BYTES,
        }
    ).encode()

    content = iter([body[:2000], body[2000:]]) if streamed else body
    response = reader_client.post(f"/p/{SHARE}/engagement", content=content)

    assert (response.status_code, response.content) == (204, b"")
    assert visits.reports == []


class _StreamedRequest:
    def __init__(self, chunks: list[bytes], headers: dict[str, str] | None = None) -> None:
        self.chunks = chunks
        self.headers = headers or {}
        self.read = 0

    async def stream(self):
        for chunk in self.chunks:
            self.read += 1
            yield chunk


def test_reading_stops_at_the_chunk_that_passes_the_cap():
    from app.api.artifacts_reader import _report_body

    chunk = b"x" * 3000
    request = _StreamedRequest([chunk, chunk, chunk, chunk])

    assert asyncio.run(_report_body(request)) is None
    assert request.read == 2


def test_a_declared_oversized_body_is_never_read():
    from app.api.artifacts_reader import _report_body

    request = _StreamedRequest([b"x"], {"content-length": str(engagement.REPORT_MAX_BYTES + 1)})

    assert asyncio.run(_report_body(request)) is None
    assert request.read == 0


@pytest.mark.parametrize(
    "fields",
    [
        {"seq": 0},
        {"seq": True},
        {"seq": 1.5},
        {"active_seconds": -1},
        {"active_seconds": "12"},
        {"scroll_pct": 101},
        {"scroll_mode": "window"},
        {"interacted": 1},
        {"token": 7},
    ],
)
def test_a_malformed_report_is_dropped(fields):
    report = {
        "token": "t",
        "seq": 1,
        "active_seconds": 1,
        "scroll_pct": 1,
        "scroll_mode": "document",
        "interacted": False,
    }
    assert engagement.parse_report(json.dumps({**report, **fields}).encode()) is None


def test_a_body_that_is_not_json_is_dropped():
    assert engagement.parse_report(b"\xff not json") is None
    assert engagement.parse_report(b"[1, 2]") is None


def test_utm_first_occurrence_wins_and_bad_values_are_dropped():
    labels = parse_utm(
        QueryParams(
            [
                ("utm_source", "first"),
                ("utm_source", "second"),
                ("utm_medium", "a" * 101),
                ("utm_campaign", "line\nbreak"),
                ("utm_term", "bidi\u202e"),
                ("utm_content", "ok"),
                ("gclid", "ignored"),
            ]
        )
    )
    assert labels == {"utm_source": "first", "utm_content": "ok"}


def test_a_full_length_ordinary_label_set_survives_to_the_report(reader_client, measured, visits):
    labels = {name: name[4] * 100 for name in UTM_PARAMS}

    token = _load_token(reader_client, "?" + urlencode(labels))
    assert _post(reader_client, token).status_code == 204

    assert visits.reports[0]["utm"] == labels


def test_full_length_labels_in_any_script_keep_the_token_inside_the_report_limit():
    labels = parse_utm(QueryParams([(name, "\U0001f600" * 100) for name in UTM_PARAMS]))
    token = mint_engagement_token(
        {"id": "pub_1", "share_id": SHARE}, visit_id="v" * 36, version_number=1, page_id="p" * 40, utm=labels
    )
    assert len(token) + 120 < engagement.REPORT_MAX_BYTES


def test_a_label_with_quotes_and_control_characters_cannot_break_out_of_the_tag(reader_client, measured):
    payload = '"><script>alert(1)</script>'
    response = reader_client.get(f"/p/{SHARE}", params={"utm_source": payload, "utm_medium": "a\x00b"})

    tags = _TAG.findall(response.content)
    assert len(tags) == 1
    assert b"<script>alert" not in response.content
    assert json.loads(_attr(tags[0], "data-utm")) == {"utm_source": payload}


def test_the_home_page_redirect_keeps_only_the_labels(reader_client, measured, monkeypatch):
    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: True)
    monkeypatch.setattr("app.api.artifacts_reader.resolve_space_context", lambda request, ctx: None)

    response = reader_client.get(
        f"/p/{SHARE}/pages/home", params={"utm_content": "acme", "other": "x"}, follow_redirects=False
    )

    assert response.status_code == 302
    assert response.headers["location"] == f"/p/{SHARE}?utm_content=acme"


@pytest.mark.parametrize("space_reader", [True, False])
def test_unlocking_keeps_the_labels_whatever_the_space_reader_says(monkeypatch, space_reader):
    from app.api.artifacts_reader import _unlock_return_path

    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: space_reader)

    returned = _unlock_return_path(f"/p/{SHARE}/v/2?utm_source=a/b", SHARE)

    assert returned == f"/p/{SHARE}/v/2?utm_source=a%2Fb"
    assert _unlock_return_path("/p/other?utm_source=a", SHARE) is None


def test_a_utm_link_replaces_labels_and_keeps_the_rest():
    link = build_utm_link("https://hub.example.com/p/s?x=1&utm_term=old", {"utm_content": "acme jana"})
    assert link == "https://hub.example.com/p/s?x=1&utm_content=acme+jana"


def test_a_utm_link_refuses_labels_that_are_too_long_together():
    labels = {name: "\U0001f600" * 100 for name in UTM_PARAMS}
    with pytest.raises(ValueError, match="would lose"):
        build_utm_link("https://hub.example.com/p/s", labels)


@pytest.mark.parametrize("labels", [{}, {"utm_source": "a" * 101}, {"utm_source": "a\nb"}])
def test_a_utm_link_refuses_what_a_reader_would_drop(labels):
    with pytest.raises(ValueError):
        build_utm_link("https://hub.example.com/p/s", labels)
