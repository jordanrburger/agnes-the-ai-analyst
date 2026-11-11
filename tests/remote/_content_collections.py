from __future__ import annotations

import email
import email.policy
import json
import time
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest

from src.sql_ident import quote_ident
from tests.remote import _corpus
from tests.remote._admin import delete_action
from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import VOLUME_HEAVY, VOLUME_STANDARD, RemoteConfig, get_config
from tests.remote._seed import Seeder, SeedError

UPLOAD_LIMIT_BYTES = 100 * 1024 * 1024
NEAR_LIMIT_FRACTION = 0.96
NEAR_LIMIT_FORMATS = ("txt", "pdf", "png", "csv")
NEAR_LIMIT_ACCEPT_ONLY_FORMATS = frozenset({"txt", "pdf"})
VOLUME_PROFILES: dict[str, dict] = {
    VOLUME_STANDARD: {"bulk_documents": 50, "bulk_zip": 30, "sample_size": "s"},
    VOLUME_HEAVY: {"bulk_documents": 300, "bulk_zip": 300, "sample_size": "m"},
}
TIER1_FORMATS = frozenset(
    {"txt", "md", "html", "rtf", "csv", "tsv", "json", "jsonl", "xlsx", "parquet", "docx", "pptx", "epub", "eml", "pdf"}
)
TIER2_FORMATS = frozenset({"png", "jpg", "jpeg", "gif", "webp"})
BUNDLE_FORMATS = frozenset({"zip"})
COLLECTION_FORMATS = TIER1_FORMATS | TIER2_FORMATS | BUNDLE_FORMATS
TABULAR_FORMATS = frozenset({"csv", "tsv", "parquet", "json", "jsonl", "xlsx"})
TABLE_PRODUCING_FORMATS = TABULAR_FORMATS | BUNDLE_FORMATS
IMAGE_FORMATS = TIER2_FORMATS
RAW_FORMATS = TIER2_FORMATS | {"pdf"}
TEXT_FORMATS = frozenset({"txt", "md", "html", "rtf", "docx", "pptx", "epub", "eml", "pdf"})
ORIGINAL_DOWNLOAD_FORMATS = frozenset({"docx", "pptx", "xlsx", "csv", "zip", "eml", "epub", "json", "jsonl", "tsv"})
CHAT_ONLY_FORMATS = ("xls", "svg")
TERMINAL_STATUSES = ("indexed", "rejected", "needs_review")
AWAITING_VISION_NOTE = "awaiting vision"
VISION_FAILED_NOTE = "vision call failed"
VISION_RATE_LIMIT_MARKERS = ("RateLimitError", "Error code: 429")
VISION_ERROR_MAX_CHARS = 160
REINGEST_ACCEPTED = 202
FILE_PAGE_LIMIT = 200
SEARCH_K = 10
KNOWLEDGE_K = 50
PREVIEW_MAX_PAGES = 500
GROUP_GRANTEE = "A"
DERIVED_TABLE_KEY = "derived_table_id"
UNSUPPORTED_TYPE = "unsupported_type"
TABULAR_NOT_SEARCHED_NOTE = "not in collection text search"
ATTACHMENT_NAMES_SHOWN = 10
ATTACHMENT_NAME_CHARS = 80


def entry_id(entry: dict) -> str:
    return Path(entry["path"]).name


def collection_documents() -> list[dict]:
    return [e for e in _corpus.entries("documents") if e["format"] in COLLECTION_FORMATS and not e.get("chat_only")]


def collection_tabular() -> list[dict]:
    return [e for e in _corpus.entries("tabular") if e["format"] in COLLECTION_FORMATS]


def all_collection_entries() -> list[dict]:
    return collection_documents() + collection_tabular()


def representative(formats: Iterable[str], *, lang: str = "en") -> list[dict]:
    documents = collection_documents()
    picked = []
    for fmt in formats:
        entry = next((e for e in documents if e["format"] == fmt and e.get("planted") and e["lang"] == lang), None)
        if entry:
            picked.append(entry)
    return picked


