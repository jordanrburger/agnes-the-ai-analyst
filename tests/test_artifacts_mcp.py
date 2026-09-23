"""Tests for the Artifacts MCP foundation tools (spec §15, plan Task 10).

Follows the pattern of ``tests/test_mcp_http.py``'s ``TestStorePublishMarkdownTool``:
each tool self-calls the main-origin REST API over ``httpx``, so the tests
mock ``httpx.AsyncClient`` and assert on the URL/method/payload built, plus
the response shape returned unchanged.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _run(coro):
    return asyncio.run(coro)


def _mock_resp(data: Any, status: int = 200, headers: dict[str, str] | None = None) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.json.return_value = data
    r.text = data if isinstance(data, str) else ""
    r.headers = headers or {"content-type": "application/json"}
    r.raise_for_status = MagicMock()
    return r


def _import_mod():
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp_http as mod

    return mod


# ── registration ─────────────────────────────────────────────────────────────


def test_artifact_tools_registered():
    """Step 1 of the plan's Task 10 — every tool named in spec §15 is registered
    under its current `artifact_*` name, plus the deprecated `publication_*`
    alias for each (2026-09-22 rename)."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in (
        "artifact_create",
        "artifact_update",
        "artifact_propose",
        "artifact_promote",
        "artifact_get",
        "artifact_list",
        "artifact_tag",
        "artifact_set_summary",
        "artifact_suggest_summary",
        "artifact_versions",
        "artifact_diff",
        "artifact_comments",
        "artifact_comment",
        "artifact_share",
        "artifact_data",
        "artifact_refresh",
        "artifact_data_settings",
        "artifact_reads",
        "artifact_webhook_add",
        "artifact_webhook_test",
        "design_system_list",
        "design_system_get",
        "admin_artifacts_gc",
        "admin_artifacts_audience",
        "publication_create",
        "publication_update",
        "publication_propose",
        "publication_promote",
        "publication_get",
        "publication_list",
        "publication_versions",
        "publication_diff",
        "publication_comments",
        "publication_comment",
        "publication_share",
        "admin_publications_gc",
    ):
        assert name in FOUNDATION_TOOL_NAMES


# ── publication_create ──────────────────────────────────────────────────────


class TestArtifactCreateTool:
    def test_posts_markdown_payload(self):
        mod = _import_mod()
        data = {"id": "p1", "share_id": "p1", "status": "draft", "head_version": 1, "url": "https://hub.example/p/p1"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_create(markdown="# Title\n\nBody", title="Report"))

        assert result == data
        called_url = mock_post.call_args[0][0]
        assert "/api/artifacts" in called_url
        posted = mock_post.call_args[1]["json"]
        assert posted == {"markdown": "# Title\n\nBody", "title": "Report"}

    def test_sends_markdown_source_alongside_html(self):
        mod = _import_mod()
        data = {"id": "p2"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_create(html="<h1>Hi</h1>", markdown_source="# Hi", visibility="public"))

        assert result == data
        posted = mock_post.call_args[1]["json"]
        assert posted == {"html": "<h1>Hi</h1>", "markdown_source": "# Hi", "visibility": "public"}

    def test_omits_optional_fields_when_absent(self):
        mod = _import_mod()
        data = {"id": "p3"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_create(markdown="# X"))

        posted = mock_post.call_args[1]["json"]
        assert posted == {"markdown": "# X"}


# ── publication_update / publication_propose ────────────────────────────────


class TestArtifactUpdatePropose:
    def test_update_posts_versions_endpoint_with_base_version(self):
        mod = _import_mod()
        data = {"number": 2, "state": "live"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_update("pub1", 1, markdown="# v2", note="fix typo"))

        assert result == data
        called_url = mock_post.call_args[0][0]
        assert called_url.endswith("/api/artifacts/pub1/versions")
        posted = mock_post.call_args[1]["json"]
        assert posted == {"markdown": "# v2", "base_version": 1, "note": "fix typo"}

    def test_propose_calls_the_identical_endpoint(self):
        """publication_propose is the same call as publication_update (spec §15)."""
        mod = _import_mod()
        data = {"number": 3, "state": "proposed"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_propose("pub1", 2, markdown="# v3"))

        assert result == data
        called_url = mock_post.call_args[0][0]
        assert called_url.endswith("/api/artifacts/pub1/versions")
        posted = mock_post.call_args[1]["json"]
        assert posted == {"markdown": "# v3", "base_version": 2}


# ── publication_promote ──────────────────────────────────────────────────────


class TestArtifactPromoteTool:
    def test_promotes_with_expected_head(self):
        mod = _import_mod()
        data = {"number": 2, "state": "live", "url": "https://hub.example/p/pub1"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_promote("pub1", 2, expected_head=1))

        assert result == data
        called_url = mock_post.call_args[0][0]
        assert called_url.endswith("/api/artifacts/pub1/versions/2/promote")
        assert mock_post.call_args[1]["json"] == {"expected_head": 1}

    def test_promotes_without_expected_head(self):
        mod = _import_mod()
        data = {"number": 2, "state": "live"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_promote("pub1", 2))

        assert mock_post.call_args[1]["json"] == {"expected_head": None}


