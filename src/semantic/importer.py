"""Import Ossie documents into ``semantic_models``, then project the valid
ones into the flat tables (``metric_definitions``, ``glossary_terms``,
``column_metadata``) queries actually read.

Fetching the raw text lives outside this module (``transports.py``, Task 9);
``import_documents`` takes already-fetched documents as an argument so the
whole pipeline — content-hash no-op, invalid-document handling, scoped
prune, projection — can be exercised without a network call or a git clone.

Pipeline, per call:

1. ``validate_document`` every incoming document.
2. Hash each document's raw text. A document whose hash matches what this
   ``(source, source_ref)`` already stored under the same slug is a no-op:
   the write — and its ``updated_at`` bump — is skipped entirely, which is
   what keeps a routine sync of mostly-unchanged content cheap.
3. Upsert everything that changed — valid documents as ``status='valid'``,
   invalid ones as ``status='invalid'`` with their errors, keyed on a stable
   digest of their own text because a malformed document has no slug to key
   on.
4. Prune ``semantic_models`` rows this ``(source, source_ref)`` previously
   wrote whose slug is not among the *valid* documents seen this run.
   Invalid documents are deliberately excluded from that keep-list: a
   document with no name can never legitimately stand in for a real model's
   slug, and letting its digest ride along would only blur
   ``delete_missing``'s guarantee that a sync can only ever delete rows it
   could itself have written.
5. Project every valid document seen this run — merged into one document
   before a single ``project_document`` call, not one call per document.
   ``project_document`` prunes its own output down to exactly what one call
   wrote, scoped to ``(source, source_ref)`` (see
   ``src/semantic/projection.py``); calling it once per sibling document
   sharing that same ``(source, source_ref)`` would have each later call
   prune the earlier call's still-valid rows right back out.

Steps 3-5 run as one unit with no early return in between: a prune that
lands while projection then raises would leave the instance with rows
deleted and nothing written back to replace them.

``source["safe_prune"]`` (set from a source's ``config.safe_prune``, see
``src/semantic/transports.py``) opts a source into the full-wipe guard: a
run that produced NO valid documents at all, while rows for this scope
already exist, prunes nothing — neither the stored documents here nor, via
``project_document(safe_prune=...)``, their flat projection. An upstream
that answers with nothing usable is indistinguishable from one whose content
was genuinely deleted, and only the sources whose upstream can do the former
(the migrated Keboola Metastore sync) ask for the guard. Off by default: for
a git or upload source, emptying a model IS the delete signal.
"""

from __future__ import annotations

import functools
import hashlib
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from src.repositories import resource_grants_repo, semantic_model_repo
from src.semantic.document_validation import TRANSLATOR_VERSION, validate_document
from src.semantic.projection import (
    ProjectionReport,
    _agnes_payload,
    dropped_models,
    model_keys,
    models_outside,
    project_document,
    prune_dropped_tables,
)
from src.semantic.projection import prune_model as prune_projected_model
from src.semantic.prune_notice import notify_prune_skipped, resolve_prune_skipped
from src.semantic.scope_projection import effective_scope_documents, orphan_pruned

logger = logging.getLogger(__name__)

MODEL_PAGE_PREFIX = "/semantic-layer/"


@functools.cache
def reserved_model_slugs() -> frozenset[str]:
    from app.web.server_routes import router as web_router
    from app.web.spa import SPA_ROUTES

    paths = [*(route.path for route in SPA_ROUTES), *(getattr(route, "path", "") for route in web_router.routes)]
    first_segments = (
        path.removeprefix(MODEL_PAGE_PREFIX).split("/")[0] for path in paths if path.startswith(MODEL_PAGE_PREFIX)
    )
    return frozenset(segment for segment in first_segments if segment and "{" not in segment)


