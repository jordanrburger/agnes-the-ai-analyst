"""Text-assertion contract for `deploy/caddy/Caddyfile.mtier` (spec §3.7:
"the proxy never removes the last healthy upstream ... falls through to a
maintenance page instead of hard-503ing everything").

No Caddy binary/Docker dependency here (the reference validation — `caddy
validate`/`caddy adapt` against a running container — was done manually
during development, see the PR); these are lightweight assertions on the
file's structure so a future edit can't silently drop the error-handling
block or the pre-existing `/metrics` deny rule.
"""

from __future__ import annotations

from pathlib import Path

_CADDYFILE = Path(__file__).resolve().parent.parent / "deploy" / "caddy" / "Caddyfile.mtier"


def _text() -> str:
    return _CADDYFILE.read_text()


def test_metrics_still_denied_with_404():
    text = _text()
    assert "@metrics path /metrics" in text
    assert "respond @metrics 404" in text


def test_handle_errors_covers_bad_gateway_and_unavailable_statuses():
    text = _text()
    assert "handle_errors 502 503 504" in text


def test_handle_errors_serves_static_html_maintenance_page_not_hard_503():
    text = _text()
    # Must respond with an actual body (a maintenance page), not bare
    # `respond 503` (Caddy's default empty-body error).
    assert "body <<HTML" in text
    assert "<!doctype html>" in text.lower() or "<!DOCTYPE html>" in text
    assert "temporarily unavailable" in text.lower()
    # Explicit 503 status on the maintenance response itself.
    assert "respond 503 {" in text


_ROOT = Path(__file__).resolve().parent.parent

_GATEWAY_SURFACES = {
    "/api/chat/*",
    "/api/notifications/ws",
    "/api/slack/*",
    "/api/teams/messages",
    "/api/v1/chat-channel-threads/*/messages",
    "/api/v1/agents/*/sessions",
    "/api/v1/sessions/*",
    "/api/v1/agents/*/responses",
    "/api/v1/agents/*/delegate",
    "/api/broker/anthropic",
    "/api/broker/anthropic/*",
    "/api/kai/*",
    "/api/v1/agents/*/conversation",
    "/api/artifacts/*/action-runs/*/approval",
    "/api/artifacts/*/presence",
    "/api/me/artifact-live-cursors",
    "/api/admin/semantic-auto-draft-sweep",
    "/admin/chat",
    "/admin/chat/*",
    "/api/mcp/sse",
    "/api/mcp/messages/*",
}


def _gateway_paths(text: str) -> tuple[int, set[str]]:
    at = text.index("@gateway path ")
    line_end = text.index("\n", at)
    return at, set(text[at + len("@gateway path ") : line_end].split())


def test_main_caddyfile_routes_every_chat_manager_surface_to_the_gateway_first():
    text = (_ROOT / "Caddyfile").read_text()
    matcher_at, paths = _gateway_paths(text)
    assert _GATEWAY_SURFACES <= paths, sorted(_GATEWAY_SURFACES - paths)
    gateway_proxy = text.index("reverse_proxy @gateway {$AGNES_GATEWAY_UPSTREAM:app:8000} {", matcher_at)
    catch_all = text.index("reverse_proxy {$AGNES_API_UPSTREAM:app:8000} {", gateway_proxy)
    assert matcher_at < gateway_proxy < catch_all
    assert "reverse_proxy app:8000" not in text
    compose = (_ROOT / "docker-compose.yml").read_text()
    assert "AGNES_GATEWAY_UPSTREAM=${AGNES_GATEWAY_UPSTREAM:-app:8000}" in compose
    assert "AGNES_API_UPSTREAM=${AGNES_API_UPSTREAM:-app:8000}" in compose


def test_every_shipped_caddy_site_follows_the_api_upstream():
    apps = (_ROOT / "deploy" / "caddy" / "Caddyfile.apps-subdomain").read_text()
    assert "reverse_proxy {$AGNES_API_UPSTREAM:app:8000} {" in apps
    assert "reverse_proxy app:8000" not in apps
    _, mtier_paths = _gateway_paths((_ROOT / "deploy" / "caddy" / "Caddyfile.mtier").read_text())
    _, main_paths = _gateway_paths((_ROOT / "Caddyfile").read_text())
    assert mtier_paths == main_paths


def test_gateway_and_api_reverse_proxy_rules_untouched():
    text = _text()
    assert "reverse_proxy @gateway gateway:8000" in text
    gateway_block = text[text.index("reverse_proxy @gateway gateway:8000") :]
    assert "flush_interval -1" in gateway_block[: gateway_block.index("\n\t}")]
    assert "reverse_proxy api1:8000 api2:8000" in text
    api_blocks = [text[i : text.index("\n\t}", i)] for i in range(len(text)) if text.startswith("reverse_proxy api1:8000 api2:8000 {", i)]
    assert len(api_blocks) == 2
    assert all("lb_policy round_robin" in [line.strip() for line in block.splitlines()] for block in api_blocks)
    assert "\t@api_streams path /api/mcp/http /api/mcp/http/ /api/mcp/http/mcp\n" in text
    streams = text[text.index("reverse_proxy @api_streams api1:8000 api2:8000 {") :]
    assert "lb_policy least_conn" in [line.strip() for line in streams[: streams.index("\n\t}")].splitlines()]


def _reader_block() -> str:
    text = _text()
    start = text.index("http://{$AGNES_ARTIFACTS_HOST:")
    return text[start:]


def test_reader_host_block_is_inert_by_default_and_plain_http():
    block = _reader_block()
    assert block.startswith("http://{$AGNES_ARTIFACTS_HOST:artifacts.invalid}:8080 {")


def test_reader_host_block_keeps_the_app_owned_header_posture():
    block = _reader_block()
    for header in (
        "X-Frame-Options",
        "Content-Security-Policy",
        "X-Content-Type-Options",
        "Referrer-Policy",
        "Cache-Control",
    ):
        assert header not in block
    assert '?Strict-Transport-Security "max-age=31536000"' in block
    assert "-Server" in block


def test_reader_host_block_denies_metrics_and_streams_through_the_api_upstreams():
    block = _reader_block()
    assert "@metrics path /metrics" in block
    assert "respond @metrics 404" in block
    assert "reverse_proxy api1:8000 api2:8000" in block
    assert "flush_interval -1" in block
    assert block.count("gateway") == 1


def test_live_cursors_reach_the_one_gateway_process_on_both_proxies():
    block = _reader_block()
    pinned = block.index("reverse_proxy @presence gateway:8000 {")
    assert block.index("@presence path /p/*/presence/*") < pinned < block.index("reverse_proxy api1:8000 api2:8000")
    main = (_ROOT / "Caddyfile").read_text()
    reader = main[main.index("{$AGNES_ARTIFACTS_HOST:127.0.0.1:8082} {") :]
    pinned = reader.index("reverse_proxy @presence {$AGNES_GATEWAY_UPSTREAM:app:8000} {")
    assert reader.index("@presence path /p/*/presence/*") < pinned
    assert pinned < reader.index("reverse_proxy {$AGNES_API_UPSTREAM:app:8000} {")


def test_compose_passes_the_reader_host_to_the_mtier_proxy():
    compose = (_CADDYFILE.parent.parent.parent / "docker-compose.mtier.yml").read_text()
    assert "AGNES_ARTIFACTS_HOST=${AGNES_ARTIFACTS_HOST:-artifacts.invalid}" in compose
