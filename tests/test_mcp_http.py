"""Tests for Agnes HTTP MCP server (app/api/mcp_http.py).

Verifies:
- Auth middleware: 401 without token, 401 with invalid token, pass with valid PAT
- SSE endpoint starts and emits an event stream
- Each tool makes the expected self-calls and returns the right shape
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ── helpers ─────────────────────────────────────────────────────────────────────


def _run(coro):
    """Run a coroutine synchronously (no pytest-asyncio dependency)."""
    return asyncio.run(coro)


def _mock_resp(data: Any, status: int = 200) -> MagicMock:
    """Build a mock httpx response."""
    r = MagicMock()
    r.status_code = status
    r.json.return_value = data
    r.raise_for_status = MagicMock()
    return r


def _import_mod():
    pytest.importorskip("mcp", reason="mcp package not installed")
    import app.api.mcp_http as mod

    return mod


# ── auth middleware ─────────────────────────────────────────────────────────────


class TestAuthMiddleware:
    def test_no_token_returns_401(self, seeded_app):
        r = seeded_app["client"].get("/api/mcp/sse")
        assert r.status_code == 401

    def test_bad_token_returns_401(self, seeded_app):
        r = seeded_app["client"].get("/api/mcp/sse", headers={"Authorization": "Bearer not-a-real-jwt"})
        assert r.status_code == 401

    def test_valid_token_passes_through_to_mcp(self, seeded_app):
        """_AuthMiddleware calls the underlying ASGI app when the token is valid."""
        import asyncio

        from app.api.mcp_http import _AuthMiddleware

        tok = seeded_app["analyst_token"]
        reached = []

        async def _inner_app(scope, receive, send):
            reached.append(True)

        middleware = _AuthMiddleware(_inner_app)
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {tok}".encode())],
        }
        asyncio.run(middleware(scope, None, None))
        assert reached, "Middleware did not call inner app with valid token"

    def test_sets_current_user_id_during_request(self, seeded_app):
        """_AuthMiddleware exposes the resolved caller id via _current_user_id
        for the duration of the request (read by passthrough closures so a
        per_user source forwards the caller's own credential), and resets it
        after."""
        import asyncio

        from app.api.mcp_http import _AuthMiddleware, _current_user_id

        tok = seeded_app["analyst_token"]
        seen = {}

        async def _inner_app(scope, receive, send):
            seen["uid"] = _current_user_id.get()

        middleware = _AuthMiddleware(_inner_app)
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {tok}".encode())],
        }
        asyncio.run(middleware(scope, None, None))
        assert seen["uid"] == "analyst1"
        # Reset after the request — no leak into the next context.
        assert _current_user_id.get() == ""

    def test_query_param_token_rejected_by_default(self, seeded_app):
        """#1656 audit follow-up: the ?token= fallback is now OFF by default.

        A request carrying ONLY ?token= must be refused exactly like a fully
        unauthenticated request — same 401 shape, same `no_token` reason as
        `test_no_token_returns_401` above — and the token must never be
        echoed back in the response.
        """
        tok = seeded_app["analyst_token"]
        r = seeded_app["client"].get(f"/api/mcp/sse?token={tok}")
        assert r.status_code == 401
        assert r.json()["reason"] == "no_token", "must read exactly like a fully missing credential"
        assert tok not in r.text, "the token must never be echoed back"

    def test_query_param_token_passes_through_when_explicitly_enabled(self, seeded_app, monkeypatch):
        """Off by default (#1656) does not mean gone: the escape hatch still
        works for an operator who explicitly opts back in."""
        import asyncio

        from app.api.mcp_http import _AuthMiddleware

        monkeypatch.setenv("AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN", "true")

        tok = seeded_app["analyst_token"]
        reached = []

        async def _inner_app(scope, receive, send):
            reached.append(True)

        middleware = _AuthMiddleware(_inner_app)
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": f"token={tok}".encode(),
            "headers": [],
        }
        asyncio.run(middleware(scope, None, None))
        assert reached, "?token= param did not reach inner app with the fallback explicitly enabled"

    def test_query_param_token_still_yields_an_authorization_header(self, seeded_app, monkeypatch):
        """Every foundation tool gets its credential from `headers_fn()`, and
        the facts tools additionally resolve a caller out of it
        (`_graph_caller`). Both would break for a `?token=`-authenticated SSE
        session if the middleware left that path without an Authorization
        header — so pin that it normalizes the query param into the same
        `_current_token` the header path sets, which is what `_headers()`
        synthesizes from (raised as a question in review on #1652).

        Requires explicitly enabling the fallback now that it defaults to
        off (#1656)."""
        import asyncio

        from app.api.mcp.foundation_tools import _graph_caller
        from app.api.mcp_http import _AuthMiddleware, _headers

        monkeypatch.setenv("AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN", "true")

        tok = seeded_app["analyst_token"]
        seen: dict = {}

        async def _inner_app(scope, receive, send):
            seen["headers"] = _headers()
            seen["caller_id"] = (_graph_caller(_headers) or {}).get("id")

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": f"token={tok}".encode(),
            "headers": [],
        }
        asyncio.run(_AuthMiddleware(_inner_app)(scope, None, None))

        assert seen["headers"]["Authorization"] == f"Bearer {tok}"
        assert seen["caller_id"] == "analyst1", "facts tools must authenticate a ?token= session"

    def test_query_param_token_explicit_enable_warns_once(self, seeded_app, monkeypatch):
        """Explicit enable => accepted, AND the CWE-598 warning fires exactly
        once per process even across multiple requests (module-level latch).

        `monkeypatch` reverts both the warned-flag and the patched logger
        after the test, so this cannot leak the "already warned" state into
        another test.
        """
        import asyncio

        import app.api.mcp_http as mod

        monkeypatch.setenv("AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN", "true")
        monkeypatch.setattr(mod, "_query_param_token_warned", False)
        warnings: list = []
        monkeypatch.setattr(mod.logger, "warning", lambda *a, **k: warnings.append((a, k)))

        tok = seeded_app["analyst_token"]
        reached = []

        async def _inner_app(scope, receive, send):
            reached.append(True)

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": f"token={tok}".encode(),
            "headers": [],
        }
        middleware = mod._AuthMiddleware(_inner_app)
        asyncio.run(middleware(scope, None, None))
        asyncio.run(middleware(scope, None, None))

        assert len(reached) == 2, "?token= must be accepted on every request once explicitly enabled"
        assert len(warnings) == 1, f"CWE-598 warning must fire exactly once per process, fired {len(warnings)}x"

    def test_query_param_token_can_be_disabled(self, seeded_app, monkeypatch):
        """`mcp.allow_query_param_token=false` keeps the fallback off (401).

        F-3, 2026-08-05 audit / #1656 follow-up: a token in the query string
        lands in every request log (CWE-598). Off is the default since the
        #1656 follow-up; this pins that an explicit `false` — e.g. an
        operator's saved config from before the flip — still rejects it.
        """
        import asyncio

        from app.api.mcp_http import _AuthMiddleware

        monkeypatch.setenv("AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN", "false")

        tok = seeded_app["analyst_token"]
        reached = []
        sent = []

        async def _inner_app(scope, receive, send):
            reached.append(True)

        async def _send(msg):
            sent.append(msg)

        middleware = _AuthMiddleware(_inner_app)
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": f"token={tok}".encode(),
            "headers": [],
        }
        asyncio.run(middleware(scope, None, _send))

        assert not reached, "?token= reached the inner app with the flag off"
        assert any(m.get("type") == "http.response.start" and m.get("status") == 401 for m in sent)

    def test_header_auth_still_works_with_query_param_disabled(self, seeded_app, monkeypatch):
        """Turning the fallback off must not touch the Authorization header path."""
        import asyncio

        from app.api.mcp_http import _AuthMiddleware

        monkeypatch.setenv("AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN", "false")

        tok = seeded_app["analyst_token"]
        reached = []

        async def _inner_app(scope, receive, send):
            reached.append(True)

        middleware = _AuthMiddleware(_inner_app)
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {tok}".encode())],
        }
        asyncio.run(middleware(scope, None, None))

        assert reached, "header auth broke when the query-param fallback was disabled"

    def test_header_pat_still_works_on_both_transports_with_fallback_off(self, seeded_app):
        """Regression pin for cb1c4407b (PAT works on both HTTP transports):
        a header-based PAT keeps authenticating the SSE transport (this
        module) AND the Streamable-HTTP transport (app/api/mcp_streamable.py)
        now that the query-param fallback defaults to off (#1656). The two
        mechanisms are independent, but this pins that flipping one did not
        regress the other. See tests/test_mcp_transport_auth_parity.py for
        the fuller per-transport credential matrix cb1c4407b introduced.
        """
        import asyncio

        from app.api.mcp_http import _AuthMiddleware
        from app.auth.mcp_oauth import AgnesMCPOAuthProvider
        from tests.test_mcp_transport_auth_parity import _mint_pat

        pat, _ = _mint_pat()
        reached = []

        async def _inner_app(scope, receive, send):
            reached.append(True)

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/mcp/sse",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {pat}".encode())],
        }
        asyncio.run(_AuthMiddleware(_inner_app)(scope, None, None))
        assert reached, "header PAT must still authenticate the SSE transport"

        verified = asyncio.run(AgnesMCPOAuthProvider().load_access_token(pat))
        assert verified is not None, "header PAT must still authenticate the streamable transport"
        assert verified.subject == "analyst1"

    def test_sse_client_disconnect_ends_the_stream_without_a_second_response(self, seeded_app):
        from tests.test_mcp_transport_auth_parity import _mint_pat

        pat, _ = _mint_pat()
        sent: list[dict] = []
        received = 0

        async def receive():
            nonlocal received
            received += 1
            if received == 1:
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 50000),
            "root_path": "",
            "path": "/api/mcp/sse",
            "raw_path": b"/api/mcp/sse",
            "query_string": b"",
            "headers": [(b"host", b"testserver"), (b"authorization", f"Bearer {pat}".encode())],
        }

        async def drive():
            await asyncio.wait_for(seeded_app["client"].app(scope, receive, send), timeout=20)

        asyncio.run(drive())
        starts = [m for m in sent if m["type"] == "http.response.start"]
        assert [m["status"] for m in starts] == [200]
        assert any(b"event: endpoint" in m.get("body", b"") for m in sent)


