from __future__ import annotations

import hashlib
import html as html_lib
import logging
import re
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from src.artifacts import search_mirror
from src.artifacts.errors import ArtifactError, NotFound, StorageFailed
from src.artifacts.refs import ArtifactRefError, parse_artifact_ref
from src.artifacts.search_models import (
    EmbeddingsConfig,
    SearchModelError,
    builtin_config_for,
    embed,
    embeddings_config,
    target_builtin_config,
)
from src.artifacts.search_sections import (
    HEADING_SEPARATOR,
    FALLBACK,
    MAX_SECTIONS,
    PAGE_DESCRIPTION,
    Section,
    map_windows,
    split_sections,
)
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
INLINE_REWRITE_REST_S = 30.0
SWEEP_CONTINUATION_KEY = "artifacts-index-sweep"
MAX_PAGE_TEXT_CHARS = 400_000
MAX_PAGE_SECTIONS = 200
PAGE_READ_CHUNK_BYTES = 1 << 16
OUTLINE_UNAVAILABLE = "outline_unavailable"
_search_index_rests: dict[str, float] = {}
_templates_seen: dict[str, tuple[float, ...]] = {}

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
            if kind == "id":
                target = repo.get(token)
            elif kind == "words":
                target = repo.get_by_link_words(token)
            else:
                target = repo.get_by_share_id(token)
            if target is not None and target["id"] not in found:
                found.append(target["id"])
    return found


def index_artifact(svc: Any, artifact_id: str, _attempt: int = 1, *, strict_sections: bool = False) -> str:
    config = semantic_indexing()
    generation = _sections_repo().next_generation() if config is not None else 0
    try:
        return _index_once(svc, artifact_id, config, generation, _attempt, strict_sections)
    except SearchModelError:
        raise
    except Exception:
        if config is not None:
            _fence(artifact_id, generation)
        raise


def _index_once(
    svc: Any,
    artifact_id: str,
    config: EmbeddingsConfig | None,
    generation: int,
    _attempt: int,
    strict_sections: bool,
) -> str:
    repo = svc.repo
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
    ensured: set[str] = set()
    pages = _live_pages(artifact_id) if config is not None and not trashed else []
    if config is not None and trashed:
        _sections_repo().delete(artifact_id, generation=generation)
    elif config is not None:
        try:
            title = artifact.get("title") or ""
            _write_sections(
                artifact_id,
                number,
                config,
                generation,
                home=_home_sections(svc, artifact_id, version, title, markdown, body_text, decision_text, ensured),
                pages=_page_sections(svc, title, pages, ensured=ensured),
                stamp=_index_stamp(pages),
                page_versions={p["id"]: int(p["head_version"]) for p in pages},
            )
        except SearchModelError as exc:
            _fence(artifact_id, generation)
            if strict_sections:
                raise
            log.warning("artifacts: section embeddings for %s skipped: %s", artifact_id, exc)
    if not trashed:
        _ensure_head_maps(svc, artifact_id, version, skip=ensured)
    if svc.decisions.repo.index_stamp(artifact_id) != stamp or (
        config is not None and not trashed and _page_key(_live_pages(artifact_id)) != _page_key(pages)
    ):
        return (
            index_artifact(svc, artifact_id, _attempt + 1, strict_sections=strict_sections)
            if _attempt < MAX_INDEX_ATTEMPTS
            else "stale"
        )
    return "indexed"


def _fence(artifact_id: str, generation: int) -> None:
    try:
        _sections_repo().mark_stale(artifact_id, generation=generation)
    except Exception:
        log.exception("artifacts: could not mark the section index of %s for the sweep", artifact_id)


def _pages_on() -> bool:
    from app.artifacts.knowledge import enabled

    return bool(enabled())


