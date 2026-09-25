"""Boot the demo's Agnes server with the git broker pointed at the local git server.

The ONLY deviation from production: :data:`app.api.broker_git._UPSTREAM_TRANSPORT`
(the module's own test seam) is set to a transport that rewrites
``https://github.com/…`` to ``DEMO_GIT_UPSTREAM`` (the compose ``git-server``).
Everything else — ticket check, agent resolution, repo allowlist, the
``Authorization: Basic x-access-token:<agent token>`` header, streaming — is
the unmodified broker. Then uvicorn serves ``app.main:app`` as
``tests/e2e/start.sh`` would.
"""

from __future__ import annotations

import os

import httpx
import uvicorn

from app.api import broker_git


class _GithubToLocal(httpx.AsyncBaseTransport):
    """``https://github.com/<path>`` → ``<DEMO_GIT_UPSTREAM>/<path>``; nothing else is dialed."""

    def __init__(self, upstream: str) -> None:
        self._target = httpx.URL(upstream)
        self._inner = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != "github.com":
            return httpx.Response(502, text=f"demo transport only serves github.com, not {request.url.host}")
        request.url = request.url.copy_with(scheme=self._target.scheme, host=self._target.host, port=self._target.port)
        request.headers["Host"] = self._target.netloc.decode()
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        # Shared across the broker's per-request clients, which each close
        # "their" transport when done — keep the pool alive.
        return None


broker_git._UPSTREAM_TRANSPORT = _GithubToLocal(os.environ.get("DEMO_GIT_UPSTREAM", "http://git-server:9000"))

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, workers=1)
