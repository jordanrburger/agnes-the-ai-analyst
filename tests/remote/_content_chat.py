from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from tests.remote._chat import create_chat
from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._corpus import corpus_path, entries
from tests.remote._seed import CLEANUP_OK_STATUSES, Seeder, SeedError

ENV_INGEST_TIMEOUT_S = "AGNES_RC_INGEST_TIMEOUT_S"
ENV_VOLUME = "AGNES_RC_VOLUME"
DEFAULT_INGEST_TIMEOUT_S = 240.0
VOLUME_STANDARD = "standard"
VOLUME_HEAVY = "heavy"
CHAT_UPLOAD_CAP_BYTES = 20 * 1024 * 1024
SIZED_BYTES = {VOLUME_STANDARD: 2 * 1024 * 1024, VOLUME_HEAVY: int(CHAT_UPLOAD_CAP_BYTES * 0.96)}
SIZED_FORMATS = ("csv", "pdf")
SIZED_SEED = 7302
TERMINAL_STATUSES = frozenset({"indexed", "needs_review", "rejected"})
AWAITING_VISION = "awaiting vision"
UPLOADS_PATH = "/api/chat/uploads"
REGISTRATION_FAILED = "registering it as a table failed"


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    value = float(raw) if raw else default
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {raw!r}")
    return value


INGEST_TIMEOUT_S = _seconds(ENV_INGEST_TIMEOUT_S, DEFAULT_INGEST_TIMEOUT_S)


def volume() -> str:
    value = os.environ.get(ENV_VOLUME, "").strip() or VOLUME_STANDARD
    if value not in SIZED_BYTES:
        raise ValueError(f"{ENV_VOLUME} must be one of {sorted(SIZED_BYTES)}, got {value!r}")
    return value


@dataclass(frozen=True)
class ChatCase:
    kind: str
    fmt: str
    rel: str

    @property
    def id(self) -> str:
        return f"{self.kind}-{self.fmt}"

    @property
    def entry(self) -> dict:
        return corpus_entry(self.rel)

    @property
    def data(self) -> bytes:
        return corpus_path(self.rel).read_bytes()

    def upload_name(self, prefix: str) -> str:
        return f"{prefix}{self.kind}-{Path(self.rel).name}"

    @property
    def planted(self) -> list[dict]:
        return list(self.entry.get("planted") or [])

    @property
    def library_copy_expected(self) -> bool:
        return self.kind in ("image", "document") and not self.entry.get("chat_only")


CHAT_CASES: tuple[ChatCase, ...] = (
    ChatCase("data", "csv", "tabular/orders_2k.csv"),
    ChatCase("data", "txt", "documents/en/release-notes-hopper-5-3.txt"),
    ChatCase("data", "xls", "documents/en/regional-targets-2026.xls"),
    ChatCase("data", "xlsx", "tabular/budget_2026.xlsx"),
    ChatCase("data", "parquet", "tabular/customers_800.parquet"),
    ChatCase("image", "png", "documents/en/q3-revenue-by-region.png"),
    ChatCase("image", "jpg", "documents/en/whiteboard-sprint-planning.jpg"),
    ChatCase("image", "jpeg", "documents/en/harbor-at-dusk.jpeg"),
    ChatCase("image", "gif", "documents/en/pilot-status-banner.gif"),
    ChatCase("image", "webp", "documents/en/warehouse-floor-plan.webp"),
    ChatCase("image", "svg", "documents/en/platform-architecture.svg"),
    ChatCase("document", "pdf", "documents/en/kestrel-q3-2026-quarterly-report.pdf"),
    ChatCase("document", "txt", "documents/en/release-notes-hopper-5-3.txt"),
    ChatCase("document", "md", "documents/en/glossary.md"),
    ChatCase("document", "docx", "documents/en/data-retention-policy.docx"),
    ChatCase("document", "pptx", "documents/en/northwind-qbr-q3-2026.pptx"),
    ChatCase("document", "rtf", "documents/en/ceo-memo-2026-09-15.rtf"),
)

TABLE_CASES: tuple[ChatCase, ...] = (
    ChatCase("data", "csv", "tabular/orders_2k.csv"),
    ChatCase("data", "parquet", "tabular/customers_800.parquet"),
    ChatCase("data", "xlsx", "tabular/budget_2026.xlsx"),
    ChatCase("data", "xls", "documents/en/regional-targets-2026.xls"),
    ChatCase("data", "xlsx", "documents/en/kestrel-operations-workbook.xlsx"),
)


def corpus_entry(rel: str) -> dict:
    for section in ("documents", "tabular"):
        for entry in entries(section):
            if entry.get("path") == rel:
                return entry
    raise KeyError(f"no manifest entry for {rel}")


