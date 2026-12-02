"""Unit tests for ``app/api/broker_vertex.py`` — pure path/rewrite helpers for
the chat broker's Vertex AI mode. No HTTP fixtures.
"""

from __future__ import annotations

import json
import sys
import types
from unittest import mock

import pytest

from app.api import broker_vertex as bv

_NATIVE = (
    "/v1/projects/proj-1/locations/europe-west1/publishers/anthropic/models/claude-sonnet-4-5@20250929:streamRawPredict"
)


# ---------------------------------------------------------------------------
# parse_vertex_path
# ---------------------------------------------------------------------------


def test_parse_native_path():
    t = bv.parse_vertex_path(_NATIVE)
    assert t is not None
    assert t.project == "proj-1"
    assert t.location == "europe-west1"
    assert t.model == "claude-sonnet-4-5@20250929"
    assert t.verb == "streamRawPredict"
    assert t.upstream_path == _NATIVE


def test_parse_accepts_missing_v1_prefix_and_canonicalizes():
    """The Anthropic SDK's Vertex client emits /projects/... against a /v1
    base; the rebuilt outbound path always carries the /v1 form."""
    t = bv.parse_vertex_path(_NATIVE.removeprefix("/v1"))
    assert t is not None
    assert t.upstream_path == _NATIVE


def test_parse_rawpredict_verb():
    t = bv.parse_vertex_path(_NATIVE.replace(":streamRawPredict", ":rawPredict"))
    assert t is not None
    assert t.verb == "rawPredict"


@pytest.mark.parametrize(
    "path",
    [
        "/v1/messages",
        "/v1/projects/p/locations/l/publishers/google/models/gemini:streamRawPredict",  # wrong publisher
        "/v1/projects/p/locations/l/publishers/anthropic/models/m:predict",  # unknown verb
        "/v1/projects/p/locations/l/publishers/anthropic/models/m",  # no verb
        "/v1/projects/p/publishers/anthropic/models/m:rawPredict",  # missing locations
        _NATIVE.replace(":", "%3A"),  # percent-encoded verb separator — fail closed
        _NATIVE + "/extra",  # trailing garbage
        "/v1/projects/UPPER!/locations/l/publishers/anthropic/models/m:rawPredict",  # bad project chars
        "/v1/projects/" + "p" * 100 + "/locations/l/publishers/anthropic/models/m:rawPredict",  # over-length
    ],
)
def test_parse_refuses_non_vertex_paths(path):
    assert bv.parse_vertex_path(path) is None


# ---------------------------------------------------------------------------
# vertex_upstream_base / validate_vertex_target
# ---------------------------------------------------------------------------


def test_upstream_base_global_vs_regional():
    assert bv.vertex_upstream_base("global") == "https://aiplatform.googleapis.com"
    assert bv.vertex_upstream_base("Global ") == "https://aiplatform.googleapis.com"
    assert bv.vertex_upstream_base("europe-west1") == "https://europe-west1-aiplatform.googleapis.com"


def test_upstream_base_multi_regions_use_their_own_namespace():
    # Measured against a live project on 2026-09-18: this host answers a turn
    # on locations/eu, while both the global host and "eu-aiplatform" do not.
    assert bv.vertex_upstream_base("eu") == "https://aiplatform.eu.rep.googleapis.com"
    assert bv.vertex_upstream_base(" US ") == "https://aiplatform.us.rep.googleapis.com"
    # A region that merely starts with one of them stays on the regional form.
    assert bv.vertex_upstream_base("europe-west1") == "https://europe-west1-aiplatform.googleapis.com"
    assert bv.vertex_upstream_base("us-east5") == "https://us-east5-aiplatform.googleapis.com"


def test_create_vertex_client_pins_the_multi_region_host():
    # The pinned SDK maps `us` to the .rep host but composes
    # "eu-aiplatform.googleapis.com" for `eu`, which Vertex does not serve, so
    # the provider passes base_url itself for both.
    from connectors.llm import vertex_provider as vp

    captured = {}

    class _FakeVertex:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    fake_anthropic = types.SimpleNamespace(AnthropicVertex=_FakeVertex, DefaultHttpxClient=dict)
    with mock.patch.dict(sys.modules, {"anthropic": fake_anthropic}):
        vp.create_vertex_client(project_id="proj-1", region="eu")
        assert captured["base_url"] == "https://aiplatform.eu.rep.googleapis.com/v1"

        captured.clear()
        vp.create_vertex_client(project_id="proj-1", region="us")
        assert captured["base_url"] == "https://aiplatform.us.rep.googleapis.com/v1"

        # A real region keeps the SDK's own mapping: no base_url override.
        captured.clear()
        vp.create_vertex_client(project_id="proj-1", region="europe-west1")
        assert "base_url" not in captured

        captured.clear()
        vp.create_vertex_client(project_id="proj-1", region="global")
        assert "base_url" not in captured