def chat_only_documents() -> list[dict]:
    return [e for e in _corpus.entries("documents") if e["format"] in CHAT_ONLY_FORMATS]


def by_format(entries: Iterable[dict], formats: Iterable[str]) -> list[dict]:
    wanted = set(formats)
    return [e for e in entries if e["format"] in wanted]


def planted_pairs(entries: Iterable[dict]) -> list[tuple[dict, dict]]:
    return [(e, p) for e in entries for p in e.get("planted") or []]


def pair_id(pair: tuple[dict, dict]) -> str:
    entry, planted = pair
    return f"{entry_id(entry)}::{planted['token']}"


def detail(row: dict) -> dict:
    value = row.get("processing_detail")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {"raw": value}
    return value if isinstance(value, dict) else {}


def disclosure(row: dict | None) -> str:
    info = detail(row or {})
    return " ".join(str(info.get(key) or "") for key in ("note", "reason"))


def eml_attachment_names(entry: dict) -> list[str]:
    message = email.message_from_bytes(_corpus.corpus_path(entry["path"]).read_bytes(), policy=email.policy.default)
    return [name for part in message.walk() if (name := part.get_filename())]


def attachments_skip_disclosed(row: dict | None, entry: dict) -> bool:
    told = disclosure(row)
    names = eml_attachment_names(entry)
    shown = [name[:ATTACHMENT_NAME_CHARS] for name in names[:ATTACHMENT_NAMES_SHOWN]]
    return bool(names) and f"Skipped {len(names)} attachment(s)" in told and all(name in told for name in shown)


def awaiting_vision(row: dict) -> bool:
    return row.get("processing_status") == "pending" and AWAITING_VISION_NOTE in str(detail(row).get("note") or "")


def vision_error(row: dict) -> str:
    info = detail(row)
    return str(info.get("vision_error") or info.get("note") or "")


def vision_failed(row: dict) -> bool:
    return row.get("processing_status") == "pending" and VISION_FAILED_NOTE in str(detail(row).get("note") or "")


def vision_rate_limited(row: dict) -> bool:
    return vision_failed(row) and any(marker in vision_error(row) for marker in VISION_RATE_LIMIT_MARKERS)


def is_settled(row: dict) -> bool:
    return row.get("processing_status") in TERMINAL_STATUSES or awaiting_vision(row) or vision_failed(row)


def vision_backoff_s(attempt: int) -> float:
    cfg = get_config()
    return min(cfg.vision_backoff_s * 2**attempt, cfg.vision_backoff_max_s)


def reingest(client: RemoteClient, collection_id: str, file_id: str) -> httpx.Response:
    return client.post(f"/api/collections/{collection_id}/files/{file_id}/reingest")


def retry_rate_limited_vision(client: RemoteClient, collection_id: str, rows: dict[str, dict]) -> dict[str, dict]:
    current = dict(rows)
    for attempt in range(get_config().vision_retries):
        limited = [file_id for file_id, row in current.items() if vision_rate_limited(row)]
        if not limited:
            break
        time.sleep(vision_backoff_s(attempt))
        for file_id in limited:
            response = reingest(client, collection_id, file_id)
            assert response.status_code == REINGEST_ACCEPTED, (
                f"re-ingest of a vision rate-limited image must be accepted; {brief(response)}"
            )
        settled = wait_settled(client, collection_id, limited)
        for file_id in limited:
            if file_id in settled:
                current[file_id] = settled[file_id]
            else:
                current.pop(file_id)
    return current


def retry_vision_row(client: RemoteClient, collection_id: str, row: dict) -> dict:
    file_id = row.get("file_id")
    if not file_id or not vision_rate_limited(row):
        return row
    return retry_rate_limited_vision(client, collection_id, {file_id: row}).get(file_id, {})