CHAT_ONLY_CASES: tuple[ChatCase, ...] = tuple(c for c in CHAT_CASES if c.entry.get("chat_only"))
LIBRARY_CASES: tuple[ChatCase, ...] = tuple(c for c in CHAT_CASES if c.library_copy_expected)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def table_name_for(prefix: str, fmt: str) -> str:
    return f"{prefix}{fmt}".replace("-", "_").lower()


def track_chat(seeder: Seeder, client: RemoteClient, chat_id: str) -> None:
    def run() -> None:
        response = client.delete(f"/api/chat/sessions/{chat_id}/permanent")
        if response.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(response))

    seeder.register_cleanup(f"chat ({chat_id})", run)


def new_chat(seeder: Seeder, client: RemoteClient) -> str:
    chat_id = create_chat(client)
    track_chat(seeder, client, chat_id)
    return chat_id


def restore_chat(client: RemoteClient, chat_id: str) -> None:
    response = client.put(f"/api/chat/sessions/{chat_id}/archived", json={"archived": False})
    assert response.status_code == 200, f"setup: restoring the chat must succeed; {brief(response)}"


def upload(
    client: RemoteClient,
    chat_id: str,
    name: str,
    data: bytes,
    kind: str,
    *,
    content_type: str = "application/octet-stream",
    register_as_table: bool = False,
    table_name: str | None = None,
) -> httpx.Response:
    restore_chat(client, chat_id)
    form = {"kind": kind, "chat_id": chat_id}
    if register_as_table:
        form["register_as_table"] = "true"
    if table_name:
        form["table_name"] = table_name
    return client.post(UPLOADS_PATH, files={"file": (name, data, content_type)}, data=form)


def list_uploads(client: RemoteClient) -> list[dict]:
    response = client.get(UPLOADS_PATH)
    assert response.status_code == 200, f"GET /api/chat/uploads must answer 200; {brief(response)}"
    body = json_or_none(response)
    return [row for row in body or [] if isinstance(row, dict)]


def uploads_named(client: RemoteClient, name: str) -> list[dict]:
    return [row for row in list_uploads(client) if row.get("filename") == name]


def attach(client: RemoteClient, upload_id: str, chat_id: str) -> httpx.Response:
    restore_chat(client, chat_id)
    return client.post(f"{UPLOADS_PATH}/{upload_id}/attach", json={"chat_id": chat_id})


def collection_by_slug(client: RemoteClient, slug: str) -> dict | None:
    response = client.get("/api/collections")
    assert response.status_code == 200, f"GET /api/collections must answer 200; {brief(response)}"
    items = (json_or_none(response) or {}).get("items") or []
    return next((row for row in items if isinstance(row, dict) and row.get("slug") == slug), None)


def track_collection(seeder: Seeder, client: RemoteClient, collection_id: str) -> None:
    def run() -> None:
        response = client.delete(f"/api/collections/{collection_id}")
        if response.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(response))

    seeder.register_cleanup(f"library copy ({collection_id})", run)


def collection_files(client: RemoteClient, collection_id: str) -> list[dict]:
    response = client.get(f"/api/collections/{collection_id}/files", params={"limit": 50})
    assert response.status_code == 200, f"listing the Library copy's files must answer 200; {brief(response)}"
    return [row for row in (json_or_none(response) or {}).get("files") or [] if isinstance(row, dict)]


def _detail(row: dict) -> dict:
    detail = row.get("processing_detail") or {}
    return detail if isinstance(detail, dict) else {}


def awaiting_vision(row: dict) -> bool:
    return row.get("processing_status") == "pending" and AWAITING_VISION in str(_detail(row).get("note") or "")


def wait_for_ingest(client: RemoteClient, collection_id: str, poll_s: float) -> dict:
    deadline = time.monotonic() + INGEST_TIMEOUT_S
    while True:
        rows = collection_files(client, collection_id)
        row = rows[0] if rows else {}
        if row.get("processing_status") in TERMINAL_STATUSES or awaiting_vision(row):
            return row
        if time.monotonic() > deadline:
            return row
        time.sleep(poll_s)


def search_hits(client: RemoteClient, collection_id: str, token: str) -> list[dict]:
    response = client.get("/api/collections/search", params={"q": token, "corpus_id": collection_id, "k": 5})
    assert response.status_code == 200, f"collection search must answer 200; {brief(response)}"
    results = (json_or_none(response) or {}).get("results") or []
    return [r for r in results if isinstance(r, dict) and token in str(r.get("text") or "")]


def session_files(client: RemoteClient, chat_id: str) -> dict:
    response = client.get(f"/api/chat/sessions/{chat_id}/files")
    assert response.status_code == 200, f"the Files drawer listing must answer 200; {brief(response)}"
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}