def _ensure_head_maps(svc: Any, artifact_id: str, version: dict, skip: Collection[str] = ()) -> None:
    from app.artifacts.knowledge import enabled
    from src.artifacts.pages import home_page_id
    from src.artifacts.section_edit import ensure_map
    from src.repositories import artifact_pages_repo
    from src.repository_errors import RequiresPostgresBackend

    if not enabled():
        return
    heads: list[tuple[str, bool, dict | None]] = [(home_page_id(artifact_id), True, version)]
    try:
        pages = artifact_pages_repo()
        for page in pages.list(artifact_id):
            if page.get("head_version") is not None:
                heads.append((page["id"], False, pages.version(page["id"], int(page["head_version"]))))
    except Exception:
        log.warning("artifacts: could not list the pages of %s for their outlines", artifact_id, exc_info=True)
    for page_id, is_home, row in heads:
        if page_id in skip or row is None or row.get("state") != "live":
            continue
        try:
            ensure_map(svc, artifact_id, page_id, is_home, int(row["number"]), row)
        except RequiresPostgresBackend:
            return
        except Exception:
            log.warning("artifacts: could not rebuild the outline of %s/%s", artifact_id, page_id, exc_info=True)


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


class _SourceMissing(Exception):
    pass


def _mapped(
    svc: Any,
    artifact_id: str,
    canonical: str,
    is_home: bool,
    row: dict,
    title: str,
    *,
    page_id: str,
    start: int,
    limit: int,
    ensured: set[str] | None = None,
) -> list[Section] | None:
    from src.artifacts.section_edit import ensure_map
    from src.artifacts.sections import OK

    if ensured is not None:
        ensured.add(canonical)
    try:
        outline = ensure_map(svc, artifact_id, canonical, is_home, int(row["number"]), row)
    except StorageFailed as exc:
        raise _SourceMissing(str(exc)) from exc
    except ArtifactError as exc:
        if exc.code != OUTLINE_UNAVAILABLE:
            raise
        log.info("artifacts: %s/%s is indexed without its section map: %s", artifact_id, canonical, exc)
        return None
    if outline.get("status") != OK:
        return None
    raw = svc.store.get_bytes(row["source_key"]) if row.get("source_key") else None
    if raw is None:
        raise _SourceMissing("the source object is missing")
    if hashlib.sha256(raw).hexdigest() != outline.get("source_sha256"):
        log.info("artifacts: %s/%s is indexed without its section map: the source changed", artifact_id, canonical)
        return None
    try:
        source = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return map_windows(
        title,
        source,
        list(outline.get("sections") or []),
        parser_version=int(outline["parser_version"]),
        page_id=page_id,
        start=start,
        limit=limit,
    )


def _home_sections(
    svc: Any,
    artifact_id: str,
    version: dict,
    title: str,
    markdown: str | None,
    text: str,
    decisions: str,
    ensured: set[str] | None = None,
) -> list[Section]:
    from src.artifacts.pages import home_page_id

    try:
        home = _mapped(
            svc,
            artifact_id,
            home_page_id(artifact_id),
            True,
            version,
            title,
            page_id="",
            start=0,
            limit=MAX_SECTIONS,
            ensured=ensured,
        )
    except _SourceMissing as exc:
        log.warning("artifacts: the home source of %s is indexed from its text: %s", artifact_id, exc)
        home = None
    if home is None:
        home = split_sections(title, markdown=markdown, text=text)
    return [
        *home,
        *split_sections(title, decisions=decisions, start=len(home), max_sections=MAX_SECTIONS - len(home)),
    ]