# ── publication_get / publication_list / publication_versions ──────────────


class TestArtifactReadTools:
    def test_get_calls_the_publication_route(self):
        mod = _import_mod()
        data = {"id": "pub1", "status": "draft", "head_version": 3}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_get("pub1"))

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/artifacts/pub1")

    def test_list_passes_status_and_limit(self):
        mod = _import_mod()
        data = {"data": [{"id": "pub1"}]}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_list(status="final", limit=10))

        assert result == data
        assert mock_get.call_args[1]["params"] == {"limit": 10, "status": "final"}

    def test_list_defaults_omit_status(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp({"data": []}))
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(mod.artifact_list())

        assert mock_get.call_args[1]["params"] == {"limit": 50}

    def test_versions_calls_the_versions_route(self):
        mod = _import_mod()
        data = {"data": [{"number": 1, "state": "live"}], "head_version": 1}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_versions("pub1"))

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/artifacts/pub1/versions")


# ── publication_diff ─────────────────────────────────────────────────────────


class TestArtifactDiffTool:
    def test_json_format_parses_body(self):
        mod = _import_mod()
        payload = {"from": 1, "to": 2, "kind": "markdown", "stats": {"added": 1, "removed": 0}, "unified": "..."}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(payload, headers={"content-type": "application/json"}))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_diff("pub1", 1, 2, format="json"))

        assert result == {"publication_id": "pub1", "a": 1, "b": 2, "format": "json", "diff": payload}
        called_url = mock_get.call_args[0][0]
        assert called_url.endswith("/api/artifacts/pub1/diff/1..2")
        assert mock_get.call_args[1]["params"] == {"fmt": "json"}

    def test_unified_format_returns_raw_text(self):
        mod = _import_mod()
        resp = MagicMock()
        resp.status_code = 200
        resp.headers = {"content-type": "text/plain; charset=utf-8"}
        resp.text = "--- a\n+++ b\n"
        resp.raise_for_status = MagicMock()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=resp)
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_diff("pub1", 1, 2))

        assert result["diff"] == "--- a\n+++ b\n"
        assert result["format"] == "unified"


# ── publication_comments / publication_comment ──────────────────────────────


class TestArtifactCommentsTools:
    def test_list_comments_passes_version_filter(self):
        mod = _import_mod()
        data = {"data": [{"id": "pct_1", "version": 2}]}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_comments("pub1", version=2))

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/artifacts/pub1/comments")
        assert mock_get.call_args[1]["params"] == {"version": 2}

    def test_list_comments_without_version_sends_no_filter(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp({"data": []}))
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(mod.artifact_comments("pub1"))

        assert mock_get.call_args[1]["params"] == {}

    def test_open_thread_builds_selector(self):
        mod = _import_mod()
        data = {"id": "pct_1", "version": 2, "resolved": False, "replies": []}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(
                mod.artifact_comment(
                    "pub1", 2, "the revenue total", "looks off", prefix="as shown in ", suffix=" above"
                )
            )

        assert result == data
        called_url = mock_post.call_args[0][0]
        assert called_url.endswith("/api/artifacts/pub1/comments")
        posted = mock_post.call_args[1]["json"]
        assert posted == {
            "version": 2,
            "selector": {"exact": "the revenue total", "prefix": "as shown in ", "suffix": " above"},
            "body": "looks off",
        }

    def test_open_thread_defaults_prefix_suffix_empty(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp({"id": "pct_2"}, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_comment("pub1", 1, "quote", "body"))

        posted = mock_post.call_args[1]["json"]
        assert posted["selector"] == {"exact": "quote", "prefix": "", "suffix": ""}


# ── publication_share ────────────────────────────────────────────────────────


class TestArtifactShareTool:
    def test_adds_group_with_contribute_level(self):
        mod = _import_mod()
        groups = [{"id": "grp_1", "name": "Analysts", "is_everyone": False}]
        current_state = {"visibility": "private", "group_ids": [], "levels": {}, "pending_group_ids": []}
        new_state = {
            "visibility": "shared",
            "group_ids": ["grp_1"],
            "levels": {"grp_1": "contribute"},
            "pending_group_ids": [],
        }

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            # The first GET is the tool's link resolution (``pub1`` is not a
            # share id -> 404 -> used as the id), then the two the tool makes.
            client.get = AsyncMock(
                side_effect=[_mock_resp({}, status=404), _mock_resp(groups), _mock_resp(current_state)]
            )
            client.put = AsyncMock(return_value=_mock_resp(new_state))
            result = _run(mod.artifact_share("pub1", "Analysts", level="contribute"))

        assert result == new_state
        put_url = client.put.call_args[0][0]
        assert put_url.endswith("/api/sharing/publication/pub1")
        assert client.put.call_args[1]["json"] == {"group_ids": ["grp_1"], "levels": {"grp_1": "contribute"}}

    def test_read_level_clears_finer_level(self):
        mod = _import_mod()
        groups = [{"id": "grp_1", "name": "Analysts", "is_everyone": False}]
        current_state = {
            "visibility": "shared",
            "group_ids": ["grp_1"],
            "levels": {"grp_1": "manage"},
            "pending_group_ids": [],
        }

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            # The first GET is the tool's link resolution (``pub1`` is not a
            # share id -> 404 -> used as the id), then the two the tool makes.
            client.get = AsyncMock(
                side_effect=[_mock_resp({}, status=404), _mock_resp(groups), _mock_resp(current_state)]
            )
            client.put = AsyncMock(return_value=_mock_resp({**current_state, "levels": {}}))
            _run(mod.artifact_share("pub1", "grp_1", level="read"))

        assert client.put.call_args[1]["json"] == {"group_ids": ["grp_1"], "levels": {}}

    def test_unknown_group_raises(self):
        mod = _import_mod()
        groups = [{"id": "grp_1", "name": "Analysts", "is_everyone": False}]

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            client.get = AsyncMock(return_value=_mock_resp(groups))
            with pytest.raises(ValueError):
                _run(mod.artifact_share("pub1", "Nonexistent", level="read"))


# ── design_system_list / design_system_get ──────────────────────────────────


class TestDesignSystemTools:
    def test_list_calls_the_catalogue_route(self):
        mod = _import_mod()
        data = {"data": [{"id": "ds_1", "slug": "corp"}]}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.design_system_list())

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/design-systems")

    def test_get_calls_the_ref_route(self):
        mod = _import_mod()
        data = {"id": "ds_1", "slug": "corp", "versions": []}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.design_system_get("corp"))

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/design-systems/corp")


