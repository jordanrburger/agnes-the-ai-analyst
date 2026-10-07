from __future__ import annotations

import httpx

CONTENT_UPLOAD_PATHS = ("/api/upload/sessions", "/api/upload/local-md")


class UploadRecorder:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if request.url.path == "/api/welcome":
            return httpx.Response(200, json={"content": "# recorded\n"})
        if request.url.path == "/api/health":
            return httpx.Response(200, json={}, headers={"X-Agnes-Accepts": "session-gzip"})
        return httpx.Response(200, json={})

    def content_uploads(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.requests if p.startswith(CONTENT_UPLOAD_PATHS)]

    def paths(self) -> list[str]:
        return [p for _m, p in self.requests]


def install_recorder(monkeypatch, base_url: str = "http://agnes.test") -> UploadRecorder:
    recorder = UploadRecorder()

    def get_client(timeout: float = 30.0) -> httpx.Client:
        return httpx.Client(
            base_url=base_url,
            transport=httpx.MockTransport(recorder.handler),
            headers={"Authorization": "Bearer pat"},
            timeout=timeout,
        )

    monkeypatch.setattr("cli.client.get_client", get_client)
    return recorder
