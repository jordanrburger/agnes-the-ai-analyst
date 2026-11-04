"""CLI structured error renderer for typed BigQuery error responses.

The server side maps BQ Forbidden/auth/badrequest errors into typed
BqAccessError dicts that the FastAPI handler returns as `detail` JSON.
Today the CLI side flattens them via `f"HTTP {code}: {body[:200]}"`,
truncating the structured shape and hiding the operator-facing hints.

`cli.error_render.render_error` recognizes a few canonical shapes and
pretty-prints them; falls back to truncated form for anything else.

Closes part of #160 §4.7.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def render_error():
    from cli.error_render import render_error

    return render_error


def test_renders_bq_path_not_registered(render_error):
    """`{detail: {reason: 'bq_path_not_registered', path, hint}}` from the
    RBAC patch formats path + hint clearly."""
    body = {
        "detail": {
            "reason": "bq_path_not_registered",
            "path": 'bq."secret_ds"."secret_tbl"',
            "hint": "Direct bq.* references must point to a registered table.",
        }
    }
    out = render_error(403, body)
    assert "bq_path_not_registered" in out
    assert "secret_ds" in out
    assert "registered table" in out


def test_renders_empty_string_as_empty_marker(render_error):
    """Devin Review iter #6: `billing_project: ""` in cross_project_forbidden
    is the key diagnostic showing WHY the operator hits USER_PROJECT_DENIED.
    The renderer must show empty strings as `(empty)`, not silently drop them."""
    body = {
        "detail": {
            "kind": "cross_project_forbidden",
            "billing_project": "",  # the key diagnostic
            "data_project": "prj-example",
            "hint": "Set data_source.bigquery.billing_project",
        }
    }
    out = render_error(502, body)
    assert "billing_project: (empty)" in out, f"empty billing_project must render as (empty); got:\n{out}"
    assert "data_project: prj-example" in out


def test_renders_code_labeled_detail(render_error):
    """`{detail: {code, message, submission_id}}` (store 409s like
    prior_version_pending) renders as a labeled block, not a truncated
    python-dict dump."""
    body = {
        "detail": {
            "code": "prior_version_pending",
            "message": "A previous edit is still under review.",
            "submission_id": "abc123",
        }
    }
    out = render_error(409, body)
    assert out.startswith("Error: prior_version_pending (HTTP 409)")
    assert "abc123" in out
    assert "under review" in out


def test_renders_validation_failed_issue_per_line(render_error):
    """The store 422 validation_failed body carries nested checks with an
    issues list — every issue must surface as one actionable line (file,
    field, code, hint), with nothing truncated."""
    issues = [
        {
            "file": f"skills/s{i}/SKILL.md",
            "field": "frontmatter.description",
            "code": "too_short",
            "hint": f"Description number {i} is too short (minimum 60 characters). "
            "Say when to use the skill and what it does.",
        }
        for i in range(8)
    ]
    body = {
        "detail": {
            "code": "validation_failed",
            "checks": {
                "manifest": {"status": "pass", "issues": []},
                "content": {"status": "fail", "issues": issues},
                "quality": {"status": "pass", "issues": []},
            },
        }
    }
    out = render_error(422, body)
    assert out.startswith("Error: validation_failed (HTTP 422)")
    # Every single issue is present — no first-issue-only truncation.
    for i in range(8):
        assert f"skills/s{i}/SKILL.md" in out
        assert f"Description number {i}" in out
    assert "..." not in out
    # Passing checks stay quiet.
    assert "manifest" not in out


# ---------------------------------------------------------------------------
# Table access policies (design doc §16) -- reason-keyed error dicts raised
# by every enforcement surface (`app/api/query.py`, `v2_sample.py`,
# `v2_scan.py`, `mcp_per_table.py`). These render through the SAME generic
# `_format_dict` path exercised above, plus a dedicated next-step hint (§16
# says each error "must say" something actionable an LLM can act on).
# ---------------------------------------------------------------------------


def test_renders_policy_error_without_leaking_engine_detail(render_error):
    """`{reason, table}` only -- §16's closing paragraph: a failing
    policy's raw engine message can quote literal values from the policy
    body, so the server never sends one and the renderer must not invent
    one either. The table name and an actionable next step must still
    show."""
    body = {"detail": {"reason": "policy_error", "table": "tbl_orders"}}
    out = render_error(500, body)
    assert "policy_error" in out
    assert "tbl_orders" in out
    assert "administrator" in out.lower()


def test_root_relative_connect_url_is_prefixed_with_the_cli_server(render_error, monkeypatch):
    monkeypatch.setattr("cli.config.resolve_server_url", lambda explicit=None: "https://agnes.example")
    out = render_error(
        403,
        {
            "detail": {
                "reason": "credential_missing",
                "connection": "bigquery",
                "connect_url": "/api/source-credentials/bigquery/connect",
            }
        },
    )
    assert "https://agnes.example/api/source-credentials/bigquery/connect" in out
    assert "  connect_url: https://agnes.example/api/source-credentials/bigquery/connect" in out
    assert "localhost" not in out


def test_root_relative_connect_url_stays_a_path_when_no_server_is_known(render_error, monkeypatch):
    monkeypatch.setattr("cli.config.resolve_server_url", lambda explicit=None: None)
    out = render_error(
        403,
        {
            "detail": {
                "reason": "credential_expired",
                "connection": "bigquery",
                "connect_url": "/api/source-credentials/bigquery/connect",
            }
        },
    )
    assert "open /api/source-credentials/bigquery/connect" in out.replace("\n    ", " ")
    assert "localhost" not in out


def test_absolute_connect_url_is_shown_as_sent(render_error, monkeypatch):
    monkeypatch.setattr("cli.config.resolve_server_url", lambda explicit=None: "https://cli.example")
    out = render_error(
        403,
        {
            "detail": {
                "reason": "credential_missing",
                "connection": "bigquery",
                "connect_url": "https://x.example/api/source-credentials/bigquery/connect",
            }
        },
    )
    assert "https://x.example/api/source-credentials/bigquery/connect" in out
    assert "cli.example" not in out


@pytest.mark.parametrize(
    "body",
    [
        {"detail": {"code": "agent_conversations_disabled"}},
        {"detail": {"code": "conversation_not_found"}},
        {"detail": {"code": "feature_disabled", "feature": "agent_run_cancel"}},
        {"detail": {"kind": "studio_disabled"}},
    ],
)
def test_switch_off_and_not_found_codes_carry_a_next_step(render_error, body):
    assert "hint:" in render_error(409, body)


def test_error_message_dict_is_not_printed_as_a_raw_structure(render_error):
    out = render_error(400, {"detail": {"error": "sql_not_parseable", "message": "bad sql"}})
    assert "sql_not_parseable" in out and "bad sql" in out
    assert "{'detail'" not in out