# ── admin_publications_gc ────────────────────────────────────────────────────


class TestAdminArtifactsGcTool:
    def test_posts_the_gc_route(self):
        mod = _import_mod()
        data = {"status": "queued", "jobs": {"publications-blob-delete": "job_1"}}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.admin_artifacts_gc())

        assert result == data
        assert mock_post.call_args[0][0].endswith("/api/admin/artifacts/gc")

    def test_reports_skipped_when_disabled(self):
        mod = _import_mod()
        data = {"status": "skipped", "reason": "publications_disabled"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.admin_artifacts_gc())

        assert result == data


# ── artifact_create/update/propose queries ───────────────────────────────────


class TestArtifactQueriesBundle:
    def test_create_sends_queries(self):
        mod = _import_mod()
        data = {"id": "p1"}
        queries = [{"name": "rev", "sql": "SELECT 1"}]

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_create(markdown="# X", queries=queries))

        posted = mock_post.call_args[1]["json"]
        assert posted["queries"] == queries

    def test_update_sends_queries(self):
        mod = _import_mod()
        data = {"number": 2, "state": "live"}
        queries = [{"name": "rev", "sql": "SELECT 1"}]

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_update("pub1", 1, markdown="# v2", queries=queries))

        posted = mock_post.call_args[1]["json"]
        assert posted["queries"] == queries

    def test_propose_sends_queries(self):
        mod = _import_mod()
        data = {"number": 3, "state": "proposed"}
        queries = [{"name": "rev", "sql": "SELECT 1"}]

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_propose("pub1", 2, markdown="# v3", queries=queries))

        posted = mock_post.call_args[1]["json"]
        assert posted["queries"] == queries


# ── artifact_data / artifact_refresh ─────────────────────────────────────────


class TestArtifactDataTools:
    def test_data_calls_the_data_route(self):
        mod = _import_mod()
        data = {"data_mode": "shared", "queries": [], "snapshots": {}}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_data("pub1"))

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/artifacts/pub1/data")

    def test_refresh_posts_the_refresh_route(self):
        mod = _import_mod()
        data = {"job_id": "job_1"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=202))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_refresh("pub1"))

        assert result == data
        assert mock_post.call_args[0][0].endswith("/api/artifacts/pub1/data/refresh")


# ── artifact_data_settings ────────────────────────────────────────────────────


class TestArtifactDataSettingsTool:
    def test_no_arguments_reads_settings(self):
        mod = _import_mod()
        data = {"data_mode": "none"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_data_settings("pub1"))

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/artifacts/pub1/data-settings")

    def test_arguments_write_settings(self):
        mod = _import_mod()
        data = {"data_mode": "shared", "data_identity_user_id": "svc1"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_put = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.put = mock_put
            result = _run(mod.artifact_data_settings("pub1", data_mode="shared", data_identity_user_id="svc1"))

        assert result == data
        assert mock_put.call_args[0][0].endswith("/api/artifacts/pub1/data-settings")
        assert mock_put.call_args[1]["json"] == {"data_mode": "shared", "data_identity_user_id": "svc1"}

    def test_public_snapshot_switch_is_forwarded(self):
        """REST accepts ``public_snapshot_allowed``; the MCP tool must too."""
        mod = _import_mod()
        data = {"public_snapshot_allowed": False}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_put = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.put = mock_put
            result = _run(mod.artifact_data_settings("pub1", public_snapshot_allowed=False))

        assert result == data
        assert mock_put.call_args[1]["json"] == {"public_snapshot_allowed": False}


# ── artifact_reads ─────────────────────────────────────────────────────────────


class TestArtifactReadsTool:
    def test_calls_the_reads_route(self):
        mod = _import_mod()
        data = {"summary": {"total": 1}, "recent": []}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_reads("pub1"))

        assert result == data
        assert mock_get.call_args[0][0].endswith("/api/artifacts/pub1/reads")


