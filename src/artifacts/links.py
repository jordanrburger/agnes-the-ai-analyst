from __future__ import annotations

import html as html_lib
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from src.artifacts.errors import NotFound
from src.artifacts.refs import ArtifactRefError, parse_artifact_ref
from src.artifacts.selectors import text_of_html

log = logging.getLogger(__name__)

MAX_BODY_CHARS = 200_000
MAX_DECISION_FIELD_CHARS = 2_000
MAX_DECISIONS_INDEXED = 500
MAX_DECISION_CHARS = 100_000
MAX_INDEX_ATTEMPTS = 3
MAX_REFERENCES = 50
MAX_CANDIDATES = 200
SWEEP_BATCH = 100
SWEEP_BATCHES_PER_RUN = 10

SNIPPET_START = ""
SNIPPET_STOP = ""

_CANDIDATE = re.compile(r"https?://[^\s\"'<>)\]]+|(?<![\w/:.])/artifacts/[A-Za-z0-9_-]+")
_TRAILING = ".,;:!?"


def snippet_html(snippet: str | None) -> str | None:
    if not snippet:
        return None
    escaped = html_lib.escape(snippet, quote=False)
    return escaped.replace(SNIPPET_START, "<mark>").replace(SNIPPET_STOP, "</mark>")


def highlight_terms(text: str | None, query: str | None) -> str | None:
    if not text:
        return None
    whole = (query or "").strip()
    terms = {t for t in re.findall(r"[^\s\"'()]+", whole) if t}
    if whole:
        terms.add(whole)
    if not terms:
        return html_lib.escape(text, quote=False)
    pattern = re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.IGNORECASE)
    parts: list[str] = []
    last = 0
    for m in pattern.finditer(text):
        parts.append(html_lib.escape(text[last : m.start()], quote=False))
        parts.append("<mark>" + html_lib.escape(m.group(0), quote=False) + "</mark>")
        last = m.end()
    parts.append(html_lib.escape(text[last:], quote=False))
    return "".join(parts)


def local_hosts() -> frozenset[str]:
    from app.auth.public_url import public_base_url
    from app.instance_config import artifacts_config, artifacts_origin

    hosts = {urlsplit(public_base_url()).hostname}
    reader = (artifacts_config().get("host") or "").strip()
    if reader:
        hosts.add(urlsplit(artifacts_origin(reader)).hostname)
    return frozenset(h for h in hosts if h)


def referenced_candidates(text: str | None) -> list[str]:
    out: list[str] = []
    for match in _CANDIDATE.finditer(text or ""):
        raw = match.group(0).rstrip(_TRAILING)
        probe = "https://local" + raw if raw.startswith("/") else raw
        try:
            kind, _token = parse_artifact_ref(probe)
        except ArtifactRefError:
            continue
        if kind != "bare" and raw not in out:
            out.append(raw)
    return out


def referenced_artifact_ids(repo: Any, *texts: str | None, imported: bool = False) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    checked = 0
    local = local_hosts() if imported else frozenset()
    for text in texts:
        for match in _CANDIDATE.finditer(text or ""):
            if checked >= MAX_CANDIDATES or len(found) >= MAX_REFERENCES:
                return found
            raw = match.group(0).rstrip(_TRAILING)
            if raw.startswith("/"):
                if imported:
                    continue
                raw = "https://local" + raw
            elif imported and urlsplit(raw).hostname not in local:
                continue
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


def index_artifact(svc: Any, artifact_id: str, _attempt: int = 1) -> str:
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
    authored = (html_text, markdown) if markdown and markdown.strip() else (html_text,)
    meta = " ".join([version.get("summary") or "", *[str(k) for k in (version.get("keywords") or [])]])
    stamp = svc.decisions.repo.index_stamp(artifact_id)
    decision_text = svc.decisions.repo.index_text(
        artifact_id, field_chars=MAX_DECISION_FIELD_CHARS, limit=MAX_DECISIONS_INDEXED
    )[:MAX_DECISION_CHARS]
    repo.upsert_search_index(
        artifact_id,
        number,
        title=artifact.get("title") or "",
        meta=meta,
        body=(decision_text + " " + text_of_html(html_text)[:MAX_BODY_CHARS]).strip(),
    )
    targets = [
        t
        for t in referenced_artifact_ids(repo, *authored, imported=bool(artifact.get("imported_from")))
        if t != artifact_id
    ]
    repo.replace_reference_links(artifact_id, number, targets)
    if svc.decisions.repo.index_stamp(artifact_id) != stamp:
        return index_artifact(svc, artifact_id, _attempt + 1) if _attempt < MAX_INDEX_ATTEMPTS else "indexed"
    return "indexed"


def run_index_job(payload: dict) -> dict:
    from src.artifacts.service import service

    svc = service()
    artifact_id = payload.get("artifact_id")
    if artifact_id:
        return {"status": index_artifact(svc, str(artifact_id))}
    attempted: set[str] = set()
    errors = 0
    indexed = 0
    for _ in range(SWEEP_BATCHES_PER_RUN):
        ids = svc.repo.stale_index_ids(SWEEP_BATCH, exclude=attempted)
        if not ids:
            return {"status": "swept", "artifacts": len(attempted), "errors": errors}
        for one in ids:
            attempted.add(one)
            try:
                index_artifact(svc, one)
                indexed += 1
            except Exception:
                errors += 1
                log.exception("artifacts: indexing %s failed", one)
    if indexed:
        enqueue_index(continuation=True)
    return {"status": "swept", "artifacts": len(attempted), "errors": errors, "continued": bool(indexed)}


def enqueue_index(artifact_id: str | None = None, *, continuation: bool = False) -> None:
    try:
        from src.artifacts.ids import prefixed
        from src.repositories import jobs_repo

        if artifact_id:
            key = f"artifacts-index:{artifact_id}"
        elif continuation:
            key = prefixed("artifacts-index-sweep")
        else:
            key = "artifacts-index:sweep"
        payload = {"artifact_id": artifact_id} if artifact_id else {}
        jobs_repo().enqueue("artifacts-index", payload, idempotency_key=key)
    except Exception:
        log.exception("artifacts: could not enqueue indexing for %s", artifact_id or "a sweep")