def test_validate_target_pins_project_and_location():
    t = bv.parse_vertex_path(_NATIVE)
    assert bv.validate_vertex_target(t, "proj-1", "europe-west1") is None
    assert bv.validate_vertex_target(t, "other-proj", "europe-west1") == "vertex_target_not_allowed"
    assert bv.validate_vertex_target(t, "proj-1", "us-east5") == "vertex_target_not_allowed"
    # Config region is compared case/whitespace-insensitively.
    assert bv.validate_vertex_target(t, "proj-1", " Europe-West1 ") is None


# ---------------------------------------------------------------------------
# messages_to_vertex (the kai-agent / Messages-format compat shim)
# ---------------------------------------------------------------------------


def test_messages_to_vertex_streaming():
    raw = json.dumps({"model": "claude-sonnet-4-5-20250929", "stream": True, "max_tokens": 5}).encode()
    path, body, model = bv.messages_to_vertex(raw, "proj-1", "europe-west1")
    assert path == _NATIVE  # model translated to the @-form, verb from stream flag
    assert model == "claude-sonnet-4-5-20250929"  # original spelling for the policy gate
    parsed = json.loads(body)
    assert "model" not in parsed  # moved into the URL
    assert parsed["anthropic_version"] == bv.VERTEX_ANTHROPIC_VERSION
    assert parsed["max_tokens"] == 5


def test_messages_to_vertex_non_streaming_uses_rawpredict():
    raw = json.dumps({"model": "claude-sonnet-4-6", "max_tokens": 5}).encode()
    path, _body, _model = bv.messages_to_vertex(raw, "p", "global")
    assert path.endswith("/models/claude-sonnet-4-6:rawPredict")


def test_messages_to_vertex_keeps_existing_anthropic_version():
    raw = json.dumps({"model": "m-1", "anthropic_version": "custom"}).encode()
    _path, body, _model = bv.messages_to_vertex(raw, "p", "global")
    assert json.loads(body)["anthropic_version"] == "custom"


def test_messages_to_vertex_hoists_per_message_output_config():
    raw = json.dumps(
        {
            "model": "claude-opus-5-5",
            "output_config": {"effort": "high", "format": {"type": "json_schema"}},
            "messages": [
                {"role": "user", "content": "Hi"},
                {"role": "system", "content": [], "output_config": {"effort": "medium"}},
                {"role": "system", "content": "Be terse.", "output_config": {"effort": "low"}},
                {"role": "assistant", "content": "Hello"},
                {"role": "user", "content": "Say OK"},
            ],
        }
    ).encode()
    _path, body, _model = bv.messages_to_vertex(raw, "p", "global")
    parsed = json.loads(body)
    assert parsed["output_config"] == {"effort": "low", "format": {"type": "json_schema"}}
    assert parsed["messages"] == [
        {"role": "user", "content": "Hi"},
        {"role": "system", "content": "Be terse."},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "Say OK"},
    ]


@pytest.mark.parametrize("raw", [b"not json", b"[1,2]", json.dumps({"stream": True}).encode(), b""])
def test_messages_to_vertex_invalid_body_raises(raw):
    with pytest.raises(ValueError):
        bv.messages_to_vertex(raw, "p", "global")


@pytest.mark.parametrize(
    "model",
    [
        # httpx collapses dot-segments in the outbound URL — a model carrying
        # '/' would walk the signed request out of publishers/anthropic.
        "claude-x/../../../../publishers/google/models/gemini-pro",
        "m/other",
        "m?x=1",  # query smuggling
        "m#frag",  # fragment smuggling
        "m:rawPredict",  # verb injection
        "m im",  # whitespace
        "m\nx",  # embedded newline (trailing whitespace is stripped harmlessly)
        "..",
        "-leading-dash",  # must start alphanumeric
        "m" * 200,  # over-length
    ],
)
def test_messages_to_vertex_rejects_url_unsafe_model(model):
    """The body's model is rebuilt into the outbound URL — it must satisfy the
    same anchored character class the native-path parser enforces (fail
    closed, same as parse_vertex_path)."""
    raw = json.dumps({"model": model, "stream": True}).encode()
    with pytest.raises(ValueError, match="model"):
        bv.messages_to_vertex(raw, "proj-1", "europe-west1")


# ---------------------------------------------------------------------------
# count_tokens_to_vertex
# ---------------------------------------------------------------------------