def vision_rate_limited_reason(label: str, row: dict) -> str:
    return (
        f"vision rate-limited (infra): {label} stayed pending after {get_config().vision_retries} re-ingests "
        f"with backoff; {vision_error(row)[:VISION_ERROR_MAX_CHARS]!r}; not valid evidence"
    )


def skip_if_vision_rate_limited(label: str, row: dict) -> None:
    if vision_rate_limited(row):
        pytest.skip(vision_rate_limited_reason(label, row))


def status_line(row: dict | None) -> str:
    if not row:
        return "status=missing"
    info = detail(row)
    reason = str(info.get("reason") or info.get("note") or "")[:160]
    return f"status={row.get('processing_status')!r} reason={reason!r}"


_SUFFIXES: weakref.WeakKeyDictionary[Seeder, set[str]] = weakref.WeakKeyDictionary()


def create_collection(
    client: RemoteClient, seeder: Seeder, cfg: RemoteConfig, suffix: str, *, cleanup: RemoteClient
) -> str:
    taken = _SUFFIXES.setdefault(seeder, set())
    if suffix in taken:
        raise SeedError(f"collection suffix {suffix!r} is already used in this run; its slug would answer 409")
    response = client.post(
        "/api/collections",
        json={
            "name": f"{cfg.prefix}{suffix}",
            "slug": f"{cfg.slug_prefix}{suffix}",
            "description": "RC regression content-lifecycle collection, safe to delete",
        },
    )
    if response.status_code != 201:
        raise SeedError(f"create collection {suffix} as {client.label}: {brief(response)}")
    taken.add(suffix)
    collection_id = (json_or_none(response) or {})["id"]
    seeder.register_cleanup(
        f"collection {suffix} ({collection_id})", delete_action(cleanup, f"/api/collections/{collection_id}")
    )
    return collection_id


def grant(
    admin: RemoteClient,
    seeder: Seeder,
    group_id: str,
    resource_type: str,
    resource_id: str,
    *,
    access_level: str | None = None,
) -> str:
    body = {"group_id": group_id, "resource_type": resource_type, "resource_id": resource_id}
    if access_level:
        body["access_level"] = access_level
    response = admin.post("/api/admin/grants", json=body)
    assert response.status_code == 201, f"setup: grant {resource_type} to group; {brief(response)}"
    grant_id = (json_or_none(response) or {})["id"]
    seeder.register_cleanup(f"grant ({grant_id})", delete_action(admin, f"/api/admin/grants/{grant_id}"))
    return grant_id


def upload(
    client: RemoteClient,
    collection_id: str,
    files: list[tuple[str, bytes]],
    *,
    paths: list[str] | None = None,
) -> httpx.Response:
    multipart = [("files", (name, data, "application/octet-stream")) for name, data in files]
    data = {"paths": paths} if paths is not None else None
    return client.post(f"/api/collections/{collection_id}/files", files=multipart, data=data)


def upload_paths(client: RemoteClient, collection_id: str, local: list[Path]) -> httpx.Response:
    return upload(client, collection_id, [(p.name, p.read_bytes()) for p in local])


def upload_rows(response: httpx.Response) -> list[dict]:
    body = json_or_none(response)
    return [r for r in body if isinstance(r, dict)] if isinstance(body, list) else []


def list_files(client: RemoteClient, collection_id: str) -> list[dict]:
    rows: list[dict] = []
    offset = 0
    while True:
        response = client.get(
            f"/api/collections/{collection_id}/files",
            params={"limit": FILE_PAGE_LIMIT, "offset": offset, "order": "oldest"},
        )
        assert response.status_code == 200, f"list files of the collection; {brief(response)}"
        body = json_or_none(response) or {}
        page = body.get("files") or []
        rows += page
        offset += len(page)
        if not page or offset >= int(body.get("total") or 0):
            return rows


