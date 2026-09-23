"""`agnes artifact feedback …` and link resolution on every artifact command.

Same :class:`FakeAPI` harness as ``tests/cli/test_artifact_cli.py`` — pure
CLI shaping, no server. Server behaviour is covered by
``tests/db_pg/test_artifact_feedback_api_pg.py``.
"""

from __future__ import annotations

import json

import httpx
import pytest

from cli.main import app
from tests.cli.test_artifact_cli import api, runner  # noqa: F401 — shared fixtures

LINK = "https://hub.example.com/p/ShareTok_123"


def _by_share(api, share: str = "ShareTok_123", pub_id: str = "PubId_456") -> None:  # noqa: F811
    api.route("GET", f"/api/artifacts/by-share/{share}", httpx.Response(200, json={"id": pub_id, "share_id": share}))


# ---------------------------------------------------------------------------
# link resolution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("https://hub.example.com/p/ShareTok_123", ("share", "ShareTok_123")),
        ("https://hub.example.com/p/ShareTok_123/v/2?x=1#invite=a.b", ("share", "ShareTok_123")),
        ("https://hub.example.com/_pub/p/ShareTok_123/export/markdown", ("share", "ShareTok_123")),
        ("https://agnes.example.com/artifacts/PubId_456", ("id", "PubId_456")),
        ("PubId_456", ("bare", "PubId_456")),
        ("  PubId_456  ", ("bare", "PubId_456")),
    ],
)
def test_parse_artifact_ref(ref, expected):
    from src.artifacts.refs import parse_artifact_ref

    assert parse_artifact_ref(ref) == expected


@pytest.mark.parametrize(
    "ref",
    ["", "a/b", "ftp://hub.example.com/p/x", "https://hub.example.com/", "https://x/artifacts/handoff", "id?x=1"],
)
def test_parse_artifact_ref_refuses_garbage(ref):
    from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

    with pytest.raises(ArtifactRefError):
        parse_artifact_ref(ref)


def test_a_reader_link_resolves_to_the_id_on_any_command(api, runner):  # noqa: F811
    _by_share(api)
    api.route("GET", "/api/artifacts/PubId_456", httpx.Response(200, json={"id": "PubId_456", "title": "T"}))

    result = runner.invoke(app, ["artifact", "show", LINK, "--json"])

    assert result.exit_code == 0, result.output
    assert [c[1] for c in api.calls] == ["/api/artifacts/by-share/ShareTok_123", "/api/artifacts/PubId_456"]


def test_a_bare_token_that_is_not_a_share_id_is_used_as_the_id(api, runner):  # noqa: F811
    api.route("GET", "/api/artifacts/PubId_456", httpx.Response(200, json={"id": "PubId_456", "title": "T"}))

    result = runner.invoke(app, ["artifact", "show", "PubId_456", "--json"])

    assert result.exit_code == 0, result.output
    assert api.calls[-1][1] == "/api/artifacts/PubId_456"


def test_a_bare_share_id_resolves_too(api, runner):  # noqa: F811
    _by_share(api)
    api.route("GET", "/api/artifacts/PubId_456/versions", httpx.Response(200, json={"data": []}))

    result = runner.invoke(app, ["artifact", "versions", "ShareTok_123", "--json"])

    assert result.exit_code == 0, result.output
    assert api.calls[-1][1] == "/api/artifacts/PubId_456/versions"


def test_a_link_nobody_can_read_fails_with_a_hint(api, runner):  # noqa: F811
    result = runner.invoke(app, ["artifact", "show", LINK])

    assert result.exit_code == 1
    assert "ask the owner to share it with you" in result.output
    assert len(api.calls) == 1  # never falls back to using a share id as an id


def test_a_detail_page_url_needs_no_lookup(api, runner):  # noqa: F811
    api.route("GET", "/api/artifacts/PubId_456", httpx.Response(200, json={"id": "PubId_456", "title": "T"}))

    result = runner.invoke(app, ["artifact", "show", "https://agnes.example.com/artifacts/PubId_456", "--json"])

    assert result.exit_code == 0, result.output
    assert [c[1] for c in api.calls] == ["/api/artifacts/PubId_456"]


