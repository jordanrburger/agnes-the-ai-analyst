from __future__ import annotations

import html as html_lib
import logging
import re
import time
from collections.abc import Iterator, Sequence
from typing import Any
from urllib.parse import urlsplit

from src.artifacts.errors import NotFound
from src.artifacts.refs import ArtifactRefError, parse_artifact_ref
from src.artifacts.search_models import EmbeddingsConfig, SearchModelError, embed, embeddings_config
from src.artifacts.search_sections import HEADING_SEPARATOR, Section, split_sections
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
INDEX_EMBED_TIMEOUT_S = 60.0
SECTION_SWEEP_BUDGET_S = 120.0
MAX_PAGE_TEXT_CHARS = 400_000
MAX_PAGE_SECTIONS = 200
MAX_PAGE_META_CHARS = 20_000
PAGE_READ_CHUNK_BYTES = 1 << 16

SNIPPET_START = ""
SNIPPET_STOP = ""

_CANDIDATE = re.compile(r"https?://[^\s\"'<>)\]]+|(?<![\w/:.])/artifacts/[A-Za-z0-9_-]+", re.IGNORECASE)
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


def origin_of(url: str) -> tuple[str, str, int] | None:
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        scheme = parts.scheme.lower()
        port = parts.port if parts.port is not None else {"http": 80, "https": 443}.get(scheme)
        if port == 0:
            return None
    except (ValueError, UnicodeError):
        return None
    if not host or scheme not in ("http", "https") or port is None:
        return None
    return scheme, host, port


def local_origins() -> frozenset[tuple[str, str, int]]:
    from app.auth.public_url import public_base_url
    from app.instance_config import artifacts_config, artifacts_origin

    urls = [public_base_url()]
    reader = (artifacts_config().get("host") or "").strip()
    if reader:
        urls.append(artifacts_origin(reader))
    return frozenset(o for o in (origin_of(u) for u in urls) if o is not None)


def is_local_origin(url: str) -> bool:
    origin = origin_of(url)
    return origin is not None and origin in local_origins()


def iter_candidates(text: str | None, *, ceiling: int | None = None) -> Iterator[str]:
    found: set[str] = set()
    for examined, match in enumerate(_CANDIDATE.finditer(text or ""), start=1):
        if ceiling is not None and examined > ceiling:
            return
        raw = match.group(0).rstrip(_TRAILING)
        if raw in found:
            continue
        found.add(raw)
        probe = "https://local" + raw if raw.startswith("/") else raw
        try:
            kind, _token = parse_artifact_ref(probe)
        except ArtifactRefError:
            continue
        except ValueError:
            kind = "unparseable"
        if kind != "bare":
            yield raw


def referenced_artifact_ids(repo: Any, *texts: str | None, imported: bool = False) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    checked = 0
    local = local_origins() if imported else frozenset()
    for text in texts:
        for match in _CANDIDATE.finditer(text or ""):
            if checked >= MAX_CANDIDATES or len(found) >= MAX_REFERENCES:
                return found
            raw = match.group(0).rstrip(_TRAILING)
            if raw.startswith("/"):
                if imported:
                    continue
                raw = "https://local" + raw
            elif imported and origin_of(raw) not in local:
                continue
            try:
                kind, token = parse_artifact_ref(raw)
            except (ArtifactRefError, ValueError):
                continue
            if kind == "bare" or token in seen:
                continue
            seen.add(token)
            checked += 1
            target = repo.get(token) if kind == "id" else repo.get_by_share_id(token)
            if target is not None and target["id"] not in found:
                found.append(target["id"])
    return found