# ── tool registration ────────────────────────────────────────────────────────────


# ── catalog tool ────────────────────────────────────────────────────────────────


# ── schema tool ─────────────────────────────────────────────────────────────────


# ── describe tool ───────────────────────────────────────────────────────────────


# ── query tool ──────────────────────────────────────────────────────────────────


# ── effective_access tool (issue #2147) ─────────────────────────────────────────


def _effective_access_payload() -> dict:
    return {
        "is_admin": False,
        "items": [],
        "tables": [
            {
                "table_id": "invoices",
                "policy": {"applies": False, "rows_visible": None, "reason": "ok", "note": None},
            },
            {
                "table_id": "orders",
                "policy": {"applies": True, "rows_visible": 0, "reason": "empty_slice", "note": None},
            },
        ],
    }


class TestEffectiveAccessTool:
    def test_unknown_table_returns_a_not_granted_answer_not_an_error(self):
        """A table absent from the caller's effective-access list — wrong id,
        or a real table the caller cannot access — is a legitimate answer
        ("you have no access"), not a tool failure (live incident,
        2026-09-09: a caller asking about an ungranted table got a raw
        'Error executing tool' card instead of a plain no)."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=_mock_resp(_effective_access_payload())
            )
            result = _run(mod.effective_access(table="does-not-exist"))

        assert result["table_id"] == "does-not-exist"
        assert result["granted"] is False
        assert "catalog" in result["note"]

    def test_unknown_table_note_does_not_reveal_existence(self):
        """The same not-granted answer must come back whether the table is
        registered-but-ungranted or does not exist at all — the note may
        not vary by that distinction, or the tool becomes an existence
        oracle for tables the caller cannot otherwise learn about."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=_mock_resp(_effective_access_payload())
            )
            registered_but_ungranted = _run(mod.effective_access(table="bi_chargeability"))
            never_registered = _run(mod.effective_access(table="totally-made-up"))

        assert registered_but_ungranted["granted"] is False
        assert never_registered["granted"] is False
        # Same shape, same wording template — only the echoed table id differs.
        assert registered_but_ungranted["note"].replace("bi_chargeability", "X") == never_registered["note"].replace(
            "totally-made-up", "X"
        )

    def test_catalog_lookup_failure_surfaces_the_failure_not_a_false_negative(self):
        """A direct id miss falls through to a `/api/v2/catalog` call to try
        resolving `table` as a human name. If THAT call itself fails (a
        transient REST error, not "no such table"), the tool must raise —
        never answer `granted: false`, which would tell the caller a
        definitive "you do not have access" for something this tool never
        actually managed to check."""
        import httpx

        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            effective_access_resp = _mock_resp(_effective_access_payload())
            catalog_failure_resp = _mock_resp({}, status=500)
            catalog_failure_resp.text = "internal error"
            catalog_failure_resp.reason_phrase = "Internal Server Error"
            catalog_failure_resp.request = httpx.Request("GET", "http://server/api/v2/catalog")
            MC.return_value.__aenter__.return_value.get = AsyncMock(
                side_effect=[effective_access_resp, catalog_failure_resp]
            )
            with pytest.raises(httpx.HTTPStatusError, match="internal error"):
                _run(mod.effective_access(table="bi_chargeability"))

    def test_a_table_in_a_granted_but_unsubscribed_package_gets_the_subscribe_hint(self):
        mod = _import_mod()
        payload = _effective_access_payload()
        payload["table_stack_hint"] = {
            "table_id": "bi_chargeability",
            "available_in": [{"id": "pkg_people", "name": "People"}],
        }

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get = AsyncMock(return_value=_mock_resp(payload))
            MC.return_value.__aenter__.return_value.get = get
            result = _run(mod.effective_access(table="Bi_Chargeability"))

        assert get.call_args_list[0].kwargs["params"] == {"table": "Bi_Chargeability"}
        assert result["table_id"] == "bi_chargeability"
        assert result["granted"] is False
        assert result["in_stack"] is False
        assert result["available_in"] == [{"id": "pkg_people", "name": "People"}]
        assert "stack_subscribe" in result["next_step"]
        assert "pkg_people" in result["next_step"]