def test_garbage_is_a_usage_error(api, runner):  # noqa: F811
    result = runner.invoke(app, ["artifact", "show", "not/an/id"])
    assert result.exit_code == 2 and api.calls == []


# ---------------------------------------------------------------------------
# feedback
# ---------------------------------------------------------------------------


def test_feedback_send_reads_the_file_and_resolves_the_link(api, runner, tmp_path):  # noqa: F811
    _by_share(api)
    notes = tmp_path / "notes.md"
    notes.write_text("## Notes\n\nSharper headline.", encoding="utf-8")
    api.route(
        "POST",
        "/api/artifacts/PubId_456/feedback",
        httpx.Response(201, json={"id": "afb_1", "version_number": 2, "status": "open"}),
    )

    result = runner.invoke(
        app, ["artifact", "feedback", "send", LINK, "--file", str(notes), "--title", "Round 1", "--version", "2"]
    )

    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"body": "## Notes\n\nSharper headline.", "title": "Round 1", "version": 2}
    assert "afb_1" in result.output


def test_feedback_list_passes_the_status_filter(api, runner):  # noqa: F811
    api.route(
        "GET",
        "/api/artifacts/PubId_456/feedback",
        httpx.Response(
            200,
            json={
                "scope": "all",
                "data": [
                    {
                        "id": "afb_1",
                        "version_number": 1,
                        "status": "addressed",
                        "addressed_in_version": 2,
                        "author_label": "Petr",
                        "title": None,
                        "body_markdown": "## Headline\n\nmore",
                    }
                ],
            },
        ),
    )

    result = runner.invoke(app, ["artifact", "feedback", "list", "PubId_456", "--status", "open"])

    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["params"] == {"status": "open"}
    assert "addressed in v2" in result.output and "Petr" in result.output and "## Headline" in result.output


def test_feedback_show_prints_the_markdown_body(api, runner):  # noqa: F811
    api.route(
        "GET",
        "/api/artifacts/PubId_456/feedback/afb_1",
        httpx.Response(200, json={"id": "afb_1", "status": "open", "body_markdown": "# Full body"}),
    )

    result = runner.invoke(app, ["artifact", "feedback", "show", "PubId_456", "afb_1"])

    assert result.exit_code == 0, result.output
    assert "# Full body" in result.output


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        (["--addressed-in", "3"], {"status": "addressed", "addressed_in_version": 3}),
        (["--dismiss", "--note", "out of scope"], {"status": "dismissed", "note": "out of scope"}),
        (["--reopen"], {"status": "open"}),
    ],
)
def test_feedback_resolve_shapes_the_patch(api, runner, flags, expected):  # noqa: F811
    api.route(
        "PATCH",
        "/api/artifacts/PubId_456/feedback/afb_1",
        httpx.Response(200, json={"id": "afb_1", "status": expected["status"]}),
    )

    result = runner.invoke(app, ["artifact", "feedback", "resolve", "PubId_456", "afb_1", *flags])

    assert result.exit_code == 0, result.output
    assert api.calls[-1][0] == "PATCH" and api.calls[-1][2]["json"] == expected


def test_feedback_resolve_needs_exactly_one_action(api, runner):  # noqa: F811
    result = runner.invoke(app, ["artifact", "feedback", "resolve", "PubId_456", "afb_1", "--dismiss", "--reopen"])
    assert result.exit_code == 2


def test_webhook_add_subscribes_to_feedback_by_default(api, runner):  # noqa: F811
    api.route("POST", "/api/artifacts/PubId_456/webhooks", httpx.Response(201, json={"id": "wh_1"}))

    result = runner.invoke(app, ["artifact", "webhook", "add", "PubId_456", "--url", "https://example.com/h"])

    assert result.exit_code == 0, result.output
    assert "feedback" in api.calls[-1][2]["json"]["events"]


def test_feedback_json_output_is_the_raw_body(api, runner):  # noqa: F811
    api.route("GET", "/api/artifacts/PubId_456/feedback", httpx.Response(200, json={"scope": "own", "data": []}))
    result = runner.invoke(app, ["artifact", "feedback", "list", "PubId_456", "--json"])
    assert json.loads(result.output) == {"scope": "own", "data": []}
