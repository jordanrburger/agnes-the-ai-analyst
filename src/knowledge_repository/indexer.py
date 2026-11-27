from __future__ import annotations

import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import yaml

from src.ingest import embeddings
from src.ingest.embeddings import builtin_dimension
from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository import privacy, storage
from src.knowledge_repository.reader import RepositoryReader

logger = logging.getLogger(__name__)

JOB_KIND = "knowledge-repository-index"
RELABEL_SWEEP_LIMIT = 100
FILL_BATCH = 8
FILL_SECONDS = 60.0
MAX_INDEXED_BYTES = 2 * 1024 * 1024
_MAX_PASSES = 5
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_WIKILINK = re.compile(r"!?\[\[([^\[\]|#\n]+)(?:#[^\[\]|\n]*)?(?:\|([^\[\]\n]*))?\]\]")


def _repos() -> tuple[Any, Any]:
    from src.repositories import knowledge_repositories_repo, knowledge_repository_index_repo

    return knowledge_repositories_repo(), knowledge_repository_index_repo()


def enqueue(user_id: str, *, follow_up: str | None = None, run_after: datetime | None = None) -> None:
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    key = f"{JOB_KIND}:{user_id}" + (f":{follow_up}" if follow_up else "")
    try:
        jobs_repo().enqueue(
            JOB_KIND,
            {"user_id": user_id},
            idempotency_key=key,
            max_attempts=job_max_attempts(JOB_KIND),
            run_after=run_after,
        )
    except Exception:
        logger.exception("could not enqueue the knowledge repository index job")


def link_key(target: str) -> str | None:
    key = target.strip().replace("\\", "/").lstrip("/")
    if key.lower().endswith(".md"):
        key = key[:-3]
    key = key.strip().lower()
    return key or None