# ── stack tools (issue #621) ──────────────────────────────────────────────────────


class TestStoreStatusTool:
    def test_returns_findings_and_quality_issues_from_the_status_payload(self):
        mod = _import_mod()
        data = {
            "entity_id": "e1",
            "submission": {
                "status": "blocked_llm",
                "findings": [{"severity": "high", "file": "run.sh", "message": "bad"}],
                "content_quality": {"verdict": "fail", "issues": [{"file": "SKILL.md", "issue": "weak"}]},
            },
        }

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp(data))
            MC.return_value.__aenter__.return_value.get = mock_get
            result = _run(mod.store_status("e1"))

        assert result["submission"]["findings"][0]["message"] == "bad"
        assert result["submission"]["content_quality"]["issues"][0]["issue"] == "weak"
        assert "/api/store/entities/e1/status" in mock_get.call_args[0][0]

    def test_docstring_tells_the_agent_findings_are_returned(self):
        mod = _import_mod()
        assert "findings" in (mod.store_status.__doc__ or "")


# ── marketplace lifecycle tools (agent-management triple-surface parity) ────────


class TestMarketplaceLifecycleTools:
    """MCP mirrors of `agnes marketplace search/detail/add/remove` and
    `agnes store update/delete` — full agent/skill lifecycle without a CLI."""

    def test_tools_accept_tab_prefixed_search_ids(self):
        """Ids exactly as `/api/marketplace/items` prints them — `curated-<mid>/<plugin>`,
        `flea-<uuid>` — must route to the bare-form REST paths (Devin Review on #982)."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            mock_get = AsyncMock(return_value=_mock_resp({"type": "agent"}))
            mock_post = AsyncMock(return_value=_mock_resp({"installed": True}))
            MC.return_value.__aenter__.return_value.get = mock_get
            MC.return_value.__aenter__.return_value.post = mock_post
            _run(mod.marketplace_detail("curated-eng/reviewer"))
            _run(mod.marketplace_detail("flea-ent_9"))
            _run(mod.marketplace_add("curated-eng/reviewer"))
            _run(mod.marketplace_add("flea-ent_9"))

        get_urls = [c[0][0] for c in mock_get.call_args_list]
        assert "/api/marketplace/curated/eng/reviewer" in get_urls[0]
        assert "/api/marketplace/flea/ent_9/detail" in get_urls[1]
        post_urls = [c[0][0] for c in mock_post.call_args_list]
        assert "/api/marketplace/curated/eng/reviewer/install" in post_urls[0]
        assert "/api/store/entities/ent_9/install" in post_urls[1]


# ── server_info tool ────────────────────────────────────────────────────────────


class TestServerInfoTool:
    def test_an_unreadable_authority_check_omits_the_flag_rather_than_denying(self):
        """Absent, never ``False``. A caller reasoning about its own authority
        must be able to tell "could not read it" from "you are not an admin";
        collapsing the two is how the prompt bug this guards against started.
        """
        mod = _import_mod()

        def _side(url, **kw):
            if "/api/health" in url:
                return _mock_resp({"status": "ok"})
            raise ConnectionError("refused")

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(side_effect=_side)
            result = _run(mod.server_info())

        assert "is_admin" not in result

    def test_every_path_it_reads_is_one_the_app_actually_serves(self, shared_app):
        """The regression this class missed for its whole life.

        Both transports read ``/api/me`` for the caller's email — a path the
        app does not serve, so the advertised ``user_email`` was never
        populated in production while this file's mocked-transport tests
        passed. Mocking the transport cannot catch that, so assert the URLs
        against the app's own route table instead.
        """
        import ast
        import re

        served = {getattr(r, "path", "") for r in shared_app.routes} - {""}

        def _paths_read_by_server_info(module_path: str) -> list[str]:
            """Every ``/api/...`` literal in ``server_info``'s executable body.

            Parsed rather than grepped, and with the docstring dropped: this
            function's own docstring names ``/api/me`` as the path that used
            to be read, which a text scan would pick up as a live call.
            """
            tree = ast.parse(Path(module_path).read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef) and node.name == "server_info":
                    body = node.body[1:] if ast.get_docstring(node) else node.body
                    src = "\n".join(ast.unparse(stmt) for stmt in body)
                    return re.findall(r"/api/[a-z0-9\-/_]+", src)
            raise AssertionError(f"no server_info in {module_path}")

        for module_path in ("app/api/mcp/foundation_tools.py", "cli/mcp/server.py"):
            paths = _paths_read_by_server_info(module_path)
            assert paths, f"extracted no paths from {module_path} — the guard would pass vacuously"
            for path in paths:
                assert path in served, f"{module_path}'s server_info reads {path}, which no route serves"


# ── activity tool (E3 slice 2 — unified Activity Center timeline) ───────────


class TestActivityTool:
    def test_half_cursor_cursor_id_missing_raises(self):
        """A partial cursor (only cursor_ts) used to be silently dropped —
        the tool forwarded neither half and the caller got an unlabeled
        page-one restart with no signal anything was wrong (PR #2400
        review, Finding A). It must raise instead, naming the missing half,
        and never reach the server."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get_mock = AsyncMock(return_value=_mock_resp({"rows": [], "next_cursor": None}))
            MC.return_value.__aenter__.return_value.get = get_mock
            with pytest.raises(ValueError, match="cursor_id"):
                _run(mod.activity(cursor_ts="2026-09-09T10:00:00+00:00"))
            get_mock.assert_not_called()

    def test_half_cursor_cursor_ts_missing_raises(self):
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get_mock = AsyncMock(return_value=_mock_resp({"rows": [], "next_cursor": None}))
            MC.return_value.__aenter__.return_value.get = get_mock
            with pytest.raises(ValueError, match="cursor_ts"):
                _run(mod.activity(cursor_id="abc-123"))
            get_mock.assert_not_called()

    def test_standalone_since_ts_without_cursor_raises(self):
        """since_ts is continuation-only (PR #2400 review round 2, Finding
        A) — setting it on a fresh (uncursored) read must raise locally,
        never silently reach the server as an unbounded read, and never
        reach the server at all."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get_mock = AsyncMock(return_value=_mock_resp({"rows": [], "next_cursor": None}))
            MC.return_value.__aenter__.return_value.get = get_mock
            with pytest.raises(ValueError, match="since_ts"):
                _run(mod.activity(since_ts="2026-09-09T09:00:00+00:00"))
            get_mock.assert_not_called()

    def test_forwards_since_ts_alongside_full_cursor(self):
        """since_ts pins the pagination floor a prior page computed
        (PR #2400 review, Finding B) — forwarded verbatim when present."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get_mock = AsyncMock(return_value=_mock_resp({"rows": [], "next_cursor": None}))
            MC.return_value.__aenter__.return_value.get = get_mock
            _run(
                mod.activity(
                    cursor_ts="2026-09-09T10:00:00+00:00",
                    cursor_id="abc-123",
                    since_ts="2026-09-09T09:00:00+00:00",
                )
            )

        params = get_mock.call_args.kwargs["params"]
        assert params["since_ts"] == "2026-09-09T09:00:00+00:00"

    def test_whitespace_only_cursor_id_is_forwarded_and_the_servers_400_propagates(self):
        """`bool(cursor_id)` only catches an EXACTLY-empty cursor_id — a
        whitespace-only one ("   ") is truthy in Python, so it passes the
        tool's own `bool(cursor_ts) != bool(cursor_id)` check and gets
        forwarded like any real id (PR #2400 follow-up: verified, not
        assumed, that this layer cannot silently reproduce the row-loss
        defect). The server's own guard (app/api/activity.py) is what
        actually rejects it — this tool has no local check for it — and
        that 400 must surface here as a loud error, never a silently
        accepted page."""
        import httpx

        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            resp = _mock_resp({"detail": "cursor_id must not be empty or whitespace-only."}, status=400)
            resp.text = "cursor_id must not be empty or whitespace-only."
            resp.reason_phrase = "Bad Request"
            resp.request = httpx.Request("GET", "http://server/api/admin/activity")
            get_mock = AsyncMock(return_value=resp)
            MC.return_value.__aenter__.return_value.get = get_mock

            with pytest.raises(httpx.HTTPStatusError, match="cursor_id"):
                _run(mod.activity(cursor_ts="2026-09-09T10:00:00+00:00", cursor_id="   "))

        # It really was forwarded, not silently dropped — confirms the
        # server-side guard is the layer actually doing the rejecting.
        params = get_mock.call_args.kwargs["params"]
        assert params["cursor_id"] == "   "

    def test_over_cap_since_minutes_is_clamped_and_disclosed(self):
        """A caller can ask for a window past the server's cap (`le=43200`,
        app/api/activity.py:82) — clamp locally and disclose the clamp in
        the response, instead of forwarding the raw value and surfacing the
        server's 422 validation dump as a tool error (live incident,
        2026-09-09: three retries with since_minutes=525600 — one year —
        each one a raw error, no hint at the actual limit)."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get_mock = AsyncMock(return_value=_mock_resp({"rows": [], "next_cursor": None}))
            MC.return_value.__aenter__.return_value.get = get_mock
            result = _run(mod.activity(since_minutes=525600))

        params = get_mock.call_args.kwargs["params"]
        assert params["since_minutes"] == 43200
        assert result["since_minutes_clamped"] == {"requested": 525600, "used": 43200}

    def test_exactly_at_cap_is_not_clamped(self):
        """The boundary itself (`le=43200`) is valid — clamping it would be
        a no-op that still (wrongly) claimed a clamp happened."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            get_mock = AsyncMock(return_value=_mock_resp({"rows": [], "next_cursor": None}))
            MC.return_value.__aenter__.return_value.get = get_mock
            result = _run(mod.activity(since_minutes=43200))

        params = get_mock.call_args.kwargs["params"]
        assert params["since_minutes"] == 43200
        assert "since_minutes_clamped" not in result


# ── admin_source_connections_list tool (issue #731 / live incident 2026-09-09) ──


class TestAdminSourceConnectionsListTool:
    def test_non_admin_gets_a_clean_admin_required_answer_not_an_error(self):
        """Two different non-admin callers hit this tool today and got a
        raw ``403 Forbidden — Admin access required`` tool-execution error.
        A non-admin caller cannot be filtered out of the static MCP tool
        list (registered once at server startup, not per-caller), so the
        tool itself must answer cleanly instead."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            resp = _mock_resp({"detail": "Admin access required"}, status=403)
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
            result = _run(mod.admin_source_connections_list())

        assert result["connections"] == []
        assert result["admin_required"] is True
        assert "admin" in result["note"].lower()

    def test_paused_elevation_names_the_real_reason(self):
        """An admin who has paused their own elevation is not the same case
        as a non-admin caller — the answer must say so, not claim they lack
        admin access outright."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            resp = _mock_resp({"detail": "admin_elevation_paused"}, status=403)
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
            result = _run(mod.admin_source_connections_list())

        assert result["admin_required"] is True
        assert result["reason"] == "admin_elevation_paused"
        assert "elevation" in result["note"].lower()

    def test_an_unrecognized_403_still_raises(self):
        """Only the two known admin-gate denials are swallowed into a clean
        answer — any other 403 detail must still surface as a loud error."""
        import httpx

        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            resp = _mock_resp({"detail": "something_else"}, status=403)
            resp.text = '{"detail": "something_else"}'
            resp.reason_phrase = "Forbidden"
            resp.request = httpx.Request("GET", "http://server/api/admin/source-connections")
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)

            with pytest.raises(httpx.HTTPStatusError):
                _run(mod.admin_source_connections_list())