@dataclass
class ImportReport:
    models_written: int = 0
    models_unchanged: int = 0
    models_pruned: list[str] = field(default_factory=list)
    invalid: list[dict] = field(default_factory=list)
    projection: ProjectionReport | None = None
    #: F3: this run carried a document for a DETACHED model and deliberately
    #: held it back, so the merged projection is a knowingly incomplete
    #: picture of this (source, source_ref). Reported, not just used locally,
    #: because every caller that gates on "did this pass rewrite everything it
    #: owns?" — `partial` here, the legacy-row purge in
    #: `src/semantic/legacy_migration.py` — has to ask the same question, and
    #: `invalid` alone answers only half of it.
    detached_excluded: bool = False
    prune_skipped: str | None = None
    models_skipped: list[str] = field(default_factory=list)
    models_detached: int = 0


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _model_name(parsed: dict[str, Any] | None) -> str | None:
    """The document's own identity: its first ``semantic_model`` entry's
    ``name``. A document that is schema-valid but declares no models at all
    has nothing to key storage on, so it is treated the same as a
    YAML-invalid document — there is no slug to protect in ``keep_slugs``
    either way."""
    if not parsed:
        return None
    models = parsed.get("semantic_model") or []
    if not models:
        return None
    return models[0].get("name") or None


def _model_description(parsed: dict[str, Any] | None) -> str | None:
    """The document's own first ``semantic_model`` entry's ``description``,
    projected onto the stored row's ``description`` column (#1955) so a
    freshly-synced model is never blank at the source — mirrors
    :func:`_model_name`. The Library row (``app/web/router.py``) also falls
    back to the document's description at render time for rows synced
    before this projection existed, or by a sync path that doesn't call it;
    this is the write-time half, for rows created from here on."""
    if not parsed:
        return None
    models = parsed.get("semantic_model") or []
    if not models:
        return None
    return models[0].get("description") or None


def _upstream_id(parsed: dict[str, Any] | None) -> str | None:
    models = (parsed or {}).get("semantic_model") or []
    if not models:
        return None
    raw = _agnes_payload(models[0]).get("metastore_id")
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def _stable_suffix(parsed: dict[str, Any] | None, content_hash: str) -> str:
    """The suffix that tells two same-named models apart, stably across runs.

    Prefers the model's own upstream identifier — the same
    ``custom_extensions[AGNES].metastore_id`` the projection keys its row ids
    on, so the stored document and its projection stay in agreement. A
    hand-authored document has no such id (``_model_key`` then falls back to
    the name, which is the very thing that collided), so the document's own
    content hash stands in: stable for as long as the content is, which is
    what keeps the next sync a no-op instead of a prune-and-recreate.
    """
    return _upstream_id(parsed) or content_hash[:12]


def _same_name_family(slug: str, name: str, upstream: str) -> bool:
    own = f"{name}-{upstream}"
    return slug == name or slug == own or slug.startswith(f"{own}-")


def _held_by_name(slug: str, name: str, upstream: str, reserved: frozenset[str], stored_name: str | None) -> bool:
    if _same_name_family(slug, name, upstream):
        return True
    return name in reserved and stored_name == name and slug.startswith(f"{name}-")


def allocate_model_slugs(
    candidates: list[tuple[str, dict[str, Any] | None, str]],
    existing_rows: list[dict[str, Any]],
) -> list[str]:
    slug_by_upstream_id: dict[str, str] = {}
    detached_holder: dict[str, str] = {}
    for row in existing_rows:
        upstream = _upstream_id(row.get("document_json"))
        if upstream is not None:
            slug_by_upstream_id.setdefault(upstream, row["slug"])
            if row.get("sync_mode") == "detached":
                detached_holder.setdefault(row["slug"], upstream)

    reserved = reserved_model_slugs()
    name_by_slug = {row["slug"]: _model_name(row.get("document_json")) for row in existing_rows}
    slugs: list[str | None] = [None] * len(candidates)
    claimed: set[str] = set()
    for index, (name, parsed, _content_hash) in enumerate(candidates):
        upstream = _upstream_id(parsed)
        held = slug_by_upstream_id.get(upstream) if upstream is not None else None
        if (
            held is not None
            and held not in claimed
            and _held_by_name(held, name, upstream, reserved, name_by_slug.get(held))
        ):
            slugs[index] = held
            claimed.add(held)

    _keep_reserved_replacement_slugs(
        candidates, existing_rows, reserved, slugs, claimed, frozenset(slug_by_upstream_id)
    )

    for index, (name, parsed, content_hash) in enumerate(candidates):
        if slugs[index] is None:
            upstream = _upstream_id(parsed)
            blocked = frozenset(slug for slug, holder in detached_holder.items() if holder != upstream)
            slugs[index] = _disambiguated_slug(name, parsed, content_hash, claimed, blocked, reserved)
            claimed.add(slugs[index])
    return [slug for slug in slugs if slug is not None]