def wikilinks(body: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for match in _WIKILINK.finditer(body):
        key = link_key(match.group(1))
        if key is None:
            continue
        text = (match.group(2) or match.group(1)).strip()[:300]
        found.append((key, text))
    return list(dict.fromkeys(found))


def _body(text: str) -> str:
    try:
        block = privacy.frontmatter_lines(text)
    except privacy.Unparseable:
        return text
    if block is None:
        return text
    lines = text.removeprefix("﻿").splitlines()
    return "\n".join(lines[len(block) + 2 :])


def _frontmatter(text: str) -> dict[str, Any]:
    try:
        fm = privacy.parse_frontmatter(text)
    except privacy.Unparseable:
        return {}
    return fm or {}


def _scalar(value: Any) -> str | None:
    if isinstance(value, str | int | float) and not isinstance(value, bool):
        cleaned = str(value).strip()
        return cleaned[:300] or None
    return None


def _sections(body: str) -> list[tuple[str | None, str]]:
    trail: list[tuple[int, str]] = []
    sections: list[tuple[str | None, str]] = []
    current: list[str] = []

    def flush() -> None:
        chunk = "\n".join(current).strip()
        if chunk:
            sections.append((" > ".join(title for _, title in trail) or None, chunk))

    for line in body.splitlines():
        heading = _HEADING.match(line)
        if heading:
            flush()
            current = [line]
            level = len(heading.group(1))
            trail = [(lvl, title) for lvl, title in trail if lvl < level]
            trail.append((level, heading.group(2).strip()))
            continue
        current.append(line)
    flush()
    return sections


def _title(path: str, fm: dict[str, Any], sections: list[tuple[str | None, str]]) -> str:
    for key in ("title", "name"):
        value = _scalar(fm.get(key))
        if value:
            return value
    for _, text in sections:
        heading = _HEADING.match(text.splitlines()[0]) if text else None
        if heading:
            return heading.group(2).strip()[:300]
    stem = path.rsplit("/", 1)[-1]
    return stem[:-3] if stem.lower().endswith(".md") else stem


def _jsonable(value: Any) -> Any:
    return yaml.safe_load(yaml.safe_dump(value, default_flow_style=False)) if value else {}


def _chunks(sections: list[tuple[str | None, str]]) -> list[dict[str, Any]]:
    from src.ingest.chunking import chunk_text
    from src.ingest.embeddings import embed_builtin_texts
    from src.ingest.text_extract import ExtractResult

    full = "\n\n".join(text for _, text in sections)
    pieces = chunk_text(ExtractResult(full_text=full, elements=sections)) if sections else []
    rows: list[dict[str, Any]] = [
        {"ordinal": p.ordinal, "text": p.text, "section_path": p.section_path} for p in pieces if p.text.strip()
    ]
    if rows:
        vectors = embed_builtin_texts([row["text"] for row in rows])
        if vectors and len(vectors) == len(rows):
            for row, vector in zip(rows, vectors):
                row["embedding"] = vector
    return rows


def _is_markdown(path: str) -> bool:
    return path.lower().endswith(".md")


def _label_json(label: privacy.Label) -> dict[str, Any]:
    return {**label.to_json(), "classifier_version": privacy.CLASSIFIER_VERSION}


def _index_file(
    index: Any, user_id: str, path: str, blob_sha: str, commit_sha: str, size: int, policy: privacy.Policy
) -> None:
    data = storage.read_blob(user_id, blob_sha)
    label = privacy.classify(path, privacy.decode_head(data), policy)
    text = data[:MAX_INDEXED_BYTES].decode("utf-8", errors="replace").replace("\x00", "")
    fm = _frontmatter(text) if label.visibility_source != "forced" else {}
    body = _body(text)
    sections = _sections(body)
    index.replace_file(
        user_id,
        file={
            "path": path,
            "blob_sha": blob_sha,
            "commit_sha": commit_sha,
            "kind": _scalar(fm.get("kind")),
            "type": _scalar(fm.get("type")),
            "title": _title(path, fm, sections),
            "visibility": label.visibility,
            "federation_scope": privacy.scope_text(label.federation_scope),
            "label": _label_json(label),
            "frontmatter": _safe_frontmatter(fm),
            "size_bytes": size,
        },
        chunks=_chunks(sections),
        links=wikilinks(body),
    )


def _safe_frontmatter(fm: dict[str, Any]) -> dict[str, Any]:
    try:
        return _jsonable(fm)
    except (yaml.YAMLError, TypeError, ValueError):
        return {}


def _policy(user_id: str, blobs: dict[str, tuple[str, int]]) -> tuple[privacy.Policy, str | None]:
    entry = blobs.get(privacy.POLICY_PATH)
    if entry is None:
        return privacy.policy_from_bytes(None), None
    return privacy.policy_from_bytes(storage.read_blob(user_id, entry[0])), entry[0]


def _policy_sha(user_id: str, ref: str | None) -> str | None:
    if not ref:
        return None
    try:
        entry = storage.tree_blobs(user_id, ref).get(privacy.POLICY_PATH)
    except RuntimeError:
        return None
    return entry[0] if entry else None


def index_once(user_id: str) -> dict[str, Any]:
    repositories, index = _repos()
    reader = RepositoryReader.indexer(user_id)
    state = repositories.index_state(reader=reader)
    if state is None or not storage.exists(user_id):
        index.clear(user_id)
        return {"status": "no_repository"}
    head = storage.head(user_id)
    if head is None:
        index.clear(user_id)
        repositories.set_indexed_sha(user_id, None)
        return {"status": "empty"}
    stale = index.has_stale_labels(reader=reader, classifier_version=privacy.CLASSIFIER_VERSION)
    other_vectors = set(
        index.paths_with_other_embeddings(
            reader=reader, dimension=builtin_dimension(), model=embeddings.vector_model_key()
        )
    )
    if head == state["indexed_sha"] and not stale and not other_vectors:
        return {"status": "current", "head_sha": head}
    blobs = storage.tree_blobs(user_id, head)
    policy, policy_sha = _policy(user_id, blobs)
    local_only = state["local_only_paths"]
    wanted: dict[str, tuple[str, int]] = {}
    for path, (sha, size) in blobs.items():
        if not _is_markdown(path) or kr_paths.is_local_only(path, local_only):
            continue
        if privacy.classify(path, None, policy).local_only:
            continue
        wanted[path] = (sha, size)
    indexed = index.indexed_files(reader=reader)
    removed = [p for p in indexed if p not in wanted]
    changed = [p for p, (sha, _) in wanted.items() if indexed.get(p) != sha or p in other_vectors]
    moved: list[tuple[str, str]] = []
    by_blob = {indexed[p]: p for p in removed}
    for path in list(changed):
        old = by_blob.pop(wanted[path][0], None) if path not in indexed else None
        if old is not None:
            moved.append((old, path))
            changed.remove(path)
            removed.remove(old)
    for old, new in moved:
        index.move_file(user_id, old, new, head)
    index.delete_files(user_id, removed)
    for path in changed:
        sha, size = wanted[path]
        _index_file(index, user_id, path, sha, head, size, policy)
    if policy_sha != _policy_sha(user_id, state["indexed_sha"]) or moved or stale:
        untouched = [p for p in wanted if p not in changed]
        relabels: dict[str, dict[str, Any]] = {}
        for path in untouched:
            data = storage.read_blob(user_id, wanted[path][0])
            relabels[path] = _label_json(privacy.classify(path, privacy.decode_head(data), policy))
        index.relabel(user_id, relabels, head)
    if repositories.index_state(reader=reader) is None or not storage.exists(user_id):
        index.clear(user_id)
        return {"status": "no_repository"}
    repositories.set_indexed_sha(user_id, head)
    return {
        "status": "indexed",
        "head_sha": head,
        "base_sha": state["indexed_sha"],
        "changed": len(changed),
        "removed": len(removed),
        "moved": len(moved),
    }


def run(payload: dict) -> dict:
    user_id = str(payload.get("user_id") or "")
    if not user_id:
        return {"status": "no_user"}
    _, index = _repos()
    result: dict[str, Any] = {"status": "current"}
    with index.index_lock(user_id) as held:
        if not held:
            return {"status": "busy"}
        base: str | None = None
        for attempt in range(_MAX_PASSES):
            result = index_once(user_id)
            if attempt == 0:
                base = result.get("base_sha")
            if result["status"] != "indexed" or storage.head(user_id) == result.get("head_sha"):
                break
    head = storage.head(user_id) if storage.exists(user_id) else None
    if head is not None and head != result.get("head_sha") and result["status"] in ("indexed", "current"):
        enqueue(user_id, follow_up=head)
    elif result["status"] == "indexed":
        from src.knowledge_repository import capture

        capture.after_index(user_id, str(result["head_sha"]), base)
    try:
        rest = fill_target_vectors(user_id)
    except Exception:
        logger.exception("could not fill the target vectors of %s", user_id)
        rest = None
    if rest is not None:
        result = {**result, "fill_rest_seconds": rest}
    try:
        index.sync_search_index(user_id)
    except Exception:
        logger.exception("could not sync the search index of %s", user_id)
    return result


def continue_fill(job: dict, result: dict | None) -> None:
    rest = (result or {}).get("fill_rest_seconds")
    user_id = str((job.get("payload_json") or {}).get("user_id") or "")
    if rest is None or not user_id:
        return
    enqueue(user_id, follow_up="fill", run_after=datetime.now(UTC) + timedelta(seconds=float(rest)))


class VectorSource:
    def stored_models(self) -> set[str]:
        return _repos()[1].stored_models(reader=RepositoryReader.vector_state())

    def has_missing_embeddings(self, model: str) -> bool:
        return _repos()[1].has_missing_embeddings(reader=RepositoryReader.vector_state(), model=model)

    def drop_retired_vectors(self, keep_model: str, limit: int) -> int:
        return _repos()[1].drop_retired_vectors(
            reader=RepositoryReader.vector_state(), keep_model=keep_model, limit=limit
        )


def _transitioning() -> bool:
    return embeddings.transition_enabled() and embeddings.vector_model_key() != embeddings.target_model_key()


def fill_target_vectors(user_id: str) -> float | None:
    from src.ingest.embeddings import embed_builtin_texts

    if not embeddings.transition_enabled():
        return None
    target = embeddings.target_model_key()
    if embeddings.serving_model_key() != target:
        embeddings.forget_retired()
    _, index = _repos()
    reader = RepositoryReader.indexer(user_id)
    started = time.monotonic()
    more = True
    while time.monotonic() - started < FILL_SECONDS:
        rows = index.list_missing_embeddings(reader=reader, model=target, limit=FILL_BATCH)
        if not rows:
            more = False
            break
        vectors = embed_builtin_texts([row["text"] for row in rows], target)
        if not vectors or len(vectors) != len(rows):
            return None
        index.set_missing_embeddings({row["id"]: v for row, v in zip(rows, vectors)}, reader=reader, model=target)
    if more:
        return embeddings.background_rest_seconds(time.monotonic() - started)
    embeddings.promote_if_complete()
    return None


def run_relabel_sweep(_payload: dict) -> dict:
    from src.knowledge_repository import settings

    if not settings.feature_enabled():
        return {"status": "disabled", "queued": 0}
    _, index = _repos()
    owners = index.owners_with_stale_labels(
        reader=RepositoryReader.relabel_sweep(),
        classifier_version=privacy.CLASSIFIER_VERSION,
        limit=RELABEL_SWEEP_LIMIT,
    )
    for owner_id in owners:
        enqueue(owner_id)
    room = RELABEL_SWEEP_LIMIT - len(owners)
    for owner_id in (
        index.owners_out_of_sync_with_search_index(reader=RepositoryReader.relabel_sweep(), limit=room)
        if room > 0
        else []
    ):
        if owner_id not in owners:
            enqueue(owner_id)
            owners.append(owner_id)
    if _transitioning():
        for owner_id in index.owners_missing_embeddings(
            reader=RepositoryReader.relabel_sweep(), model=embeddings.target_model_key(), limit=RELABEL_SWEEP_LIMIT
        ):
            if owner_id not in owners:
                enqueue(owner_id, follow_up="fill")
                owners.append(owner_id)
    return {"status": "ok", "queued": len(owners)}


def ensure_current(user_id: str, row: dict[str, Any] | None) -> bool:
    if row is None or not row.get("head_sha"):
        return True
    if row.get("indexed_sha") == row.get("head_sha"):
        return True
    enqueue(user_id)
    return False
