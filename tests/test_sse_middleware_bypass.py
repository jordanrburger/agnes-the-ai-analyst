"""Every BaseHTTPMiddleware subclass in the response chain must bypass SSE
paths via the shared ``SSE_BYPASS_PREFIXES`` tuple — BaseHTTPMiddleware
buffers the whole body, which re-collapses a token stream into one burst
(and can crash on Python 3.13). The broker LLM proxy regression: GZip was
skip-listed but the rate-limit middleware still buffered the stream.
"""

from __future__ import annotations

from app.middleware import SSE_BYPASS_PREFIXES


def test_prefixes_cover_mcp_and_broker():
    assert "/api/mcp" in SSE_BYPASS_PREFIXES
    assert "/api/broker/anthropic" in SSE_BYPASS_PREFIXES


def test_gzip_never_touches_an_event_stream():
    from app.middleware.gzip import is_compressible_content_type

    assert is_compressible_content_type("text/event-stream") is False
    assert is_compressible_content_type("text/event-stream; charset=utf-8") is False