def _keep_reserved_replacement_slugs(
    candidates: list[tuple[str, dict[str, Any] | None, str]],
    existing_rows: list[dict[str, Any]],
    reserved: frozenset[str],
    slugs: list[str | None],
    claimed: set[str],
    known_upstreams: frozenset[str],
) -> None:
    for name in reserved:
        pending = [
            index
            for index, (candidate, parsed, _hash) in enumerate(candidates)
            if slugs[index] is None and candidate == name and _upstream_id(parsed) not in known_upstreams
        ]
        stored = [
            row
            for row in existing_rows
            if row["slug"] not in claimed
            and (row["slug"] == name or row["slug"].startswith(f"{name}-"))
            and _upstream_id(row.get("document_json")) is None
            and _model_name(row.get("document_json")) == name
        ]
        for index in list(pending):
            match = next((row for row in stored if row.get("content_hash") == candidates[index][2]), None)
            if match is not None:
                slugs[index] = match["slug"]
                claimed.add(match["slug"])
                stored.remove(match)
                pending.remove(index)
        legacy = next((row for row in stored if row["slug"] == name), None)
        if legacy is not None and pending:
            slugs[pending[0]] = legacy["slug"]
            claimed.add(legacy["slug"])
            stored.remove(legacy)
            pending.pop(0)
        if len(pending) == 1 and len(stored) == 1:
            slugs[pending[0]] = stored[0]["slug"]
            claimed.add(stored[0]["slug"])


def stored_upstream_ids(rows: Iterable[dict[str, Any]]) -> frozenset[str]:
    return upstream_ids(row.get("document_json") for row in rows)


def upstream_ids(documents: Iterable[dict[str, Any] | None]) -> frozenset[str]:
    return frozenset(upstream for parsed in documents if (upstream := _upstream_id(parsed)) is not None)


def _is_another_model(
    held_by: str | None,
    incoming: str | None,
    stored_upstreams: frozenset[str],
    incoming_upstreams: frozenset[str],
) -> bool:
    if held_by == incoming:
        return False
    if held_by is None:
        return incoming in stored_upstreams
    if incoming is None:
        return held_by in incoming_upstreams
    return True


def release_repurposed_access(
    existing: dict[str, Any] | None,
    parsed: dict[str, Any] | None,
    model_id: str,
    stored_upstreams: frozenset[str],
    incoming_upstreams: frozenset[str],
) -> None:
    if existing is None:
        return
    held_by = _upstream_id(existing.get("document_json"))
    incoming = _upstream_id(parsed)
    if not _is_another_model(held_by, incoming, stored_upstreams, incoming_upstreams):
        return
    repo = semantic_model_repo()
    resource_grants_repo().delete_by_resource("semantic_model", model_id)
    for package_id in repo.list_packages_for_model(model_id):
        repo.unlink_package(package_id, model_id)
    logger.warning(
        "Semantic import: %r now belongs to a different upstream model than the one it was stored for; "
        "its grants and package links were cleared.",
        model_id,
    )


