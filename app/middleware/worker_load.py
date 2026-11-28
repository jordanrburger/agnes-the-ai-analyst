from __future__ import annotations

from starlette.types import ASGIApp, Receive, Scope, Send

from app.observability.metrics import path_template_of
from src.observability import worker_load

_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


class WorkerLoadMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not worker_load.active() or scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = worker_load.begin()
        try:
            await self.app(scope, receive, send)
        finally:
            method = scope.get("method", worker_load.OTHER_METHOD)
            worker_load.finish(
                request, method if method in _METHODS else worker_load.OTHER_METHOD, path_template_of(scope)
            )


class RouteCpuMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = worker_load.current() if worker_load.active() else None
        if request is None:
            await self.app(scope, receive, send)
            return
        await worker_load.RouteSteps(self.app(scope, receive, send), request)