def _page_sections(svc: Any, title: str, pages: Sequence[dict], *, ensured: set[str] | None = None) -> list[Section]:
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
        page_title = (page.get("title") or row.get("title") or "").strip()
        prefix = HEADING_SEPARATOR.join(part for part in (title.strip(), page_title) if part)
        room = MAX_PAGE_SECTIONS - len(out)
        described = split_sections(
            prefix, text=_page_meta_text(row), page_id=page["id"], max_sections=room, origin=PAGE_DESCRIPTION
        )
        try:
            mapped = _mapped(
                svc,
                str(page.get("artifact_id") or row.get("artifact_id") or ""),
                page["id"],
                False,
                row,
                prefix,
                page_id=page["id"],
                start=len(described),
                limit=room - len(described),
                ensured=ensured,
            )
        except _SourceMissing as exc:
            log.warning("artifacts: page %s is left out of the section index: %s", page["id"], exc)
            continue
        windows: list[Section] = [*described, *(mapped or [])]
        spent = 0
        if mapped is None:
            raw = _read_prefix(svc.store, row["source_key"], budget * 4)
            if raw is None:
                continue
            text = raw.decode("utf-8", errors="ignore")[:budget]
            windows.extend(
                split_sections(
                    prefix, markdown=text, page_id=page["id"], start=len(described), max_sections=room - len(described)
                )
            )
            spent = len(text)
        for window in windows:
            if budget <= 0 and window.origin != FALLBACK:
                break
            out.append(window)
            if window.origin != FALLBACK:
                budget -= len(window.text)
        budget -= spent
    return out


def _sections_repo() -> Any:
    from src.repositories import artifact_search_sections_repo

    return artifact_search_sections_repo()


def semantic_indexing() -> EmbeddingsConfig | None:
    from app.switches import switch_value

    if not switch_value("better_search"):
        return None
    return embeddings_config()


def pending_index_ids(config: EmbeddingsConfig, limit: int) -> list[str]:
    return _sections_repo().stale_ids(config.fingerprint, limit, pages=_pages_on())


def _current_fingerprint() -> str | None:
    config = semantic_indexing()
    return config.fingerprint if config is not None else None


def _current_target_fingerprint() -> str | None:
    config = target_builtin_config()
    return config.fingerprint if config is not None else None


def repair_vector_column() -> None:
    from app.switches import switch_value

    config = embeddings_config() if switch_value("better_search") else None
    if config is None:
        return
    if not _sections_repo().vector_enabled():
        if not _sections_repo().enable_vector():
            return
        from src.artifacts import section_vectors

        section_vectors.reset()
        log.info("artifacts: the section index now stores pgvector embeddings; artifacts are indexed again")
    try:
        if not _sections_repo().ensure_inline_vectors():
            enqueue_index(continuation=True, rest_seconds=INLINE_REWRITE_REST_S)
    except Exception:
        log.exception("artifacts: moving the section vectors into their rows failed")
    target = target_builtin_config()
    for dimensions in dict.fromkeys([config.dimensions, *([target.dimensions] if target is not None else [])]):
        try:
            _sections_repo().ensure_vector_index(dimensions)
        except Exception:
            log.exception("artifacts: building the section vector index failed")


def ensure_search_vector_indexes() -> None:
    from app.switches import switch_value
    from src.repositories import search_index_repo

    if not switch_value("artifact_search_index"):
        return
    for fingerprint in dict.fromkeys(filter(None, (_current_fingerprint(), _current_target_fingerprint()))):
        if time.monotonic() < _search_index_rests.get(fingerprint, 0.0):
            continue
        try:
            built = search_index_repo().ensure_vector_index(fingerprint)
        except Exception:
            built = False
            log.exception("artifacts: building the search index of %s failed", fingerprint)
        if not built:
            _search_index_rests[fingerprint] = time.monotonic() + search_mirror.BUILD_REQUEST_SECONDS