# ── data_apps_list tool (issue live 2026-09-09) ──────────────────────────────


class TestDataAppsListTool:
    def test_disabled_feature_gets_a_clean_answer_not_an_error(self):
        """Listed even when ``data_apps.enabled`` is off (same static
        registration constraint as the admin tool above) — a caller hit
        this today and got a raw ``404 — data_apps_disabled`` tool error."""
        mod = _import_mod()

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            resp = _mock_resp({"detail": "data_apps_disabled"}, status=404)
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
            result = _run(mod.data_apps_list())

        assert result == {
            "error": "data_apps_disabled",
            "message": "Data apps are disabled on this instance.",
        }


# ── my_secret_test tool ──────────────────────────────────────────────────────


class TestMySecretTestTool:
    def test_403_remedy_reaches_the_model_instead_of_raising(self):
        """raise_for_status() would discard the response body and surface only
        a generic 'Forbidden' — the connect-here remedy in `detail` must reach
        the caller instead (audit finding on PR #919)."""
        mod = _import_mod()
        remedy = "not connected — visit /me/connections?source=src_test to add your token"

        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            resp = _mock_resp({"detail": remedy}, status=403)
            MC.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
            result = _run(mod.my_secret_test("src_test"))

        assert result == {"ok": False, "tool_count": None, "message": remedy}
        resp.raise_for_status.assert_not_called()