def wait_settled(client: RemoteClient, collection_id: str, file_ids: Iterable[str]) -> dict[str, dict]:
    wanted = set(file_ids)
    interval = client_interval()
    deadline = time.monotonic() + get_config().ingest_timeout_s
    while True:
        rows = {r["file_id"]: r for r in list_files(client, collection_id) if r.get("file_id") in wanted}
        if all(fid in rows and is_settled(rows[fid]) for fid in wanted) or time.monotonic() > deadline:
            return rows
        time.sleep(interval)


def wait_file(client: RemoteClient, collection_id: str, file_id: str, done: Callable[[dict], bool]) -> dict | None:
    interval = client_interval()
    deadline = time.monotonic() + get_config().ingest_timeout_s
    while True:
        row = next((r for r in list_files(client, collection_id) if r.get("file_id") == file_id), None)
        if (row is not None and done(row)) or time.monotonic() > deadline:
            return row
        time.sleep(interval)


def client_interval() -> float:
    return get_config().poll_interval_s


def search(client: RemoteClient, query: str, *, corpus_id: str | None = None, k: int = SEARCH_K) -> httpx.Response:
    params: dict[str, object] = {"q": query, "k": k}
    if corpus_id:
        params["corpus_id"] = corpus_id
    return client.get("/api/collections/search", params=params)


def hits(response: httpx.Response) -> list[dict]:
    body = json_or_none(response) or {}
    return [r for r in body.get("results") or [] if isinstance(r, dict)]


def token_hit(results: list[dict], token: str, *, corpus_id: str | None = None) -> dict | None:
    return next(
        (
            r
            for r in results
            if token in str(r.get("text") or "") and (corpus_id is None or r.get("corpus_id") == corpus_id)
        ),
        None,
    )


def token_searchable(client: RemoteClient, token: str, corpus_id: str) -> tuple[bool, httpx.Response]:
    response = search(client, token, corpus_id=corpus_id)
    return response.status_code == 200 and token_hit(hits(response), token, corpus_id=corpus_id) is not None, response


def wait_searchable(client: RemoteClient, token: str, corpus_id: str, *, present: bool) -> bool:
    interval = client_interval()
    deadline = time.monotonic() + get_config().ingest_timeout_s
    while True:
        found, _ = token_searchable(client, token, corpus_id)
        if found is present or time.monotonic() > deadline:
            return found
        time.sleep(interval)


def preview(client: RemoteClient, collection_id: str, file_id: str, offset: int = 0) -> httpx.Response:
    return client.get(f"/api/collections/{collection_id}/files/{file_id}/preview", params={"offset": offset})


def preview_text(client: RemoteClient, collection_id: str, file_id: str) -> tuple[str, dict]:
    parts: list[str] = []
    offset = 0
    first: dict = {}
    for _ in range(PREVIEW_MAX_PAGES):
        response = preview(client, collection_id, file_id, offset)
        assert response.status_code == 200, f"preview page at offset {offset}; {brief(response)}"
        body = json_or_none(response) or {}
        first = first or body
        parts.append(str(body.get("text") or ""))
        nxt = body.get("next_offset")
        if nxt is None or int(nxt) <= offset:
            break
        offset = int(nxt)
    return "".join(parts), first


def raw(client: RemoteClient, collection_id: str, file_id: str) -> httpx.Response:
    return client.get(f"/api/collections/{collection_id}/files/{file_id}/raw")


def query(client: RemoteClient, sql: str) -> httpx.Response:
    return client.post("/api/query", json={"sql": sql})


def scalar(response: httpx.Response) -> str | None:
    rows = (json_or_none(response) or {}).get("rows") or []
    if not rows or not isinstance(rows[0], list) or not rows[0]:
        return None
    return str(rows[0][0])


def wait_query(client: RemoteClient, sql: str) -> httpx.Response:
    interval = client_interval()
    deadline = time.monotonic() + get_config().query_wait_s
    while True:
        response = query(client, sql)
        if response.status_code == 200 or response.status_code in (401, 403) or time.monotonic() > deadline:
            return response
        time.sleep(interval)


