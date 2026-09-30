from __future__ import annotations

import html as html_lib
import logging
import re
from typing import Any

from src.artifacts.errors import NotFound
from src.artifacts.refs import ArtifactRefError, parse_artifact_ref
from src.artifacts.selectors import text_of_html

log = logging.getLogger(__name__)

MAX_BODY_CHARS = 200_000
MAX_REFERENCES = 50
MAX_CANDIDATES = 200
SWEEP_BATCH = 100

SNIPPET_START = ""
SNIPPET_STOP = ""

_CANDIDATE = re.compile(r"https?://[^\s\"'<>)\]]+|(?<![\w/:.])/artifacts/[A-Za-z0-9_-]+")
_TRAILING = ".,;:!?"


def snippet_html(snippet: str | None) -> str | None:
    if not snippet:
        return None
    escaped = html_lib.escape(snippet, quote=False)
    return escaped.replace(SNIPPET_START, "<mark>").replace(SNIPPET_STOP, "</mark>")


def referenced_artifact_ids(repo: Any, *texts: str | None) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    checked = 0
    for text in texts:
        for match in _CANDIDATE.finditer(text or ""):
            if checked >= MAX_CANDIDATES or len(found) >= MAX_REFERENCES:
                return found
            raw = match.group(0).rstrip(_TRAILING)
            if raw.startswith("/"):
                raw = "https://local" + raw
            try:
                kind, token = parse_artifact_ref(raw)
            except ArtifactRefError:
                continue
            if kind == "bare" or token in seen:
                continue
            seen.add(token)
            checked += 1
            target = repo.get(token) if kind == "id" else repo.get_by_share_id(token)
            if target is not None and target["id"] not in found:
                found.append(target["id"])
    return found


def index_artifact(svc: Any, artifact_id: str) -> str:
    repo = svc.repo
    artifact = repo.get(artifact_id)
    if artifact is None:
        return "gone"
    head = artifact.get("head_version")
    version = repo.get_version(artifact_id, int(head)) if head else None
    if version is None or version.get("state") != "live":
        repo.delete_search_index(artifact_id)
        repo.replace_reference_links(artifact_id, None, [])
        return "cleared"
    number = int(version["number"])
    try:
        html_text = svc.read_html_text(artifact_id, number)
    except NotFound:
        log.warning("artifacts: no stored document to index for %s/v%s", artifact_id, number)
        html_text = ""
    markdown = svc._source_markdown(version) if html_text else None
    meta = " ".join([version.get("summary") or "", *[str(k) for k in (version.get("keywords") or [])]])
    repo.upsert_search_index(
        artifact_id,
        number,
        title=artifact.get("title") or "",
        meta=meta,
        body=text_of_html(html_text)[:MAX_BODY_CHARS],
    )
    targets = [t for t in referenced_artifact_ids(repo, html_text, markdown) if t != artifact_id]
    repo.replace_reference_links(artifact_id, number, targets)
    return "indexed"


def run_index_job(payload: dict) -> dict:
    from src.artifacts.service import service

    svc = service()
    artifact_id = payload.get("artifact_id")
    if artifact_id:
        return {"status": index_artifact(svc, str(artifact_id))}
    ids = svc.repo.stale_index_ids(SWEEP_BATCH)
    errors = 0
    for one in ids:
        try:
            index_artifact(svc, one)
        except Exception:
            errors += 1
            log.exception("artifacts: indexing %s failed", one)
    if len(ids) == SWEEP_BATCH and errors < len(ids):
        enqueue_index()
    return {"status": "swept", "artifacts": len(ids), "errors": errors}


def enqueue_index(artifact_id: str | None = None) -> None:
    try:
        from src.repositories import jobs_repo

        key = f"artifacts-index:{artifact_id}" if artifact_id else "artifacts-index:sweep"
        payload = {"artifact_id": artifact_id} if artifact_id else {}
        jobs_repo().enqueue("artifacts-index", payload, idempotency_key=key)
    except Exception:
        log.exception("artifacts: could not enqueue indexing for %s", artifact_id or "a sweep")