def _write_sections(
    artifact_id: str,
    number: int,
    config: EmbeddingsConfig,
    generation: int,
    *,
    home: Sequence[Section],
    pages: Sequence[Section] = (),
    stamp: str,
    page_versions: dict[str, int] | None = None,
    keep_fingerprint: str | None = None,
    current_fingerprint: Callable[[], str | None] | None = None,
) -> bool:
    from src.repositories.artifact_search_sections_pg import SectionRow

    sections = [*home, *pages]
    known = _sections_repo().vectors_by_text(artifact_id, config.fingerprint) if sections else {}
    missing = list(dict.fromkeys(s.text for s in sections if s.text not in known))
    if missing:
        fresh = embed(config, missing, timeout_s=max(config.timeout_ms / 1000, INDEX_EMBED_TIMEOUT_S))
        known = {**known, **dict(zip(missing, fresh, strict=True))}
    vectors = [known[s.text] for s in sections]
    rows = [
        SectionRow(
            page_id=s.page_id,
            ordinal=s.ordinal,
            heading_path=s.heading_path,
            text=s.text,
            embedding=v,
            page_version=(page_versions or {}).get(s.page_id, 0) if s.page_id else number,
            origin=s.origin,
            section_id=s.section_id,
            section_sha256=s.section_sha256,
            parser_version=s.parser_version,
        )
        for s, v in zip(sections, vectors, strict=True)
    ]
    if not home:
        rows.insert(0, SectionRow(page_id="", ordinal=0, heading_path="", text="", embedding=None, page_version=number))
    return bool(
        _sections_repo().replace(
            artifact_id,
            version_number=number,
            fingerprint=config.fingerprint,
            generation=generation,
            sections=rows,
            stamp=stamp,
            current_fingerprint=current_fingerprint or _current_fingerprint,
            keep_fingerprint=keep_fingerprint,
            ignore_fingerprint=None if keep_fingerprint else _current_target_fingerprint(),
        )
    )


def index_target_sections(svc: Any, artifact_id: str, config: EmbeddingsConfig) -> str:
    repo = svc.repo
    artifact = repo.get(artifact_id)
    if artifact is None or artifact.get("status") == "trashed":
        return "skipped"
    head = artifact.get("head_version")
    version = repo.get_version(artifact_id, int(head)) if head else None
    if version is None or version.get("state") != "live":
        return "skipped"
    number = int(version["number"])
    try:
        html_text = svc.read_html_text(artifact_id, number)
    except NotFound:
        html_text = ""
    markdown = svc._source_markdown(version) if html_text else None
    decision_text = svc.decisions.repo.index_text(
        artifact_id, field_chars=MAX_DECISION_FIELD_CHARS, limit=MAX_DECISIONS_INDEXED
    )[:MAX_DECISION_CHARS]
    body_text = text_of_html(html_text)[:MAX_BODY_CHARS]
    title = artifact.get("title") or ""
    pages = _live_pages(artifact_id)
    serving = embeddings_config()
    ensured: set[str] = set()
    _write_sections(
        artifact_id,
        number,
        config,
        _sections_repo().next_generation(),
        home=_home_sections(svc, artifact_id, version, title, markdown, body_text, decision_text, ensured),
        pages=_page_sections(svc, title, pages, ensured=ensured),
        stamp=_index_stamp(pages),
        page_versions={p["id"]: int(p["head_version"]) for p in pages},
        keep_fingerprint=serving.fingerprint if serving is not None else None,
        current_fingerprint=_current_target_fingerprint,
    )
    return "indexed"


def _sweep_target(svc: Any, config: EmbeddingsConfig) -> tuple[int, int]:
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
                index_target_sections(svc, one, config)
            except SearchModelError as exc:
                log.warning("artifacts: target section backfill stopped at %s: %s", one, exc)
                return done, errors + 1
            except Exception:
                errors += 1
                log.exception("artifacts: indexing the target vectors of %s failed", one)
                continue
            done += 1
    return done, errors


def _drop_old_vectors() -> bool:
    from src.ingest.embeddings import serving_model_key, target_model_key, transition_enabled

    if semantic_indexing() is None or not transition_enabled():
        return False
    serving = serving_model_key()
    if serving != target_model_key():
        return False
    budget = SWEEP_BATCH * 50
    try:
        return _sections_repo().drop_other_fingerprints(builtin_config_for(serving).fingerprint, budget) >= budget
    except Exception:
        log.exception("artifacts: removing the vectors of the previous model failed")
        return False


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


def _sweep_rest(config: EmbeddingsConfig | None, busy_seconds: float) -> float:
    if config is None or not config.builtin:
        return 0.0
    from src.ingest.embeddings import background_rest_seconds

    return background_rest_seconds(busy_seconds)