def index_artifact(svc: Any, artifact_id: str, _attempt: int = 1, *, strict_sections: bool = False) -> str:
    repo = svc.repo
    config = semantic_indexing()
    generation = _sections_repo().next_generation() if config is not None else 0
    artifact = repo.get(artifact_id)
    if artifact is None:
        return "gone"
    head = artifact.get("head_version")
    version = repo.get_version(artifact_id, int(head)) if head else None
    if version is None or version.get("state") != "live":
        repo.delete_search_index(artifact_id)
        repo.replace_reference_links(artifact_id, None, [])
        if config is not None:
            _sections_repo().delete(artifact_id, generation=generation)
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
    page_meta = _pages_meta(_live_pages(artifact_id)) if artifact.get("status") != "trashed" else ""
    if page_meta:
        meta = f"{meta} {page_meta}".strip()
    stamp = svc.decisions.repo.index_stamp(artifact_id)
    decision_text = svc.decisions.repo.index_text(
        artifact_id, field_chars=MAX_DECISION_FIELD_CHARS, limit=MAX_DECISIONS_INDEXED
    )[:MAX_DECISION_CHARS]
    body_text = text_of_html(html_text)[:MAX_BODY_CHARS]
    repo.upsert_search_index(
        artifact_id,
        number,
        title=artifact.get("title") or "",
        meta=meta,
        body=(decision_text + " " + body_text).strip(),
    )
    targets = [
        t
        for t in referenced_artifact_ids(repo, *authored, imported=bool(artifact.get("imported_from")))
        if t != artifact_id
    ]
    repo.replace_reference_links(artifact_id, number, targets)
    trashed = artifact.get("status") == "trashed"
    pages = _live_pages(artifact_id) if config is not None and not trashed else []
    if config is not None and trashed:
        _sections_repo().delete(artifact_id, generation=generation)
    elif config is not None:
        try:
            _write_sections(
                artifact_id,
                number,
                config,
                generation,
                title=artifact.get("title") or "",
                markdown=markdown,
                text=body_text,
                decisions=decision_text,
                pages=_page_sections(svc, artifact.get("title") or "", pages),
                stamp=_index_stamp(pages),
                page_versions={p["id"]: int(p["head_version"]) for p in pages},
            )
        except SearchModelError as exc:
            _sections_repo().delete(artifact_id, generation=generation)
            if strict_sections:
                raise
            log.warning("artifacts: section embeddings for %s skipped: %s", artifact_id, exc)
    if svc.decisions.repo.index_stamp(artifact_id) != stamp or (
        config is not None and not trashed and _page_key(_live_pages(artifact_id)) != _page_key(pages)
    ):
        return (
            index_artifact(svc, artifact_id, _attempt + 1, strict_sections=strict_sections)
            if _attempt < MAX_INDEX_ATTEMPTS
            else "stale"
        )
    return "indexed"


def _pages_on() -> bool:
    from app.artifacts.knowledge import enabled

    return bool(enabled())


def _live_pages(artifact_id: str) -> list[dict]:
    from src.repositories import artifact_pages_repo

    if not _pages_on():
        return []
    return [p for p in artifact_pages_repo().list(artifact_id) if p.get("head_version") is not None]


def _page_key(pages: Sequence[dict]) -> list[tuple[str, int, str]]:
    return [(p["id"], int(p["head_version"]), p.get("title") or "") for p in pages]


def _index_stamp(pages: Sequence[dict]) -> str:
    from src.repositories.artifact_search_sections_pg import index_stamp

    return index_stamp(_page_key(pages))


def _read_prefix(store: Any, key: str, limit: int) -> bytes | None:
    stream = store.open_stream(key, chunk_size=min(limit, PAGE_READ_CHUNK_BYTES))
    if stream is None:
        return None
    raw = bytearray()
    try:
        for chunk in stream:
            raw.extend(chunk[: limit - len(raw)])
            if len(raw) >= limit:
                break
    finally:
        close = getattr(stream, "close", None)
        if callable(close):
            close()
    return bytes(raw)


def _page_meta_text(row: dict) -> str:
    return " ".join([row.get("summary") or "", *[str(k) for k in (row.get("keywords") or [])]]).strip()


def _pages_meta(pages: Sequence[dict]) -> str:
    from src.repositories import artifact_pages_repo

    pages_repo = artifact_pages_repo()
    parts: list[str] = []
    for page in pages[:MAX_PAGE_SECTIONS]:
        row = pages_repo.version(page["id"], int(page["head_version"]))
        text = _page_meta_text(row) if row else ""
        if text:
            parts.append(text)
    return " ".join(parts)[:MAX_PAGE_META_CHARS]


def _page_sections(svc: Any, title: str, pages: Sequence[dict]) -> list[Section]:
    from src.repositories import artifact_pages_repo

    pages_repo = artifact_pages_repo()
    budget = MAX_PAGE_TEXT_CHARS
    out: list[Section] = []
    for page in pages[:MAX_PAGE_SECTIONS]:
        if budget <= 0 or len(out) >= MAX_PAGE_SECTIONS:
            break
        row = pages_repo.version(page["id"], int(page["head_version"]))
        if row is None or not row.get("source_key"):
            continue
        raw = _read_prefix(svc.store, row["source_key"], budget * 4)
        if raw is None:
            continue
        text = raw.decode("utf-8", errors="ignore")[:budget]
        budget -= len(text)
        page_title = (page.get("title") or row.get("title") or "").strip()
        prefix = HEADING_SEPARATOR.join(part for part in (title.strip(), page_title) if part)
        described = _page_meta_text(row)
        if described:
            text = f"{described}\n\n{text}"
        out.extend(split_sections(prefix, markdown=text, page_id=page["id"], max_sections=MAX_PAGE_SECTIONS - len(out)))
    return out


def _sections_repo() -> Any:
    from src.repositories import artifact_search_sections_repo

    return artifact_search_sections_repo()