# ── tool_docs + progressive descriptions ────────────────────────────────────────


class TestToolDocs:
    def test_non_admin_cannot_read_admin_tool_docs_or_names(self, seeded_app):
        from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES
        from app.api.mcp_http import _current_user_id

        mod = _import_mod()
        token = _current_user_id.set("analyst1")
        try:
            for name in ("issue_queue_list", "admin_config_surface"):
                with pytest.raises(ValueError) as exc_info:
                    _run(mod.tool_docs(name))
                message = str(exc_info.value)
                assert "Unknown tool" in message
                assert not any(admin_name in message for admin_name in ADMIN_TOOL_NAMES), [
                    admin_name for admin_name in ADMIN_TOOL_NAMES if admin_name in message
                ]
        finally:
            _current_user_id.reset(token)

    def test_streamable_caller_cannot_read_admin_tool_docs(self, seeded_app):
        from app.api import mcp_streamable
        from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

        mod = _import_mod()
        with (
            patch.object(mcp_streamable, "_admin_gate_closed", return_value=False),
            patch.object(mcp_streamable, "_current_caller_id", return_value="analyst1"),
            pytest.raises(ValueError) as exc_info,
        ):
            _run(mod.tool_docs("issue_queue_list"))
        message = str(exc_info.value)
        assert "Unknown tool" in message
        assert not any(admin_name in message for admin_name in ADMIN_TOOL_NAMES), [
            admin_name for admin_name in ADMIN_TOOL_NAMES if admin_name in message
        ]

    def test_streamable_native_broker_gate_hides_admin_tool_docs(self, seeded_app):
        from app.api import mcp_streamable
        from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

        mod = _import_mod()
        with (
            patch.object(mcp_streamable, "_admin_gate_closed", return_value=True),
            patch.object(mcp_streamable, "_current_caller_id", return_value="admin1"),
            pytest.raises(ValueError) as exc_info,
        ):
            _run(mod.tool_docs("issue_queue_list"))
        message = str(exc_info.value)
        assert "Unknown tool" in message
        assert not any(admin_name in message for admin_name in ADMIN_TOOL_NAMES)

    def test_streamable_admin_can_read_admin_tool_docs(self, seeded_app):
        from app.api import mcp_streamable

        mod = _import_mod()
        with (
            patch.object(mcp_streamable, "_admin_gate_closed", return_value=False),
            patch.object(mcp_streamable, "_current_caller_id", return_value="admin1"),
        ):
            result = _run(mod.tool_docs("issue_queue_list"))
        assert result["tool"] == "issue_queue_list"
        assert result["docs"]

    def test_admin_can_read_admin_tool_docs(self, seeded_app):
        from app.api.mcp_http import _current_user_id

        mod = _import_mod()
        token = _current_user_id.set("admin1")
        try:
            result = _run(mod.tool_docs("issue_queue_list"))
        finally:
            _current_user_id.reset(token)
        assert result["tool"] == "issue_queue_list"
        assert result["docs"]

    def test_unresolved_caller_cannot_read_admin_tool_docs(self, seeded_app):
        from app.api import mcp_streamable
        from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

        mod = _import_mod()
        with (
            patch.object(mcp_streamable, "_admin_gate_closed", return_value=False),
            patch.object(mcp_streamable, "_current_caller_id", return_value=None),
            pytest.raises(ValueError) as exc_info,
        ):
            _run(mod.tool_docs("issue_queue_list"))
        message = str(exc_info.value)
        assert "Unknown tool" in message
        assert not any(admin_name in message for admin_name in ADMIN_TOOL_NAMES)

    def test_non_admin_can_read_non_admin_tool_docs(self, seeded_app):
        from app.api.mcp_http import _current_user_id

        mod = _import_mod()
        token = _current_user_id.set("analyst1")
        try:
            result = _run(mod.tool_docs("whoami"))
        finally:
            _current_user_id.reset(token)
        assert result["tool"] == "whoami"