def _disambiguated_slug(
    slug: str,
    parsed: dict[str, Any] | None,
    content_hash: str,
    seen_slugs: set[str],
    detached_slugs: frozenset[str] = frozenset(),
    reserved: frozenset[str] = frozenset(),
) -> str:
    """``slug`` itself the first time it appears in a batch, ``slug-<stable
    id>`` after that.

    A model NAME is not unique upstream and the slug is this table's storage
    key, so two documents declaring one name would collapse onto a single row
    — the later silently overwriting the earlier. The alternative tried first
    (report the second as ``invalid``) traded that for a different silent
    loss: the document was never stored, the run was permanently ``partial``
    (narrowing every prune after it), and a previously-stored ``slug-<id>``
    row was deleted by ``delete_missing``. The connector composer this
    pipeline replaced disambiguated instead, under exactly this scheme.
    """
    taken = seen_slugs | detached_slugs | reserved
    if slug not in taken:
        return slug
    candidate = f"{slug}-{_stable_suffix(parsed, content_hash)}"
    suffix = 2
    while candidate in taken:
        candidate = f"{slug}-{_stable_suffix(parsed, content_hash)}-{suffix}"
        suffix += 1
    if slug in reserved:
        logger.warning(
            "Semantic import: the model name %r is reserved because %s%s is a fixed page; storing it as %r.",
            slug,
            MODEL_PAGE_PREFIX,
            slug,
            candidate,
        )
    elif slug in seen_slugs:
        logger.warning(
            "Semantic import: two documents declare the model name %r; storing the later one as %r so neither is lost.",
            slug,
            candidate,
        )
    else:
        logger.warning(
            "Semantic import: %r belongs to a detached model that is not this document's; storing it as %r.",
            slug,
            candidate,
        )
    return candidate


def prune_orphan_model_grants(source: str, source_ref: str | None) -> None:
    prefix = "/".join([source, source_ref or "_", ""])
    repo = semantic_model_repo()
    grants = resource_grants_repo()
    granted = {
        g["resource_id"] for g in grants.list_all(resource_type="semantic_model") if g["resource_id"].startswith(prefix)
    }
    for model_id in granted:
        if repo.get(model_id) is None:
            grants.delete_by_resource("semantic_model", model_id)


def stamp_translator_version(model_id: str) -> None:
    semantic_model_repo().stamp_translator_version(model_id, TRANSLATOR_VERSION)


def retranslate_stale() -> int:
    repo = semantic_model_repo()
    rewritten = 0
    for row in repo.list_stale_translator(TRANSLATOR_VERSION):
        try:
            if _retranslate_row(repo, row):
                rewritten += 1
        except Exception:
            logger.exception(
                "Semantic retranslate: model %s could not be re-read; it keeps its stored form.", row["id"]
            )
    return rewritten


def _retranslate_row(repo: Any, row: dict[str, Any]) -> bool:
    if row.get("sync_mode") == "detached":
        return False
    result = validate_document(row["document"], accept_all_versions=True)
    if not result.ok or result.parsed is None:
        logger.warning("Semantic retranslate: model %s no longer validates; it keeps its stored form.", row["id"])
        return False
    current = repo.get(row["id"])
    if current is None or current.get("content_hash") != row["content_hash"] or current.get("sync_mode") == "detached":
        return False
    repo.update_document(
        row["id"],
        name=row["name"],
        description=_model_description(result.parsed),
        document=row["document"],
        document_json=result.parsed,
        spec_version=result.spec_version,
        content_hash=row["content_hash"],
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(UTC),
    )
    projected = effective_scope_documents([(row["id"], result.parsed)], reconcile=False)
    merged = {"semantic_model": [m for doc in projected for m in (doc.get("semantic_model") or [])]}
    project_document(merged, source=row["source"], source_ref=row.get("source_ref"), partial=True)
    stamp_translator_version(row["id"])
    return True