def check_sql(check: dict, table_id: str) -> str:
    return str(check["sql"]).replace("{table}", quote_ident(table_id))


def registry_ids(admin: RemoteClient) -> set[str]:
    response = admin.get("/api/admin/registry")
    assert response.status_code == 200, f"admin registry listing; {brief(response)}"
    body = json_or_none(response) or {}
    tables = body.get("tables") if isinstance(body, dict) else body
    return {str(t.get("id")) for t in tables or [] if isinstance(t, dict)}


def wait_table_gone(admin: RemoteClient, table_id: str) -> bool:
    interval = client_interval()
    deadline = time.monotonic() + get_config().ingest_timeout_s
    while True:
        gone = table_id not in registry_ids(admin)
        if gone or time.monotonic() > deadline:
            return gone
        time.sleep(interval)


def text_doc(title: str, token: str, sentence: str, *, filler: int = 6) -> bytes:
    lines = [f"# {title}", ""]
    lines += [
        f"Paragraph {i + 1} of the {title} note covers routine Northwind warehouse updates." for i in range(filler)
    ]
    lines += ["", f"{sentence} Reference {token}.", ""]
    return "\n".join(lines).encode()


@dataclass
class UploadedCorpus:
    collection_id: str
    upload_status: dict[str, int] = field(default_factory=dict)
    upload_row: dict[str, dict] = field(default_factory=dict)
    rows: dict[str, dict] = field(default_factory=dict)
    children: dict[str, list[dict]] = field(default_factory=dict)
    ingest_seconds: float = 0.0
    _previews: dict[str, tuple[str, dict]] = field(default_factory=dict)

    def row(self, entry: dict) -> dict | None:
        return self.rows.get(entry["path"])

    def file_id(self, entry: dict) -> str | None:
        row = self.upload_row.get(entry["path"])
        return row.get("file_id") if row else None

    def preview(self, client: RemoteClient, entry: dict) -> tuple[str, dict]:
        file_id = self.file_id(entry)
        assert file_id, f"{entry_id(entry)} has no file id; upload status {self.upload_status.get(entry['path'])}"
        if entry["path"] not in self._previews:
            self._previews[entry["path"]] = preview_text(client, self.collection_id, file_id)
        return self._previews[entry["path"]]


def upload_corpus(
    client: RemoteClient, collection_id: str, entries: list[dict], *, serialize: Iterable[str] = ()
) -> UploadedCorpus:
    corpus = UploadedCorpus(collection_id=collection_id)
    one_at_a_time = set(serialize)
    started = time.monotonic()
    for entry in entries:
        local = _corpus.corpus_path(entry["path"])
        response = upload_paths(client, collection_id, [local])
        corpus.upload_status[entry["path"]] = response.status_code
        rows = upload_rows(response)
        if rows:
            corpus.upload_row[entry["path"]] = rows[0]
            if entry["format"] in one_at_a_time:
                wait_settled(client, collection_id, [rows[0]["file_id"]])
    ids = {row["file_id"]: path for path, row in corpus.upload_row.items()}
    settled = wait_settled(client, collection_id, ids)
    corpus.ingest_seconds = round(time.monotonic() - started, 1)
    settled = retry_rate_limited_vision(client, collection_id, settled)
    for file_id, path in ids.items():
        if file_id in settled:
            corpus.rows[path] = settled[file_id]
    listing = list_files(client, collection_id)
    for file_id, path in ids.items():
        corpus.children[path] = [r for r in listing if r.get("parent_file_id") == file_id]
    return corpus


def wait_job(admin: RemoteClient, job_id: str, timeout_s: float) -> dict:
    interval = client_interval()
    deadline = time.monotonic() + timeout_s
    while True:
        response = admin.get(f"/api/jobs/{job_id}")
        job = (json_or_none(response) or {}).get("job") or {}
        if job.get("status") in ("done", "failed", "cancelled") or time.monotonic() > deadline:
            return job
        time.sleep(interval)