# ── artifact_webhook_add ──────────────────────────────────────────────────────


class TestArtifactWebhookAddTool:
    def test_defaults_to_all_events(self):
        mod = _import_mod()
        data = {"id": "wh1", "secret": "s3cr3t"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_webhook_add("pub1", "https://receiver.example.com/hook"))

        assert result == data
        posted = mock_post.call_args[1]["json"]
        assert posted == {
            "url": "https://receiver.example.com/hook",
            "events": ["read", "version", "comment", "proposal", "feedback"],
        }

    def test_never_returns_the_signing_key(self):
        mod = _import_mod()
        data = {"id": "wh1", "secret": "s3cr3t", "signing_key": "k" * 64}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.post = AsyncMock(return_value=_mock_resp(data, status=201))
            result = _run(mod.artifact_webhook_add("pub1", "https://receiver.example.com/hook"))

        assert "signing_key" not in result
        assert result["secret"] == "s3cr3t"

    def test_explicit_events(self):
        mod = _import_mod()
        data = {"id": "wh1"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_webhook_add("pub1", "https://x", events=["read"]))

        posted = mock_post.call_args[1]["json"]
        assert posted["events"] == ["read"]


# ── artifact_webhook_test ─────────────────────────────────────────────────────


class TestArtifactWebhookTestTool:
    def test_posts_to_the_test_route(self):
        mod = _import_mod()
        data = {"status_code": 204, "ok": True, "error": None, "duration_ms": 12}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.post = mock_post
            result = _run(mod.artifact_webhook_test("pub1", "wh1"))

        assert result == data
        assert mock_post.call_args[0][0].endswith("/api/artifacts/pub1/webhooks/wh1/test")


# ── admin_artifacts_audience ──────────────────────────────────────────────────


class TestAdminArtifactsAudienceTool:
    def test_sets_group_ids(self):
        mod = _import_mod()
        data = {"service_account_id": "svc1", "group_ids": ["g1"]}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_put = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.put = mock_put
            result = _run(mod.admin_artifacts_audience("svc1", group_ids=["g1"]))

        assert result == data
        assert mock_put.call_args[0][0].endswith("/api/admin/service-accounts/svc1/artifact-audience")
        assert mock_put.call_args[1]["json"] == {"group_ids": ["g1"]}

    def test_clear_sends_null(self):
        mod = _import_mod()
        data = {"service_account_id": "svc1", "group_ids": None}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_put = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.put = mock_put
            result = _run(mod.admin_artifacts_audience("svc1", clear=True))

        assert result == data
        assert mock_put.call_args[1]["json"] == {"group_ids": None}


# ── artifact_list (views, search, tags) ────────────────────────────────────────


class TestArtifactListTool:
    def test_defaults_to_the_all_view(self):
        mod = _import_mod()
        data = {"data": [], "total": 0, "limit": 50, "offset": 0, "view": "all"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.artifact_list())

        assert result == data
        assert mock_get.call_args[1]["params"] == {"limit": 50}

    def test_forwards_view_search_and_tag(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp({"data": []}))
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(mod.artifact_list(view="shared", q="board", tag="q3", status="final", limit=10, offset=20))

        assert mock_get.call_args[0][0].endswith("/api/artifacts")
        assert mock_get.call_args[1]["params"] == {
            "limit": 10,
            "view": "shared",
            "offset": 20,
            "status": "final",
            "q": "board",
            "tag": "q3",
        }


# ── artifact_tag ──────────────────────────────────────────────────────────────