def import_documents(source: dict, documents: list[str]) -> ImportReport:
    report = ImportReport()
    repo = semantic_model_repo()
    src_name = source["source"]
    src_ref = source.get("source_ref")
    safe_prune = bool(source.get("safe_prune"))
    report.models_skipped = sorted(name for name in source.get("models_skipped") or [] if name)
    filtered_out = bool(source.get("models_skipped"))
    filter_changed = filtered_out or bool(source.get("filter_changed"))
    projection_safe_prune = safe_prune and not source.get("definitions_filtered")

    # One scoped read for the whole batch rather than a per-document lookup:
    # `semantic_model_repo().get_by_slug` is not scoped by source, so two
    # sources publishing the same slug could otherwise shadow each other's
    # content-hash comparison.
    existing_rows = repo.list_all(source=src_name, source_ref=src_ref)
    if src_ref is None:
        # `list_all(source_ref=None)` means "unfiltered", but
        # `delete_missing(source_ref=None)` means "the NULL origin" — the two
        # Nones are deliberately different. Without this narrowing the read
        # would span every ref of this source while the prune touched only the
        # NULL one, so a document identical to one owned by ANOTHER ref would
        # be called unchanged and never written to the origin being imported.
        existing_rows = [m for m in existing_rows if not m.get("source_ref")]
    existing_by_slug = {m["slug"]: m for m in existing_rows}
    holds_detached = any(m.get("sync_mode") == "detached" for m in existing_rows)
    detached_keys = {
        key
        for m in existing_rows
        if m.get("sync_mode") == "detached" and isinstance(m.get("document_json"), dict)
        for key in model_keys(m["document_json"])
    }
    replaced: list[tuple[dict, dict]] = []

    keep_slugs: list[str] = []
    valid_documents: list[dict[str, Any]] = []
    valid_model_ids: list[str] = []

    validated = [(text, validate_document(text), _content_hash(text)) for text in documents]
    named = [
        (index, name)
        for index, (_text, result, _hash) in enumerate(validated)
        if result.ok and (name := _model_name(result.parsed)) is not None
    ]
    stored_upstreams = stored_upstream_ids(existing_rows)
    incoming_upstreams = upstream_ids(validated[index][1].parsed for index, _name in named)
    allocated = dict(
        zip(
            (index for index, _name in named),
            allocate_model_slugs(
                [(name, validated[index][1].parsed, validated[index][2]) for index, name in named],
                existing_rows,
            ),
        )
    )

    for index, (text, result, content_hash) in enumerate(validated):
        slug = allocated.get(index)

        if slug is not None:
            slug_key = slug
            name = slug
            status = "valid"
            errors: list[str] | None = None
            document_json: dict[str, Any] | None = result.parsed
            keep_slugs.append(slug_key)
        else:
            slug_key = content_hash
            name = slug_key
            status = "invalid"
            errors = list(result.errors) if result.errors else ["Document declares no semantic_model entries"]
            document_json = None
            report.invalid.append({"content_hash": content_hash, "errors": errors})

        existing = existing_by_slug.get(slug_key)
        if existing is not None and existing.get("sync_mode") == "detached":
            # F3: a detached row is never overwritten by sync — the admin's
            # local edit stays authoritative. Park the latest hash seen from
            # the source (cheap no-op write once it stops changing) so the
            # "source changed since you detached" indicator and re-attach
            # preview can read it without a live fetch.
            #
            # The source's version is also kept OUT of `valid_documents`, so
            # the end-of-batch `project_document` never re-projects it. Both
            # sides write the flat tables (`metric_definitions`,
            # `glossary_terms`, `column_metadata`) under ids scoped to
            # (source, source_ref) — which a detached row deliberately keeps —
            # so leaving it in the batch would silently overwrite the admin's
            # locally-edited projection with the source's content on EVERY
            # sync, while the stored document kept the edit. The admin's edit
            # path (`apply_manual_model` / `update_semantic_model`, both via
            # `_project`) owns this model's projection from detach onward.
            if content_hash != existing.get("source_content_hash"):
                repo.update_source_content_hash(existing["id"], content_hash)
            if status == "valid":
                report.models_detached += 1
                report.detached_excluded = True
            continue

        if status == "valid":
            valid_documents.append(document_json)  # type: ignore[arg-type]
            valid_model_ids.append("/".join([src_name, src_ref or "_", slug_key]))

        if (
            existing is not None
            and existing.get("content_hash") == content_hash
            and existing.get("translator_version", TRANSLATOR_VERSION) >= TRANSLATOR_VERSION
        ):
            if status == "valid":
                report.models_unchanged += 1
            continue

        model_id = "/".join([src_name, src_ref or "_", slug_key])
        release_repurposed_access(existing, document_json, model_id, stored_upstreams, incoming_upstreams)
        repo.upsert(
            id=model_id,
            slug=slug_key,
            name=name,
            description=_model_description(document_json),
            document=text,
            document_json=document_json,
            spec_version=result.spec_version,
            content_hash=content_hash,
            source=src_name,
            source_ref=src_ref,
            status=status,
            validation_errors=errors,
            validated_at=datetime.now(UTC),
        )
        stamp_translator_version(model_id)
        if status == "valid":
            report.models_written += 1
            if existing is not None and isinstance(existing.get("document_json"), dict):
                replaced.append((existing["document_json"], document_json))  # type: ignore[arg-type]

    # F3: a detached row's slug not in `keep_slugs` means the source stopped
    # sending it this run — track that as "missing", never delete it
    # (`delete_missing` already excludes detached rows on its own). A slug
    # that comes back after being missing gets the marker cleared.
    for existing in existing_rows:
        if existing.get("sync_mode") != "detached":
            continue
        if _model_name(existing.get("document_json")) in report.models_skipped:
            continue
        if existing["slug"] in keep_slugs:
            if existing.get("source_missing_since") is not None:
                repo.clear_source_missing(existing["id"])
        else:
            repo.mark_source_missing(existing["id"])

    if report.invalid:
        report.prune_skipped = f"{len(report.invalid)} document(s) failed validation."
        logger.warning(
            "Semantic import (%s/%s): %d document(s) failed validation this run; "
            "skipping the prune so the stored models keep their rows, package links and grants.",
            src_name,
            src_ref,
            len(report.invalid),
        )
    elif safe_prune and not keep_slugs and existing_rows and not filtered_out:
        report.prune_skipped = "The source returned no valid documents."
        # Full-wipe guard, the document-level twin of ``project_document``'s
        # own (see the module docstring): this run carried no valid document
        # at all while rows for this scope exist. Deleting them here would
        # also strand their projection — with nothing to project, the
        # projection pass below never runs and never prunes.
        logger.warning(
            "Semantic import (%s/%s): no valid documents this run while %d stored model(s) exist; "
            "skipping the prune to avoid a full wipe. Existing models retained.",
            src_name,
            src_ref,
            len(existing_rows),
        )
    else:
        dropped = [
            m["document_json"]
            for m in existing_rows
            if m.get("sync_mode") != "detached"
            and m["slug"] not in keep_slugs
            and isinstance(m.get("document_json"), dict)
        ]
        report.models_pruned = repo.delete_missing(source=src_name, source_ref=src_ref, keep_slugs=keep_slugs)
        prune_orphan_model_grants(src_name, src_ref)
        if filter_changed or holds_detached:
            for document in dropped:
                owned = models_outside(document, detached_keys)
                if owned:
                    prune_projected_model({"semantic_model": owned}, source=src_name, source_ref=src_ref)
        if filter_changed:
            for previous, current in replaced:
                gone = models_outside({"semantic_model": dropped_models(previous, current)}, detached_keys)
                if gone:
                    prune_projected_model({"semantic_model": gone}, source=src_name, source_ref=src_ref)
                prune_dropped_tables(previous, current, source=src_name, source_ref=src_ref)

    if report.prune_skipped:
        notify_prune_skipped(src_name, src_ref, reason=report.prune_skipped, name=source.get("name"))

    if not report.invalid:
        orphan_pruned(src_name, src_ref)

    if valid_documents:
        projected = effective_scope_documents(list(zip(valid_model_ids, valid_documents)), reconcile=True)
        merged = {
            "semantic_model": models_outside(
                {"semantic_model": [m for doc in projected for m in (doc.get("semantic_model") or [])]},
                detached_keys,
            )
        }
        report.projection = project_document(
            merged,
            source=src_name,
            source_ref=src_ref,
            # `partial` when a document failed validation OR when a detached
            # model was held back (F3): either way the merged list is an
            # incomplete picture of this (source, source_ref), and a
            # full-scope prune would delete the absent model's own rows —
            # for a detached model, precisely the locally-edited projection
            # this sync just took care not to overwrite.
            partial=bool(report.invalid) or report.detached_excluded or holds_detached,
            safe_prune=projection_safe_prune,
        )

    if not report.prune_skipped:
        resolve_prune_skipped(src_name, src_ref)

    return report
