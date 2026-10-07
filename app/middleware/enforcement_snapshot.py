from __future__ import annotations

from starlette.types import ASGIApp, Receive, Scope, Send


class EnforcementSnapshotMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        from src.source_access.modes import enforcement_snapshot_scope

        with enforcement_snapshot_scope():
            await self.app(scope, receive, send)
