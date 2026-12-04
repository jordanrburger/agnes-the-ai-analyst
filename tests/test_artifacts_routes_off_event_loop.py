"""Artifacts routes never block the event loop (review #9).

The service does blocking database and object-store (boto3) I/O and
CPU-bound diffing. Called from an ``async def`` handler it ran ON the event
loop, so one slow upload stalled health checks, chat and every other request
on that worker. The main-origin handlers are plain ``def`` now (FastAPI runs
them in the thread pool); the reader-host handlers that must stay ``async``
to read a JSON body hand their blocking part to a worker thread.
"""

from __future__ import annotations

import asyncio
import inspect
import time

import httpx
from fastapi import FastAPI

from app.auth.dependencies import get_current_user


def _routers():
    from app.api import artifact_comments, artifact_watches, artifacts, artifacts_admin, artifacts_gc, design_systems

    return [
        artifacts.router,
        artifact_comments.router,
        artifact_watches.router,
        artifacts_admin.router,
        artifacts_gc.router,
        design_systems.router,
        design_systems.admin_router,
    ]


_BODY_STREAMING_HANDLERS = {
    "/api/artifacts/imports",
    "/api/artifacts/{artifact_id}/comment-images",
    "/api/artifacts/{artifact_id}/comments/{thread_id}/images/{sha256}",
}

_THROTTLE_WAITING_HANDLERS = {
    "/api/artifacts/by-code/{words}",
}

_DISCONNECT_WATCHING_HANDLERS = {
    "/api/artifacts/{artifact_id}/data/{name}",
    "/api/artifacts/{artifact_id}/data/{name}/runs",
}


def test_main_origin_artifact_handlers_are_sync():
    offenders = [
        f"{route.path} {sorted(route.methods)}"
        for router in _routers()
        for route in router.routes
        if inspect.iscoroutinefunction(getattr(route, "endpoint", None))
        and route.path not in _BODY_STREAMING_HANDLERS | _THROTTLE_WAITING_HANDLERS | _DISCONNECT_WATCHING_HANDLERS
    ]
    assert offenders == []


def test_reader_host_async_handlers_are_only_the_body_readers():
    from fastapi.routing import APIRoute

    from app.api import artifacts_reader

    still_async = sorted(
        route.endpoint.__name__
        for route in artifacts_reader.router.routes
        if isinstance(route, APIRoute) and inspect.iscoroutinefunction(getattr(route, "endpoint", None))
    )
    # These await the request body, then run their service call through
    # asyncio.to_thread — see each handler.
    assert still_async == [
        "artifact_asset",
        "comment_image",
        "comment_status",
        "create_comment",
        "create_form_response",
        "data_filtered_run",
        "data_query",
        "engagement_report",
        "presence_visibility",
        "put_reader_draft",
        "reply",
        "upload_comment_image",
    ]


def test_a_slow_publish_does_not_stall_the_event_loop(monkeypatch):
    import threading

    from app.api import artifacts

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    publishing = threading.Event()
    loop_turned = threading.Event()
    seen: dict[str, bool] = {}

    class _SlowService:
        def create(self, **kw):
            publishing.set()
            seen["loop_turned"] = loop_turned.wait(5)
            return {"id": "p1", "visibility": "instance", "source_type": "markdown"}

    monkeypatch.setattr(artifacts, "log_safe", lambda **kw: None)
    app = FastAPI()
    app.include_router(artifacts.router)
    app.dependency_overrides[artifacts._service] = lambda: _SlowService()
    app.dependency_overrides[get_current_user] = lambda: {"id": "u1"}

    async def probe():
        await asyncio.to_thread(publishing.wait, 5)
        loop_turned.set()

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response, _ = await asyncio.gather(client.post("/api/artifacts", json={"markdown": "# x"}), probe())
        return response

    response = asyncio.run(scenario())
    assert response.status_code == 201, response.text
    assert seen == {"loop_turned": True}, "the publish ran on the event loop"


# ---------------------------------------------------------------------------
# The two "Publish" entry points outside the artifacts routers (review round
# 2, R6): the Library file detail page and the chat Files panel.
# ---------------------------------------------------------------------------


class _SlowPublish:
    def create(self, **kw):
        time.sleep(0.3)  # a slow object-store upload
        return {"id": "p1", "visibility": "instance", "source_type": "markdown"}


def _max_loop_lag(app: FastAPI, path: str, payload: dict) -> tuple[httpx.Response, float]:
    lag = 0.0

    async def ticker():
        nonlocal lag
        for _ in range(20):
            start = time.monotonic()
            await asyncio.sleep(0.01)
            lag = max(lag, time.monotonic() - start - 0.01)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response, _ = await asyncio.gather(client.post(path, json=payload), ticker())
        return response

    return asyncio.run(scenario()), lag


def test_publishing_a_library_file_does_not_stall_the_event_loop(monkeypatch, tmp_path):
    from app.api import artifacts, collections

    doc = tmp_path / "report.md"
    doc.write_text("# report")
    monkeypatch.setattr(collections, "_readable_file_or_404", lambda c, f, u: {"file_type": "md", "filename": "r.md"})
    monkeypatch.setattr(collections, "_document_text_visible", lambda u, c: True)
    monkeypatch.setattr(collections, "_blob_path_or_404", lambda row: doc)
    monkeypatch.setattr(collections, "log_safe", lambda **kw: None)
    monkeypatch.setattr(artifacts, "_service", lambda: _SlowPublish())

    app = FastAPI()
    app.include_router(collections.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "email": "u1@example.com"}

    response, lag = _max_loop_lag(app, "/api/collections/c1/files/f1/publish", {})
    assert response.status_code == 201, response.text
    assert response.json()["id"] == "p1"
    assert lag < 0.15, f"event loop stalled for {lag:.3f}s"


def test_publishing_a_chat_file_does_not_stall_the_event_loop(monkeypatch, tmp_path):
    from app.api import artifacts, chat_session_files

    doc = tmp_path / "report.md"
    doc.write_text("# report")
    monkeypatch.setattr(chat_session_files, "_owned_session_or_404", lambda req, cid, user: user)
    monkeypatch.setattr(chat_session_files, "_chat_config", lambda req: None)
    monkeypatch.setattr(chat_session_files, "_resolve_file_or_404", lambda email, cid, rel: doc)
    monkeypatch.setattr(chat_session_files, "log_safe", lambda **kw: None)
    monkeypatch.setattr(artifacts, "_service", lambda: _SlowPublish())

    app = FastAPI()
    app.include_router(chat_session_files.router)
    app.dependency_overrides[chat_session_files.require_chat_access] = lambda: {
        "id": "u1",
        "email": "u1@example.com",
    }

    response, lag = _max_loop_lag(app, "/api/chat/sessions/s1/files/publish", {"path": "report.md"})
    assert response.status_code == 201, response.text
    assert response.json()["id"] == "p1"
    assert lag < 0.15, f"event loop stalled for {lag:.3f}s"