# ── output-size guard ───────────────────────────────────────────────────────────


# ── search-result compaction (TCRD-287) ────────────────────────────────────────


def _big_search_payload(k: int = 10) -> dict:
    """Ten 3.2k-char chunks — the ~52k-char ``knowledge_search`` result the chat
    engine refused ("exceeds maximum allowed tokens") and wrote to a file the
    model could not read."""
    return {
        "query": "kůň",
        "results": [
            {
                "chunk_id": f"ch_{i}",
                "corpus_id": "col_0123456789abcdef",
                "file_id": f"cf_{i}",
                "filename": f"report-{i}.pdf",
                "ordinal": i,
                "text": ("Příliš žluťoučký kůň úpěl ďábelské ódy. " * 200)[:3_200],
                "score": 1.0,
                "confidence": "high",
                "matched_on": "body",
                "type": "chunk",
            }
            for i in range(k)
        ],
        "retrieval": "hybrid",
    }


class TestSearchCompaction:
    def _get(self, mod, coro_factory, resp_data):
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_resp(resp_data))
            return _run(coro_factory(mod))

    def test_knowledge_search_oversized_result_is_compacted_not_refused(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, SEARCH_WHOLE_HITS, wire_size

        mod = _import_mod()
        big = _big_search_payload()
        assert wire_size(big) > 30_000  # ten chunker-sized hits; the incident's 52k carried fifteen
        out = self._get(mod, lambda m: m.knowledge_search("kůň"), big)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"] is True
        assert len(out["results"]) == 10
        top = out["results"][:SEARCH_WHOLE_HITS]
        assert all("truncated_fields" not in h for h in top)
        assert all(sent["text"] in h["text"] for sent, h in zip(big["results"], top))
        assert all(h["truncated_fields"] == ["text"] for h in out["results"][SEARCH_WHOLE_HITS:])
        assert "collection_file_read" in out["truncated_note"]

    def test_collections_search_oversized_result_is_compacted_too(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        mod = _import_mod()
        big = _big_search_payload()
        out = self._get(mod, lambda m: m.collections_search("kůň"), big)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"] is True
        assert "collections_search" in out["truncated_note"]

    def test_the_text_fastmcp_puts_on_the_wire_is_inside_the_budget(self):
        """The assertion that matters for the incident: not the dict, the TEXT
        the MCP client receives and measures. Drive the tool through FastMCP's
        own call path and measure the content block it produces."""
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS

        mod = _import_mod()
        big = _big_search_payload()
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_resp(big))
            result = _run(mod.mcp.call_tool("knowledge_search", {"query": "kůň"}))
        content = result.content
        texts = [block.text for block in content if getattr(block, "type", "") == "text"]
        assert texts, "knowledge_search produced no text content block"
        assert sum(len(t) for t in texts) <= DEFAULT_SEARCH_MAX_CHARS


# ── MCP output-budget sweep (2026-09) ──────────────────────────────────────────
#
# `semantic_model_search`, `semantic_model_get`, `skills`, `documentation_api`
# and `collection_get` measured 66k-480k char single-call results on a
# production instance — all comfortably over the agent sandbox's real tool
# output cap even though several already carried an explicit `limit`/`k`.
# `graph_edges`/`graph_neighbors`/`graph_claims` are covered separately in
# tests/db_pg/test_graph_mcp_output_budget_pg.py (they call `graph_repo()`
# directly, not via a self-HTTP-call this module's mocking idiom can intercept).


class TestSemanticModelSearchToolBudget:
    def _get(self, mod, coro_factory, resp_data):
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_resp(resp_data))
            return _run(coro_factory(mod))

    def test_document_and_document_json_are_never_returned(self):
        """The root cause behind the measured 467k/480k-char results: the
        search endpoint's row carries the model's WHOLE Ossie document. A
        search hit never needs it — `semantic_model_get` is the documented
        way to read it — so it is stripped before the budget check even
        runs."""
        mod = _import_mod()
        resp = {
            "query": "revenue",
            "models": [
                {
                    "slug": "retail",
                    "name": "Retail",
                    "description": "d",
                    "document": "y" * 50_000,
                    "document_json": {"huge": "z" * 50_000},
                    "source": None,
                }
            ],
            "count": 1,
            "truncated": False,
        }
        out = self._get(mod, lambda m: m.semantic_model_search(query="revenue"), resp)
        assert out["models"] == [{"slug": "retail", "name": "Retail", "description": "d", "source": None}]

    def test_oversized_match_list_is_compacted_with_disclosure(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        mod = _import_mod()
        resp = {
            "query": "revenue",
            "models": [
                {"slug": f"m{i}", "name": f"Model {i}", "description": "d" * 3_000, "source": None} for i in range(30)
            ],
            "count": 30,
            "truncated": False,
        }
        out = self._get(mod, lambda m: m.semantic_model_search(query="revenue"), resp)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"] is True
        assert "semantic_model_get" in out["truncated_note"]
        assert "models" in out and isinstance(out["models"], list)


class TestSemanticModelGetPagination:
    def test_large_document_is_paged_and_chains_to_the_end(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS

        mod = _import_mod()
        doc = "x" * (DEFAULT_SEARCH_MAX_CHARS * 2 + 500)

        def _call(offset):
            with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
                tv.get.return_value = "tok"
                resp = _mock_resp(doc)
                resp.text = doc
                resp.content = doc.encode()
                resp.headers = {}
                MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
                return _run(mod.semantic_model_get(slug="retail", offset=offset))

        from src.mcp_tooling import wire_size

        page1 = _call(0)
        assert page1["truncated"] is True
        # Slightly under the raw budget — room is left for the wrapper
        # (content_hash, slug, truncated_note), verified via the actual
        # wire size rather than an exact raw-length match.
        assert wire_size(page1) <= DEFAULT_SEARCH_MAX_CHARS
        assert len(page1["document"]) > DEFAULT_SEARCH_MAX_CHARS * 0.9
        assert "offset=" in page1["truncated_note"]

        pages = [page1]
        offset = page1["next_offset"]
        while offset is not None:
            p = _call(offset)
            pages.append(p)
            offset = p["next_offset"]
        assert "".join(p["document"] for p in pages) == doc
        # content_hash is always of the FULL document, not whatever page was returned.
        assert len({p["content_hash"] for p in pages}) == 1


class TestSkillsToolBudget:
    def _get(self, mod, resp_data):
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_resp(resp_data))
            return _run(mod.skills())

    def test_oversized_skill_bodies_are_shortened_with_disclosure(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        mod = _import_mod()
        resp = {
            "skills": [
                {
                    "marketplace_id": "mkt",
                    "plugin_name": f"plugin-{i}",
                    "skill_name": f"skill-{i}",
                    "name": f"Skill {i}",
                    "description": "short",
                    "invocation": None,
                    "body": ("Do the thing. " * 400),
                }
                for i in range(15)
            ]
        }
        out = self._get(mod, resp)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"] is True
        assert "AGNES_MCP_SEARCH_MAX_CHARS" in out["truncated_note"]


class TestDocumentationApiPagination:
    def test_real_guide_is_paged_under_budget(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        mod = _import_mod()
        out = _run(mod.documentation_api())
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        if out["truncated"]:
            assert out["next_offset"] is not None
            assert "offset=" in out["truncated_note"]

            second = _run(mod.documentation_api(offset=out["next_offset"]))
            assert second["offset"] == out["next_offset"]


class TestCollectionGetBudget:
    def _get(self, mod, detail, files_page):
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(
                side_effect=[_mock_resp(detail), _mock_resp(files_page)]
            )
            return _run(mod.collection_get(collection_id="col_1"))

    def test_long_processing_detail_errors_are_shortened_with_disclosure(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        mod = _import_mod()
        detail = {"id": "col_1", "slug": "col-1", "name": "Col", "description": "d"}
        files = [
            {
                "file_id": f"cf_{i}",
                "corpus_id": "col_1",
                "filename": f"f{i}.pdf",
                "sha256": "x",
                "file_type": "pdf",
                "size_bytes": 10,
                "processing_status": "rejected",
                "processing_detail": ("error: could not parse the document. " * 200),
                "created_at": None,
            }
            for i in range(100)
        ]
        files_page = {"files": files, "total": 100, "limit": 25, "offset": 0}
        out = self._get(mod, detail, files_page)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"] is True
        assert "files" in out and isinstance(out["files"], list)

    def _files(self, n: int) -> list[dict]:
        return [
            {
                "file_id": f"cf_{i}",
                "corpus_id": "col_1",
                "filename": f"f{i}.pdf",
                "sha256": "x",
                "file_type": "pdf",
                "size_bytes": 10,
                "processing_status": "rejected",
                "processing_detail": ("error: could not parse the document. " * 200),
                "created_at": None,
            }
            for i in range(n)
        ]

    def test_dropped_files_expose_a_continuation_offset_past_what_was_kept(self):
        """The compacted page keeps a PREFIX of the requested files —
        retrying the SAME offset with a smaller `limit` (the previous
        wording) would return exactly the files already seen, a loop with
        no exit (Devin review on #2426). The continuation must skip past
        what was actually kept, and this is true even though the server's
        own `files_truncated` (computed before compaction, on the full
        100-file page) reads False — the last page can still be compacted."""
        mod = _import_mod()
        detail = {"id": "col_1", "slug": "col-1", "name": "Col", "description": "d"}
        files_page = {"files": self._files(100), "total": 100, "limit": 100, "offset": 0}
        out = self._get(mod, detail, files_page)
        kept = len(out["files"])
        assert 0 < kept < 100
        assert out["files_truncated"] is False
        assert out["files_next_offset"] == kept
        assert "same offset" not in out["truncated_note"]

    def test_continuation_offset_accounts_for_server_truncation_too(self):
        """Mid-collection page: both more files beyond the server page AND
        this page itself compacted. `files_next_offset` must reflect the
        actual kept count relative to the REAL (server-clamped) offset, not
        just the requested one."""
        mod = _import_mod()
        detail = {"id": "col_1", "slug": "col-1", "name": "Col", "description": "d"}
        files_page = {"files": self._files(100), "total": 500, "limit": 100, "offset": 200}
        out = self._get(mod, detail, files_page)
        kept = len(out["files"])
        assert 0 < kept < 100
        assert out["files_truncated"] is True
        assert out["files_next_offset"] == 200 + kept

    def test_a_long_source_scope_never_crowds_out_the_files(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        mod = _import_mod()
        paths = [f"Shared Documents/00_Customers/Customer {i:04d} Holdings/Engagements" for i in range(2_000)]
        detail = {
            "id": "col_1",
            "slug": "col-1",
            "name": "00_Customers",
            "description": "d",
            "source": {
                "type": "sharepoint",
                "type_label": "SharePoint",
                "connection_id": "conn-1",
                "connection_name": "Corp SharePoint",
                "connections": [{"id": "conn-1", "name": "Corp SharePoint"}],
                "paths": paths,
                "label": "SharePoint · Corp SharePoint · a, b (+1998 more)",
            },
        }
        files = [
            {
                "file_id": f"cf_{i}",
                "corpus_id": "col_1",
                "filename": f"f{i}.pdf",
                "sha256": "x",
                "file_type": "pdf",
                "size_bytes": 10,
                "path": paths[i],
                "processing_status": "ready",
                "processing_detail": None,
                "created_at": None,
            }
            for i in range(5)
        ]
        out = self._get(mod, detail, {"files": files, "total": 9_000, "limit": 5, "offset": 0})
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert [f["file_id"] for f in out["files"]] == [f["file_id"] for f in files]
        assert out["files_next_offset"] == 5
        kept = out["source"]["paths"]
        assert 0 < len(kept) < len(paths)
        assert kept == paths[: len(kept)]
        assert out["truncated_lists"]["source.paths"] == {"kept": len(kept), "total": len(paths)}
        assert "source.paths" in out["truncated_note"]
        assert "raise it" not in out["truncated_note"]


class TestCollectionsListBudget:
    def _list(self, mod, body):
        with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
            tv.get.return_value = "tok"
            MC.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_resp(body))
            return _run(mod.collections_list())

    def test_a_long_source_scope_is_cut_to_a_prefix_and_every_collection_stays(self):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        mod = _import_mod()
        paths = [f"Shared Documents/00_Customers/Customer {i:04d} Holdings/Engagements" for i in range(2_000)]
        items = [
            {"id": "col_small", "name": "Uploads", "description": "d", "source": None},
            {
                "id": "col_big",
                "name": "00_Customers",
                "description": "d",
                "source": {
                    "type": "sharepoint",
                    "type_label": "SharePoint",
                    "connections": [{"id": f"conn_{i}", "name": f"Conn {i}"} for i in range(3)],
                    "paths": paths,
                    "label": "x",
                },
            },
        ]
        out = self._list(mod, {"items": items})
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert [c["id"] for c in out["items"]] == ["col_small", "col_big"]
        kept = out["items"][1]["source"]["paths"]
        assert 0 < len(kept) < len(paths)
        assert kept == paths[: len(kept)]
        assert out["truncated"] is True
        assert out["truncated_lists"]["items[1].source.paths"] == {"kept": len(kept), "total": len(paths)}
        assert out["items"][1]["source"]["connections"] == items[1]["source"]["connections"]
        assert "1 list(s)" in out["truncated_note"]