def test_count_tokens_keeps_model_in_body():
    raw = json.dumps({"model": "claude-haiku-4-5-20251001", "messages": []}).encode()
    path, body = bv.count_tokens_to_vertex(raw, "proj-1", "europe-west1")
    assert path == ("/v1/projects/proj-1/locations/europe-west1/publishers/anthropic/models/count-tokens:rawPredict")
    parsed = json.loads(body)
    assert parsed["model"] == "claude-haiku-4-5@20251001"  # translated, still in the body
    assert parsed["anthropic_version"] == bv.VERTEX_ANTHROPIC_VERSION


def test_count_tokens_invalid_body_raises():
    with pytest.raises(ValueError):
        bv.count_tokens_to_vertex(json.dumps({"messages": []}).encode(), "p", "global")


# ---------------------------------------------------------------------------
# sanitize_beta_header
# ---------------------------------------------------------------------------


def test_sanitize_drops_first_party_only_betas():
    # The exact value that 400-ed the first real Vertex chat turn: the
    # kai-agent engine's SDK sends it, Vertex refuses the whole request.
    kept, dropped = bv.sanitize_beta_header("advisor-tool-2026-03-01")
    assert kept == ""
    assert dropped == ("advisor-tool-2026-03-01",)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("interleaved-thinking-2025-05-14, context-1m-2025-08-07", id="existing-thinking-and-context"),
        pytest.param("thinking-binding-controls-2026-08-01", id="copilot-preserved-thinking"),
    ],
)
def test_sanitize_keeps_vertex_supported_betas(value):
    kept, dropped = bv.sanitize_beta_header(value)
    assert kept == value
    assert dropped == ()


def test_sanitize_mixed_keeps_supported_drops_rest():
    kept, dropped = bv.sanitize_beta_header(
        "advisor-tool-2026-03-01, interleaved-thinking-2025-05-14, oauth-2025-04-20"
    )
    assert kept == "interleaved-thinking-2025-05-14"
    assert dropped == ("advisor-tool-2026-03-01", "oauth-2025-04-20")


def test_sanitize_renames_to_vertex_spelling():
    # Vertex serves the advanced-tool-use beta under its earlier name.
    kept, dropped = bv.sanitize_beta_header("advanced-tool-use-2025-11-20")
    assert kept == "tool-search-tool-2025-10-19"
    assert dropped == ()


def test_sanitize_dedupes_after_rename():
    # Both spellings inbound must not double the outbound value.
    kept, dropped = bv.sanitize_beta_header("advanced-tool-use-2025-11-20, tool-search-tool-2025-10-19")
    assert kept == "tool-search-tool-2025-10-19"
    assert dropped == ()


def test_sanitize_default_denies_unknown_future_beta():
    # A beta that does not exist yet degrades one feature, never 400s a turn.
    kept, dropped = bv.sanitize_beta_header("shiny-new-thing-2027-01-01")
    assert kept == ""
    assert dropped == ("shiny-new-thing-2027-01-01",)


def test_sanitize_tolerates_whitespace_and_empty_items():
    kept, dropped = bv.sanitize_beta_header("  web-search-2025-03-05 , , ")
    assert kept == "web-search-2025-03-05"
    assert dropped == ()


@pytest.mark.parametrize(
    ("thinking", "expected"),
    [
        ({"type": "adaptive", "display": "full", "block_binding": "x"}, {"type": "adaptive"}),
        pytest.param(
            {"type": "adaptive", "display": "full", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
            {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
            id="TEAG-1411-preserve-prefix-drop",
        ),
        pytest.param(
            {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}},
            {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}},
            id="preserve-explicit-prefix-error",
        ),
        pytest.param(
            {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block", "extra": True}},
            {"type": "adaptive"},
            id="drop-malformed-binding",
        ),
        ({"type": "adaptive", "display": "full"}, {"type": "adaptive"}),
        ({"type": "adaptive"}, {"type": "adaptive"}),
        (
            {"type": "enabled", "budget_tokens": 2048, "display": "full"},
            {"type": "enabled", "budget_tokens": 2048, "display": "full"},
        ),
    ],
)
def test_vertex_bodies_drop_thinking_fields_vertex_rejects(thinking, expected):
    raw = json.dumps({"model": "claude-opus-5-5", "thinking": thinking, "messages": []}).encode()
    assert json.loads(bv.strip_unsupported_thinking_fields(raw))["thinking"] == expected
    _path, body, _model = bv.messages_to_vertex(raw, "p", "global")
    assert json.loads(body)["thinking"] == expected
    assert bv.strip_unsupported_thinking_fields(b"not json adaptive") == b"not json adaptive"


def test_strip_thinking_fields_sees_a_type_written_with_a_json_escape():
    raw = b'{"thinking": {"type": "adap\\u0074ive", "display": "full", "block_binding": "x"}}'
    assert json.loads(bv.strip_unsupported_thinking_fields(raw))["thinking"] == {"type": "adaptive"}