def semantic_indexing() -> EmbeddingsConfig | None:
    from app.switches import switch_value

    if not switch_value("better_search"):
        return None
    config = embeddings_config()
    if config is None or not _sections_repo().vector_enabled():
        return None
    return config


def _current_fingerprint() -> str | None:
    config = embeddings_config()
    return config.fingerprint if config is not None else None


def repair_vector_column() -> None:
    from app.switches import switch_value

    config = embeddings_config() if switch_value("better_search") else None
    if config is None:
        return
    if not _sections_repo().vector_enabled():
        if not _sections_repo().enable_vector():
            log.info("artifacts: semantic search waits for the Postgres vector extension")
            return
        log.info("artifacts: the section index now stores pgvector embeddings; artifacts are indexed again")
    try:
        _sections_repo().ensure_vector_index(config.dimensions)
    except Exception:
        log.exception("artifacts: building the section vector index failed")


def _write_sections(
    artifact_id: str,
    number: int,
    config: EmbeddingsConfig,
    generation: int,
    *,
    title: str,
    markdown: str | None,
    text: str,
    decisions: str,
    pages: Sequence[Section] = (),
    stamp: str,
    page_versions: dict[str, int] | None = None,
) -> bool:
    from src.repositories.artifact_search_sections_pg import SectionRow

    home = split_sections(title, markdown=markdown, text=text, decisions=decisions)
    sections = [*home, *pages]
    vectors = (
        embed(config, [s.text for s in sections], timeout_s=max(config.timeout_ms / 1000, INDEX_EMBED_TIMEOUT_S))
        if sections
        else []
    )
    rows = [
        SectionRow(
            page_id=s.page_id,
            ordinal=s.ordinal,
            heading_path=s.heading_path,
            text=s.text,
            embedding=v,
            page_version=(page_versions or {}).get(s.page_id, 0),
        )
        for s, v in zip(sections, vectors, strict=True)
    ]
    if not home:
        rows.insert(0, SectionRow(page_id="", ordinal=0, heading_path="", text="", embedding=None))
    return bool(
        _sections_repo().replace(
            artifact_id,
            version_number=number,
            fingerprint=config.fingerprint,
            generation=generation,
            sections=rows,
            stamp=stamp,
            current_fingerprint=_current_fingerprint,
        )
    )


def _sweep_sections(svc: Any, config: EmbeddingsConfig) -> tuple[int, int]:
    attempted: set[str] = set()
    done = errors = 0
    started = time.monotonic()
    for _ in range(SWEEP_BATCHES_PER_RUN):
        ids = _sections_repo().stale_ids(config.fingerprint, SWEEP_BATCH, exclude=attempted, pages=_pages_on())
        if not ids:
            break
        for one in ids:
            if time.monotonic() - started > SECTION_SWEEP_BUDGET_S:
                return done, errors
            attempted.add(one)
            try:
                index_artifact(svc, one, strict_sections=True)
            except SearchModelError as exc:
                log.warning("artifacts: section backfill stopped at %s: %s", one, exc)
                return done, errors + 1
            except Exception:
                errors += 1
                log.exception("artifacts: indexing %s failed", one)
                continue
            done += 1
    return done, errors


def run_index_job(payload: dict) -> dict:
    from src.artifacts.service import service

    svc = service()
    artifact_id = payload.get("artifact_id")
    if artifact_id:
        return {"status": index_artifact(svc, str(artifact_id))}
    attempted: set[str] = set()
    errors = 0
    indexed = 0
    exhausted = False
    for _ in range(SWEEP_BATCHES_PER_RUN):
        ids = svc.repo.stale_index_ids(SWEEP_BATCH, exclude=attempted)
        if not ids:
            exhausted = True
            break
        for one in ids:
            attempted.add(one)
            try:
                index_artifact(svc, one)
                indexed += 1
            except Exception:
                errors += 1
                log.exception("artifacts: indexing %s failed", one)
    if exhausted:
        repair_vector_column()
    config = semantic_indexing() if exhausted else None
    if config is not None:
        sectioned, section_errors = _sweep_sections(svc, config)
        errors += section_errors
        indexed += sectioned
        if not sectioned:
            return {"status": "swept", "artifacts": len(attempted), "errors": errors}
    elif exhausted:
        return {"status": "swept", "artifacts": len(attempted), "errors": errors}
    if indexed:
        enqueue_index(continuation=True)
    return {"status": "swept", "artifacts": len(attempted), "errors": errors, "continued": bool(indexed)}


def enqueue_page_index(artifact_id: str) -> None:
    from app.switches import switch_value

    if switch_value("better_search"):
        enqueue_index(artifact_id)


def enqueue_index(artifact_id: str | None = None, *, continuation: bool = False, strict: bool = False) -> None:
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
        if strict:
            raise
        log.exception("artifacts: could not enqueue indexing for %s", artifact_id or "a sweep")