def _resting() -> bool:
    from src.repositories import jobs_repo

    now = datetime.now(UTC)
    return any(
        job.get("run_after") and job["run_after"] > now
        for job in jobs_repo().list_by_idempotency_prefix(SWEEP_CONTINUATION_KEY + "_", statuses=["queued"])
    )


def run_index_job(payload: dict) -> dict:
    from src.artifacts.service import service

    svc = service()
    if payload.get("links_backfill"):
        from src.artifacts.revision_links import run_backfill

        return run_backfill(svc)
    artifact_id = payload.get("artifact_id")
    if artifact_id:
        status = index_artifact(svc, str(artifact_id))
        if status == "indexed" and semantic_indexing() is not None:
            enqueue_index()
        return {"status": status}
    if _resting():
        return {"status": "resting"}
    started = time.monotonic()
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
    mirror_full = False
    if exhausted:
        repair_vector_column()
        mirror_full = sync_search_index(svc, payload.get("mirror_after")) >= SWEEP_BATCH
        ensure_search_vector_indexes()
    config = semantic_indexing() if exhausted else None
    more = bool(indexed) if not exhausted else mirror_full
    if config is not None:
        sectioned, section_errors = _sweep_sections(svc, config)
        errors += section_errors
        indexed += sectioned
        target = target_builtin_config()
        targeted = 0
        if target is not None:
            targeted, target_errors = _sweep_target(svc, target)
            errors += target_errors
            indexed += targeted
        retiring = _drop_old_vectors()
        more = more or bool(sectioned or targeted) or retiring
        if not more:
            _detect_templates(config)
    if not more:
        return {"status": "swept", "artifacts": len(attempted), "errors": errors}
    enqueue_index(continuation=True, rest_seconds=_sweep_rest(semantic_indexing(), time.monotonic() - started))
    return {"status": "swept", "artifacts": len(attempted), "errors": errors, "continued": True}


def sync_search_index(svc: Any, after: str | None = None) -> int:
    from src.repositories import artifact_search_sections_repo

    try:
        repo = artifact_search_sections_repo()
        return repo.sync_search_index(repo.artifacts_out_of_sync_with_search_index(SWEEP_BATCH, after))
    except Exception:
        log.exception("artifacts: syncing the search index failed")
        return 0


def _detect_templates(config: EmbeddingsConfig) -> None:
    from src.artifacts import templates

    try:
        signature = (
            *_sections_repo().template_signature(config.fingerprint),
            templates.nearby_template_min_artifacts(),
            templates.nearby_template_similarity(),
        )
        if _templates_seen.get(config.fingerprint) == signature:
            return
        outcome = templates.detect(config)
        if outcome.get("status") == "done" and not outcome.get("errors"):
            _templates_seen[config.fingerprint] = signature
    except Exception:
        log.exception("artifacts: template detection failed")


def enqueue_page_index(artifact_id: str) -> None:
    from app.switches import switch_value

    if switch_value("better_search"):
        enqueue_index(artifact_id)


def enqueue_index(
    artifact_id: str | None = None,
    *,
    continuation: bool = False,
    strict: bool = False,
    rest_seconds: float = 0.0,
    mirror_after: str | None = None,
) -> None:
    try:
        from src.artifacts.ids import prefixed
        from src.repositories import jobs_repo

        if artifact_id:
            key = f"artifacts-index:{artifact_id}"
        elif continuation:
            key = prefixed(SWEEP_CONTINUATION_KEY)
        else:
            key = "artifacts-index:sweep"
        payload = {"artifact_id": artifact_id} if artifact_id else {}
        if mirror_after is not None and not artifact_id:
            payload["mirror_after"] = mirror_after
        jobs_repo().enqueue(
            "artifacts-index",
            payload,
            idempotency_key=key,
            run_after=datetime.now(UTC) + timedelta(seconds=rest_seconds) if rest_seconds > 0 else None,
        )
    except Exception:
        if strict:
            raise
        log.exception("artifacts: could not enqueue indexing for %s", artifact_id or "a sweep")