class TestArtifactTagTool:
    def test_add_and_remove(self):
        mod = _import_mod()
        data = {"publication_id": "pub1", "tags": ["board"]}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_put = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.put = mock_put
            result = _run(mod.artifact_tag("pub1", add=["Board"], remove=["old"]))

        assert result == data
        assert mock_put.call_args[0][0].endswith("/api/artifacts/pub1/tags")
        assert mock_put.call_args[1]["json"] == {"add": ["Board"], "remove": ["old"]}

    def test_replace_sends_the_full_set(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_put = AsyncMock(return_value=_mock_resp({"tags": []}))
            MC.return_value.__aenter__.return_value.put = mock_put
            _run(mod.artifact_tag("pub1", tags=[]))

        assert mock_put.call_args[1]["json"] == {"add": [], "remove": [], "tags": []}


# ── summaries (wave 3) ────────────────────────────────────────────────────────


class TestArtifactSummaryTools:
    def test_create_sends_summary_and_keywords(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp({"id": "p1"}, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_create(markdown="# T", summary="What it is.", keywords=["q3"]))

        assert mock_post.call_args[1]["json"] == {"markdown": "# T", "summary": "What it is.", "keywords": ["q3"]}

    def test_update_and_propose_send_summary_only_when_given(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp({"number": 2, "state": "live"}, status=201))
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.artifact_update("p1", base_version=1, markdown="# T", summary="Changed."))
            first = mock_post.call_args[1]["json"]
            _run(mod.artifact_propose("p1", base_version=1, markdown="# T", keywords=["a"]))
            second = mock_post.call_args[1]["json"]

        assert first == {"markdown": "# T", "base_version": 1, "summary": "Changed."}
        assert second == {"markdown": "# T", "base_version": 1, "keywords": ["a"]}

    def test_set_summary_patches_an_explicit_version(self):
        mod = _import_mod()
        data = {"number": 2, "summary": "Edited.", "keywords": ["k"], "summary_source": "author"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_patch = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.patch = mock_patch
            result = _run(mod.artifact_set_summary("p1", number=2, summary="Edited.", keywords=["k"]))

        assert result == data
        assert mock_patch.call_args[0][0].endswith("/api/artifacts/p1/versions/2/summary")
        assert mock_patch.call_args[1]["json"] == {"summary": "Edited.", "keywords": ["k"]}

    def test_set_summary_defaults_to_the_head_and_can_clear(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp({"id": "p1", "head_version": 4}))
            mock_patch = AsyncMock(return_value=_mock_resp({"number": 4, "summary": None}))
            MC.return_value.__aenter__.return_value.get = mock_get
            MC.return_value.__aenter__.return_value.patch = mock_patch
            _run(mod.artifact_set_summary("p1", clear_summary=True))

        assert mock_get.call_args[0][0].endswith("/api/artifacts/p1")
        assert mock_patch.call_args[0][0].endswith("/api/artifacts/p1/versions/4/summary")
        assert mock_patch.call_args[1]["json"] == {"summary": None}

    def test_suggest_summary_returns_the_suggestion_without_saving(self):
        mod = _import_mod()
        suggestion = {"summary": "S.", "keywords": ["k"], "suggestion_token": "tok"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_post = AsyncMock(return_value=_mock_resp(suggestion))
            mock_patch = AsyncMock()
            MC.return_value.__aenter__.return_value.post = mock_post
            MC.return_value.__aenter__.return_value.patch = mock_patch
            result = _run(mod.artifact_suggest_summary("p1", number=2))

        assert result == suggestion
        assert mock_post.call_args[0][0].endswith("/api/artifacts/p1/versions/2/summary/suggest")
        mock_patch.assert_not_called()

    def test_suggest_summary_apply_saves_it_with_the_token(self):
        mod = _import_mod()
        suggestion = {"summary": "S.", "keywords": ["k"], "suggestion_token": "tok"}
        saved = {"number": 4, "summary": "S.", "summary_source": "llm"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=_mock_resp({"id": "p1", "head_version": 4})
            )
            MC.return_value.__aenter__.return_value.post = AsyncMock(return_value=_mock_resp(suggestion))
            mock_patch = AsyncMock(return_value=_mock_resp(saved))
            MC.return_value.__aenter__.return_value.patch = mock_patch
            result = _run(mod.artifact_suggest_summary("p1", apply=True))

        assert result == saved
        assert mock_patch.call_args[0][0].endswith("/api/artifacts/p1/versions/4/summary")
        assert mock_patch.call_args[1]["json"] == {"summary": "S.", "keywords": ["k"], "suggestion_token": "tok"}

    def test_list_forwards_keyword(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp({"data": []}))
            MC.return_value.__aenter__.return_value.get = mock_get
            _run(mod.artifact_list(keyword="revenue"))

        assert mock_get.call_args[1]["params"]["keyword"] == "revenue"


# ── feedback (wave 3) + link resolution ─────────────────────────────────────


LINK = "https://hub.example.com/p/ShareTok_123"


def test_feedback_tools_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    for name in (
        "artifact_feedback_send",
        "artifact_feedback_list",
        "artifact_feedback_get",
        "artifact_feedback_resolve",
    ):
        assert name in FOUNDATION_TOOL_NAMES


class TestArtifactFeedbackTools:
    def test_send_resolves_the_link_and_posts_one_markdown_body(self):
        mod = _import_mod()
        stored = {"id": "afb_1", "status": "open", "version_number": 2}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            client.get = AsyncMock(return_value=_mock_resp({"id": "PubId_456", "share_id": "ShareTok_123"}))
            client.post = AsyncMock(return_value=_mock_resp(stored, status=201))
            result = _run(mod.artifact_feedback_send(LINK, "## Notes\n\nSharper.", title="Round 1", version=2))

        assert result == stored
        assert client.get.call_args[0][0].endswith("/api/artifacts/by-share/ShareTok_123")
        assert client.post.call_args[0][0].endswith("/api/artifacts/PubId_456/feedback")
        assert client.post.call_args[1]["json"] == {"body": "## Notes\n\nSharper.", "title": "Round 1", "version": 2}

    def test_list_passes_the_status_filter(self):
        mod = _import_mod()
        listed = {"data": [], "scope": "all", "counts": {"open": 0}}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            client.get = AsyncMock(side_effect=[_mock_resp({}, status=404), _mock_resp(listed)])
            result = _run(mod.artifact_feedback_list("PubId_456", status="open"))

        assert result == listed
        assert client.get.call_args[0][0].endswith("/api/artifacts/PubId_456/feedback")
        assert client.get.call_args[1]["params"] == {"status": "open"}

    def test_get_reads_one(self):
        mod = _import_mod()
        row = {"id": "afb_1", "body_markdown": "# Full"}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            client.get = AsyncMock(return_value=_mock_resp(row))
            result = _run(mod.artifact_feedback_get("https://agnes.example.com/artifacts/PubId_456", "afb_1"))

        # A detail-page URL names the id itself: no by-share lookup.
        assert result == row and client.get.call_count == 1
        assert client.get.call_args[0][0].endswith("/api/artifacts/PubId_456/feedback/afb_1")

    def test_resolve_patches_addressed_in_version(self):
        mod = _import_mod()
        row = {"id": "afb_1", "status": "addressed", "addressed_in_version": 3}

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            client.get = AsyncMock(return_value=_mock_resp({}, status=404))
            client.patch = AsyncMock(return_value=_mock_resp(row))
            result = _run(mod.artifact_feedback_resolve("PubId_456", "afb_1", "addressed", addressed_in_version=3))

        assert result == row
        assert client.patch.call_args[0][0].endswith("/api/artifacts/PubId_456/feedback/afb_1")
        assert client.patch.call_args[1]["json"] == {"status": "addressed", "addressed_in_version": 3}

    def test_a_link_nobody_can_read_raises_instead_of_guessing(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            client.get = AsyncMock(return_value=_mock_resp({"detail": {"error": "publication_not_found"}}, status=404))
            client.post = AsyncMock()
            with pytest.raises(Exception):  # noqa: B017 — the HTTP error surfaces as-is
                _run(mod.artifact_feedback_send(LINK, "x"))
        client.post.assert_not_called()

    def test_every_single_artifact_tool_accepts_a_link(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            client = MC.return_value.__aenter__.return_value
            client.get = AsyncMock(
                side_effect=[_mock_resp({"id": "PubId_456"}), _mock_resp({"data": [], "head_version": 1})]
            )
            _run(mod.artifact_versions(LINK))

        assert client.get.call_args[0][0].endswith("/api/artifacts/PubId_456/versions")


# ── wave 3 item 3: every Artifacts UI action on MCP ─────────────────────────
#
# One row per new tool (or new argument on an existing one): the call, the
# HTTP verb it must use, the route it must reach and the body it must send.
# `REF` is a detail-page URL, which names the id itself, so no by-share
# lookup is interleaved with the tool's own call.

REF = "https://agnes.example.com/artifacts/P1"

_NEW_TOOLS = (
    "artifact_settings",
    "artifact_share_get",
    "artifact_unshare",
    "artifact_password",
    "artifact_rotate_link",
    "artifact_trash",
    "artifact_restore",
    "artifact_purge",
    "artifact_version_delete",
    "artifact_pin_head",
    "artifact_comment_reply",
    "artifact_comment_resolve",
    "artifact_comment_delete",
    "artifact_invitation_list",
    "artifact_invitation_create",
    "artifact_invitation_update",
    "artifact_invitation_revoke",
    "artifact_webhook_list",
    "artifact_webhook_remove",
    "artifact_tag_list",
    "design_system_create",
    "design_system_version_add",
    "design_system_fork",
    "design_system_delete",
    "design_system_import_examples",
    "admin_artifacts_usage",
    "admin_artifacts_transfer",
)


def test_ui_parity_tools_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    missing = [name for name in _NEW_TOOLS if name not in FOUNDATION_TOOL_NAMES]
    assert not missing, missing


def _call(fn_name: str, *args, responses: dict[str, Any] | None = None, **kwargs):
    """Run one tool with every httpx verb mocked; return (result, client)."""
    mod = _import_mod()
    responses = responses or {}
    with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
        tv.get.return_value = "tok"
        client = MC.return_value.__aenter__.return_value
        for verb in ("get", "post", "put", "patch", "delete"):
            value = responses.get(verb, {"ok": True})
            if isinstance(value, list) and value and isinstance(value[0], (dict, list)) and verb in responses:
                setattr(client, verb, AsyncMock(side_effect=[_mock_resp(v) for v in value]))
            else:
                setattr(client, verb, AsyncMock(return_value=_mock_resp(value)))
        result = _run(getattr(mod, fn_name)(*args, **kwargs))
    return result, client


_ROUTE_CASES = [
    # (tool, args, kwargs, verb, url suffix, json body or None to skip)
    (
        "artifact_settings",
        (REF,),
        {"status": "final", "reader_menu": False},
        "patch",
        "/api/artifacts/P1",
        {"status": "final", "reader_menu": False},
    ),
    (
        "artifact_settings",
        (REF,),
        {
            "accept_versions_mode": "anyone",
            "comments_mode": "off",
            "instance_audience": "shared",
            "readership_enabled": True,
            "title": "T",
        },
        "patch",
        "/api/artifacts/P1",
        {
            "accept_versions_mode": "anyone",
            "comments_mode": "off",
            "instance_audience": "shared",
            "readership_enabled": True,
            "title": "T",
        },
    ),
    ("artifact_password", (REF,), {"password": "s3cret"}, "put", "/api/artifacts/P1/password", {"password": "s3cret"}),
    ("artifact_rotate_link", (REF,), {}, "post", "/api/artifacts/P1/rotate-link", None),
    ("artifact_restore", (REF,), {}, "post", "/api/artifacts/P1/restore", None),
    ("artifact_pin_head", (REF,), {"version": 3}, "put", "/api/artifacts/P1/head", {"mode": "pinned", "number": 3}),
    ("artifact_pin_head", (REF,), {}, "put", "/api/artifacts/P1/head", {"mode": "latest"}),
    (
        "artifact_comment_reply",
        (REF, "th1", "Agreed."),
        {},
        "post",
        "/api/artifacts/P1/comments/th1/replies",
        {"body": "Agreed."},
    ),
    (
        "artifact_comment_resolve",
        (REF, "th1"),
        {},
        "post",
        "/api/artifacts/P1/comments/th1/resolve",
        {"resolved": True},
    ),
    (
        "artifact_comment_resolve",
        (REF, "th1"),
        {"reopen": True},
        "post",
        "/api/artifacts/P1/comments/th1/resolve",
        {"resolved": False},
    ),
    ("artifact_invitation_list", (REF,), {}, "get", "/api/artifacts/P1/invitations", None),
    (
        "artifact_invitation_create",
        (REF, "Jana"),
        {"may_propose": False},
        "post",
        "/api/artifacts/P1/invitations",
        {"name": "Jana", "may_propose": False},
    ),
    (
        "artifact_invitation_update",
        (REF, "inv1", True),
        {},
        "patch",
        "/api/artifacts/P1/invitations/inv1",
        {"may_propose": True},
    ),
    ("artifact_webhook_list", (REF,), {}, "get", "/api/artifacts/P1/webhooks", None),
    ("artifact_tag_list", (), {}, "get", "/api/artifacts/tags", None),
    (
        "design_system_create",
        ("acme", "Acme"),
        {"description": "Brand"},
        "post",
        "/api/design-systems",
        {"slug": "acme", "name": "Acme", "description": "Brand"},
    ),
    (
        "design_system_version_add",
        ("acme", {"tokens": {}}),
        {},
        "post",
        "/api/design-systems/acme/versions",
        {"bundle": {"tokens": {}}},
    ),
    (
        "design_system_fork",
        ("acme", "acme-dark", "Acme dark"),
        {},
        "post",
        "/api/design-systems/acme/fork",
        {"slug": "acme-dark", "name": "Acme dark"},
    ),
    ("design_system_import_examples", (), {}, "post", "/api/admin/design-systems/import-examples", None),
    ("admin_artifacts_usage", (), {}, "get", "/api/admin/artifacts/usage", None),
    (
        "admin_artifacts_transfer",
        ("P1", "u-2"),
        {},
        "post",
        "/api/admin/artifacts/P1/transfer-ownership",
        {"new_owner_user_id": "u-2"},
    ),
]


@pytest.mark.parametrize(("tool", "args", "kwargs", "verb", "suffix", "body"), _ROUTE_CASES)
def test_ui_parity_tool_reaches_its_route(tool, args, kwargs, verb, suffix, body):
    _result, client = _call(tool, *args, **kwargs)
    mock = getattr(client, verb)
    assert mock.called, f"{tool} never issued {verb.upper()}"
    assert mock.call_args[0][0].endswith(suffix), mock.call_args[0][0]
    if body is not None:
        assert mock.call_args[1]["json"] == body


_DELETE_CASES = [
    ("artifact_password", (REF,), {"clear": True}, "/api/artifacts/P1/password"),
    ("artifact_trash", (REF,), {}, "/api/artifacts/P1"),
    ("artifact_purge", (REF,), {"confirm": True}, "/api/artifacts/P1/purge"),
    ("artifact_version_delete", (REF, 4), {}, "/api/artifacts/P1/versions/4"),
    ("artifact_comment_delete", (REF, "th1"), {}, "/api/artifacts/P1/comments/th1"),
    ("artifact_invitation_revoke", (REF, "inv1"), {}, "/api/artifacts/P1/invitations/inv1"),
    ("artifact_webhook_remove", (REF, "wh1"), {}, "/api/artifacts/P1/webhooks/wh1"),
    ("design_system_delete", ("acme",), {}, "/api/design-systems/acme"),
    ("design_system_delete", ("acme",), {"version": 2}, "/api/design-systems/acme/versions/2"),
]


@pytest.mark.parametrize(("tool", "args", "kwargs", "suffix"), _DELETE_CASES)
def test_ui_parity_delete_tools(tool, args, kwargs, suffix):
    mod = _import_mod()
    with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
        tv.get.return_value = "tok"
        client = MC.return_value.__aenter__.return_value
        client.delete = AsyncMock(return_value=_mock_resp(None, status=204))
        result = _run(getattr(mod, tool)(*args, **kwargs))
    assert client.delete.call_args[0][0].endswith(suffix)
    assert isinstance(result, dict) and result.get("ok") is True


def test_purge_refuses_without_confirm():
    mod = _import_mod()
    with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
        tv.get.return_value = "tok"
        client = MC.return_value.__aenter__.return_value
        client.delete = AsyncMock()
        with pytest.raises(ValueError, match="confirm"):
            _run(mod.artifact_purge(REF))
    client.delete.assert_not_called()


def test_password_needs_exactly_one_of_password_or_clear():
    mod = _import_mod()
    with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient"):
        tv.get.return_value = "tok"
        with pytest.raises(ValueError):
            _run(mod.artifact_password(REF))
        with pytest.raises(ValueError):
            _run(mod.artifact_password(REF, password="x", clear=True))


def test_password_never_echoes_the_password_back():
    result, _client = _call("artifact_password", REF, password="s3cret", responses={"put": {"id": "P1"}})
    assert "s3cret" not in repr(result)


def test_settings_puts_visibility_first_then_patches_the_rest():
    result, client = _call(
        "artifact_settings",
        REF,
        visibility="public",
        status="draft",
        responses={"put": {"visibility": "public"}, "patch": {"id": "P1", "status": "draft"}},
    )
    assert client.put.call_args[0][0].endswith("/api/artifacts/P1/visibility")
    assert client.put.call_args[1]["json"] == {"visibility": "public"}
    assert client.patch.call_args[1]["json"] == {"status": "draft"}
    assert result == {"id": "P1", "status": "draft"}


def test_settings_with_only_visibility_does_not_patch():
    result, client = _call("artifact_settings", REF, visibility="instance", responses={"put": {"id": "P1"}})
    assert client.put.called and not client.patch.called
    assert result == {"id": "P1"}


def test_settings_without_changes_reads_the_artifact():
    result, client = _call("artifact_settings", REF, responses={"get": {"id": "P1", "status": "draft"}})
    assert client.get.call_args[0][0].endswith("/api/artifacts/P1")
    assert not client.patch.called and not client.put.called
    assert result["status"] == "draft"


def test_share_get_resolves_group_names():
    state = {"visibility": "shared", "group_ids": ["g1"], "levels": {"g1": "manage"}}
    groups = [{"id": "g1", "name": "Finance", "is_everyone": False}]
    result, client = _call("artifact_share_get", REF, responses={"get": [state, groups]})
    assert client.get.call_args_list[0][0][0].endswith("/api/sharing/publication/P1")
    assert result["groups"] == [{"id": "g1", "name": "Finance"}]
    assert result["levels"] == {"g1": "manage"}


def test_unshare_drops_the_group_and_its_level():
    state = {"group_ids": ["g1", "g2"], "levels": {"g1": "manage", "g2": "contribute"}}
    groups = [{"id": "g1", "name": "Finance"}, {"id": "g2", "name": "Sales"}]
    _result, client = _call("artifact_unshare", REF, "finance", responses={"get": [groups, state]})
    assert client.put.call_args[0][0].endswith("/api/sharing/publication/P1")
    assert client.put.call_args[1]["json"] == {"group_ids": ["g2"], "levels": {"g2": "contribute"}}


def test_versions_with_number_reads_one_version():
    _result, client = _call("artifact_versions", REF, number=2, responses={"get": {"number": 2}})
    assert client.get.call_args[0][0].endswith("/api/artifacts/P1/versions/2")


def test_list_passes_sort_and_live_filter():
    _result, client = _call("artifact_list", sort="opens", has_live_data=True, responses={"get": {"data": []}})
    params = client.get.call_args[1]["params"]
    assert params["sort"] == "opens" and params["has_live_data"] is True


def test_audience_without_groups_or_clear_reads():
    result, client = _call(
        "admin_artifacts_audience", "sa1", responses={"get": {"service_account_id": "sa1", "group_ids": ["g1"]}}
    )
    assert client.get.call_args[0][0].endswith("/api/admin/service-accounts/sa1/artifact-audience")
    assert not client.put.called
    assert result["group_ids"] == ["g1"]


def test_audience_empty_list_still_sets_no_group():
    _result, client = _call("admin_artifacts_audience", "sa1", group_ids=[], responses={"put": {"group_ids": []}})
    assert client.put.call_args[1]["json"] == {"group_ids": []}


def test_design_system_create_with_bundle_pushes_version_one():
    _result, client = _call(
        "design_system_create",
        "acme",
        "Acme",
        bundle={"tokens": {}},
        responses={"post": [{"id": "ds_1", "slug": "acme"}, {"number": 1, "warnings": []}]},
    )
    urls = [c[0][0] for c in client.post.call_args_list]
    assert urls[0].endswith("/api/design-systems")
    assert urls[1].endswith("/api/design-systems/ds_1/versions")
    assert client.post.call_args_list[1][1]["json"] == {"bundle": {"tokens": {}}}
