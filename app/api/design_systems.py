"""Design systems — main-origin REST API (spec §12, §13).

**Postgres-only** (A3 PG-first ratchet, same posture as
``app/api/artifacts.py``): every route resolves ``design_systems_repo()``
through :func:`_repo` first, so a DuckDB-backed instance answers the typed
``501`` before touching anything else; the object store (needed once a
bundle version is uploaded) is resolved lazily and its absence turns into a
clean ``503``, never an unhandled 500.

Gate: ``get_current_user`` for every route, with an owner-or-Admin check
INSIDE the handler for every mutation — the catalogue itself is readable by
any signed-in user (spec §12: "catalogue readable by every signed-in user"),
so 404 is reserved for a row that genuinely does not exist, and a
non-owner's mutation attempt answers 403 (existence is not a secret here,
unlike an artifact). Every mutation needs a PERSON: a restricted principal
(agent, co-session or data-app viewer credential) answers ``403
principal_not_supported`` — a design system has no grant a principal's
intersection could carry, so acting as its person would be that person's
full authority (review #4). Handlers are plain ``def`` so the database and
object-store I/O runs in the thread pool (review #9).
"""

from __future__ import annotations

import functools
import json
import logging
import unicodedata
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import exc as sa_exc

from app.api.artifacts_models import (
    DesignSystemCreated,
    DesignSystemDetail,
    DesignSystemExampleOut,
    DesignSystemExamplesResponse,
    DesignSystemOut,
    DesignSystemResolved,
    DesignSystemsListResponse,
    DesignSystemVersionCreated,
)
from app.artifacts.access import human_id, require_artifacts_enabled, require_person
from app.auth.access import is_user_admin, require_admin
from app.auth.dependencies import get_current_user
from app.resource_types import ResourceType
from src.artifacts.designs import BundleError, DesignLimits, validate_bundle
from src.audit_helpers import log_safe
from src.repositories import resource_grants_repo

router = APIRouter(
    prefix="/api/design-systems", tags=["design-systems"], dependencies=[Depends(require_artifacts_enabled)]
)

#: The starter bundles shipped with the source tree — one JSON file per
#: design system, ``{slug, name, description, note, bundle}``, where
#: ``bundle`` is exactly what ``POST /api/design-systems/{ref}/versions``
#: takes. They are documentation AND the payload of the admin bootstrap
#: below, which is why ``.dockerignore`` un-ignores this one directory out
#: of ``docs/``.
EXAMPLE_DESIGN_SYSTEMS_DIR = Path(__file__).resolve().parents[2] / "docs" / "examples" / "design-systems"


def load_example_design_systems() -> list[dict[str, Any]]:
    """Read the shipped starter bundles, slug-ordered and deterministic.

    Returns ``[]`` when the directory is absent rather than raising — the
    endpoint turns that into a typed ``503``, and the guard test asserts the
    directory IS there, so a build that drops it fails loudly in CI instead
    of quietly at an operator's first click.
    """
    if not EXAMPLE_DESIGN_SYSTEMS_DIR.is_dir():
        return []
    examples: list[dict[str, Any]] = []
    for path in sorted(EXAMPLE_DESIGN_SYSTEMS_DIR.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        examples.append(
            {
                "slug": doc["slug"],
                "name": doc["name"],
                "description": doc.get("description"),
                "bundle": doc["bundle"],
            }
        )
    return examples


def _repo() -> Any:
    """The PG-only repo, resolved AS A DEPENDENCY — see module docstring."""
    from src.repositories import design_systems_repo

    return design_systems_repo()


def _store_or_503() -> Any:
    from src.artifacts.store import ArtifactsStoreUnavailable, artifacts_object_store

    try:
        return artifacts_object_store()
    except ArtifactsStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": "storage_unavailable", "message": str(exc)}) from exc


def _limits() -> DesignLimits:
    from app.instance_config import artifacts_limits

    return DesignLimits.from_config(artifacts_limits()["design_systems"])


log = logging.getLogger(__name__)


APP_FONTS_HREF = "/static/artifacts/fonts/fonts.css"


@functools.lru_cache(maxsize=512)
def _bundle_preview(store: Any, bundle_key: str) -> tuple[dict[str, Any], tuple[str, ...]]:
    from src.artifacts.designkit import role_values
    from src.artifacts.tokens import validate_document

    raw = store.get_bytes(bundle_key)
    if raw is None:
        raise LookupError(bundle_key)
    bundle = json.loads(raw.decode("utf-8"))
    modes = bundle.get("modes") or {}
    base, _dark, _warnings = validate_document(
        bundle.get("tokens") or {}, modes.get("dark"), limits=_limits().token_limits()
    )
    hrefs = tuple(item["href"] for item in bundle.get("fonts") or [] if isinstance(item.get("href"), str))
    return role_values(bundle, base), hrefs


def _app_font_links(hrefs: tuple[str, ...]) -> list[str]:
    from src.artifacts.designs import BUNDLED_FONTS_HREF

    return [APP_FONTS_HREF] if BUNDLED_FONTS_HREF in hrefs else []


def head_preview(meta: dict, repo: Any = None) -> dict[str, Any] | None:
    head = meta.get("head_version")
    if head is None:
        return None
    try:
        version = (repo or _repo()).get_version(meta["id"], int(head))
        if not version:
            return None
        from src.artifacts.store import artifacts_object_store

        swatches, hrefs = _bundle_preview(artifacts_object_store(), version["bundle_key"])
        return {"swatches": dict(swatches), "font_links": _app_font_links(hrefs)}
    except Exception:
        log.debug("design-system swatches unavailable for %s", meta.get("id"), exc_info=True)
        return None


def _bundle_error(exc: BundleError) -> HTTPException:
    code = (
        "component_executable"
        if any(f.get("code") == "component_executable" for f in exc.findings)
        else "invalid_bundle"
    )
    return HTTPException(status_code=422, detail={"error": code, "message": str(exc), "findings": exc.findings})


def _get_or_404(repo: Any, ref: str) -> dict:
    row = repo.get(ref)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "design_system_not_found"})
    return row


def _require_owner(user: Any, row: dict) -> None:
    """Owner or Admin, as a person. A restricted principal (``AgentPrincipal``
    or any other ``PRINCIPAL_TYPES`` member) is refused outright: acting as
    the human it is scoped to — even only for OWNERSHIP — handed an agent
    with an empty scope that human's whole design-system authority
    (review #4); inheriting their Admin god-mode was review B-1."""
    uid = require_person(user)
    is_admin = is_user_admin(uid)
    if row["owner_user_id"] != uid and not is_admin:
        raise HTTPException(status_code=403, detail={"error": "insufficient_level", "message": "owner or Admin only"})


def _visible_name(name: str | None) -> str | None:
    if name is None:
        return None
    name = name.strip()
    if all(ch.isspace() or unicodedata.category(ch) == "Cf" for ch in name):
        raise ValueError("a design system needs a name with at least one visible character")
    return name


class DesignSystemCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    name: str = Field(max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    bundle: dict | None = None

    _name_visible = field_validator("name")(_visible_name)


class DesignSystemUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)

    _name_visible = field_validator("name")(_visible_name)


class BundleSubmit(BaseModel):
    bundle: dict


class ForkRequest(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    name: str = Field(max_length=200)
    description: str | None = Field(default=None, max_length=2000)

    _name_visible = field_validator("name")(_visible_name)


@functools.cache
def _fixed_route_segments() -> frozenset[str]:
    first_segments = (route.path.removeprefix(router.prefix).strip("/").split("/")[0] for route in router.routes)
    return frozenset(segment for segment in first_segments if segment and "{" not in segment)


def _refuse_reserved_slug(slug: str) -> None:
    if slug in _fixed_route_segments():
        raise HTTPException(
            status_code=422,
            detail={
                "error": "slug_reserved",
                "message": f"slug '{slug}' is reserved because /api/design-systems/{slug} is a fixed route",
            },
        )


def _enqueue_deletions(repo: Any, keys: list[str]) -> None:
    """Queue bundle keys on the SAME durable outbox artifacts use.

    ``artifact_blob_deletions.artifact_id`` is nullable precisely for
    this: a design-system bundle is a different owning table, but the same
    object store and the same worker drain it (spec §18), so there is no
    reason for a second outbox.
    """
    if not keys:
        return
    from src.repositories import artifacts_repo

    with repo.engine.begin() as conn:
        artifacts_repo().enqueue_blob_deletions(conn, None, keys)


def _enrich_rows(rows: list[dict], repo: Any = None) -> list[dict]:
    from app.instance_config import artifacts_config, artifacts_origin
    from src.repositories import users_repo

    cfg = artifacts_config()
    owners = users_repo().get_info_by_ids(list({row["owner_user_id"] for row in rows}))
    for row in rows:
        owner = owners.get(row["owner_user_id"]) or {}
        row["owner_email"] = owner.get("email") or row["owner_user_id"]
        row["owner_name"] = owner.get("name") or None
        row["guide_url"] = (
            f"{artifacts_origin(cfg['host'])}/ds/{row['slug']}" if cfg.get("host") and row.get("head_version") else None
        )
        preview = head_preview(row, repo)
        if preview and preview["swatches"]:
            row["swatches"] = preview["swatches"]
            row["font_links"] = preview["font_links"]
    return rows


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def search_rows(rows: list[dict], q: str) -> list[dict]:
    terms = _fold(q).split()
    return [
        row for row in rows if all(term in _fold(f"{row.get('name') or ''} {row.get('slug') or ''}") for term in terms)
    ]


@router.get("", response_model=DesignSystemsListResponse, response_model_exclude_unset=True)
def list_design_systems(
    owner: str | None = None,
    q: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    order: Literal["updated", "id"] = "updated",
    after: str | None = Query(None, max_length=200),
    user: Any = Depends(get_current_user),
    repo: Any = Depends(_repo),
) -> dict:
    from app.instance_config import artifacts_config

    if after is not None and order != "id":
        raise HTTPException(status_code=422, detail={"error": "invalid_request", "message": "after needs order=id"})
    owner_id = human_id(user) if owner == "me" else None
    if _fold(q or "").split():
        found = search_rows(repo.list_all(owner_user_id=owner_id), q or "")
        if order == "id":
            found = sorted((row for row in found if row["id"] > (after or "")), key=lambda row: row["id"])
        found = found[:limit]
    elif order == "id":
        found = repo.list_by_id(owner_user_id=owner_id, after=after, limit=limit)
    else:
        found = repo.list(owner_user_id=owner_id, limit=limit)
    return {
        "data": _enrich_rows(found, repo),
        "reader_host_configured": bool(artifacts_config().get("host")),
    }


def _require_web_editor() -> None:
    from app.switches import switch_value

    if not switch_value("artifact_web_editor"):
        raise HTTPException(status_code=404, detail={"error": "not_found"})


@router.get(
    "/resolve",
    response_model=DesignSystemResolved,
    response_model_exclude_unset=True,
    dependencies=[Depends(_require_web_editor)],
)
def resolve_design_system(ref: str, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)) -> dict:
    from src.artifacts.errors import DesignSystemInvalid
    from src.artifacts.page_design import load_page_design

    try:
        design = load_page_design(ref.strip(), repo, _store_or_503())
    except DesignSystemInvalid as exc:
        raise HTTPException(status_code=404, detail={"error": exc.code, "message": exc.message}) from exc
    ds_id, _, number = design.ref.partition("@")
    meta = repo.get(ds_id) or {}
    return {
        "ref": design.ref,
        "name": design.name,
        "version": int(number),
        "head_version": meta.get("head_version"),
        "page_fonts": design.fonts,
    }


@router.post("", status_code=201, response_model=DesignSystemCreated, response_model_exclude_unset=True)
def create_design_system(
    body: DesignSystemCreate, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)
) -> dict:
    uid = require_person(user)
    _refuse_reserved_slug(body.slug)
    limits = _limits()
    if repo.count_for_owner(uid) >= limits.max_per_owner:
        raise HTTPException(
            status_code=429,
            detail={"error": "quota_exceeded", "message": f"you already own {limits.max_per_owner} design systems"},
        )
    bundle = None
    warnings = []
    store = None
    if body.bundle is not None:
        try:
            bundle, warnings = validate_bundle(body.bundle, limits=limits)
        except BundleError as exc:
            raise _bundle_error(exc) from exc
        store = _store_or_503()
    try:
        ds = repo.create(slug=body.slug, name=body.name, description=body.description, owner_user_id=uid)
    except sa_exc.IntegrityError:
        raise HTTPException(
            status_code=409, detail={"error": "slug_taken", "message": f"slug '{body.slug}' is already in use"}
        ) from None
    if bundle is not None:
        version = _add_first_version(repo, store, ds["id"], _bundle_payload(bundle), uid)
        ds = {**repo.get(ds["id"]), "version": {**version, "warnings": warnings}}
        log_safe(
            user_id=uid,
            action="design_system.version",
            resource=ds["id"],
            params={"number": version["number"], "warnings": len(warnings)},
        )
    log_safe(user_id=uid, action="design_system.create", resource=ds["id"], params={"slug": ds["slug"]})
    return ds


@router.get("/{ref}", response_model=DesignSystemDetail, response_model_exclude_unset=True)
def get_design_system(ref: str, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)) -> dict:
    ds = _enrich_rows([_get_or_404(repo, ref)], repo)[0]
    return {
        **ds,
        "versions": [
            {k: v[k] for k in ("number", "bundle_bytes", "author_user_id", "created_at")}
            for v in repo.list_versions(ds["id"])
        ],
    }


@router.put("/{ref}", response_model=DesignSystemOut, response_model_exclude_unset=True)
def update_design_system(
    ref: str, body: DesignSystemUpdate, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)
) -> dict:
    ds = _get_or_404(repo, ref)
    _require_owner(user, ds)
    updated = repo.update_meta(ds["id"], name=body.name, description=body.description)
    log_safe(user_id=human_id(user), action="design_system.update", resource=ds["id"], params={})
    return updated


@router.delete("/{ref}", status_code=204)
def delete_design_system(ref: str, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)) -> None:
    ds = _get_or_404(repo, ref)
    _require_owner(user, ds)
    keys = repo.delete(ds["id"])
    _enqueue_deletions(repo, keys)
    grants = resource_grants_repo()
    for resource_id in {ds["id"], ds["slug"]}:
        grants.delete_by_resource(ResourceType.DESIGN_SYSTEM.value, resource_id)
    log_safe(user_id=human_id(user), action="design_system.delete", resource=ds["id"], params={"slug": ds["slug"]})


@router.post(
    "/{ref}/versions", status_code=201, response_model=DesignSystemVersionCreated, response_model_exclude_unset=True
)
def submit_bundle_version(
    ref: str, body: BundleSubmit, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)
) -> dict:
    ds = _get_or_404(repo, ref)
    _require_owner(user, ds)
    limits = _limits()
    if len(repo.list_versions(ds["id"])) >= limits.max_versions:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "retention_full",
                "message": f"this design system already has {limits.max_versions} versions",
            },
        )
    try:
        bundle, warnings = validate_bundle(body.bundle, limits=limits)
    except BundleError as exc:
        raise _bundle_error(exc) from exc
    version = _add_bundle_version(repo, _store_or_503(), ds["id"], _bundle_payload(bundle), human_id(user))
    log_safe(
        user_id=human_id(user),
        action="design_system.version",
        resource=ds["id"],
        params={"number": version["number"], "warnings": len(warnings)},
    )
    return {**version, "warnings": warnings}


@router.post("/{ref}/fork", status_code=201, response_model=DesignSystemOut, response_model_exclude_unset=True)
def fork_design_system(
    ref: str, body: ForkRequest, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)
) -> dict:
    uid = require_person(user)
    _refuse_reserved_slug(body.slug)
    source = _get_or_404(repo, ref)
    if source.get("head_version") is None:
        raise HTTPException(
            status_code=409,
            detail={"error": "invalid_state", "message": "the source design system has no version to fork"},
        )
    limits = _limits()
    if repo.count_for_owner(uid) >= limits.max_per_owner:
        raise HTTPException(
            status_code=429,
            detail={"error": "quota_exceeded", "message": f"you already own {limits.max_per_owner} design systems"},
        )
    store = _store_or_503()
    head = repo.get_version(source["id"], source["head_version"])
    payload = store.get_bytes(head["bundle_key"]) or b"{}"
    try:
        fork = repo.create(
            slug=body.slug,
            name=body.name,
            description=body.description,
            owner_user_id=uid,
            forked_from={"slug": source["slug"], "version": source["head_version"]},
        )
    except sa_exc.IntegrityError:
        raise HTTPException(
            status_code=409, detail={"error": "slug_taken", "message": f"slug '{body.slug}' is already in use"}
        ) from None
    _add_first_version(repo, store, fork["id"], payload, uid)
    log_safe(
        user_id=uid,
        action="design_system.fork",
        resource=fork["id"],
        params={"forked_from": json.dumps(fork["forked_from"])},
    )
    return repo.get(fork["id"])


@router.delete("/{ref}/versions/{number}", status_code=204)
def delete_bundle_version(
    ref: str, number: int, user: Any = Depends(get_current_user), repo: Any = Depends(_repo)
) -> None:
    ds = _get_or_404(repo, ref)
    _require_owner(user, ds)
    try:
        row = repo.delete_version(ds["id"], number)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error": "version_not_found"}) from exc
    _enqueue_deletions(repo, [row["bundle_key"]] if row.get("bundle_key") else [])
    log_safe(user_id=human_id(user), action="design_system.delete", resource=ds["id"], params={"number": number})


# ---------------------------------------------------------------------------
# Admin bootstrap — the starter design systems shipped with the source tree
# ---------------------------------------------------------------------------
# A separate router because the path lives under `/api/admin/...` (the prefix
# an operator surface wears here, cf. `app/api/artifacts_admin.py`), not
# under the catalogue's own `/api/design-systems`.
admin_router = APIRouter(
    prefix="/api/admin/design-systems",
    tags=["design-systems"],
    dependencies=[Depends(require_admin), Depends(require_artifacts_enabled)],
)


class ImportExamplesResponse(BaseModel):
    imported: list[str] = Field(description="Slugs created by this call.")
    skipped: list[str] = Field(description="Slugs that already existed and were left untouched.")
    upgraded: list[str] = Field(
        default_factory=list,
        description="Slugs whose head was an unchanged shipped bundle and got the current one as a new version.",
    )
    conflicts: list[str] = Field(
        default_factory=list,
        description="Slugs that exist but were changed since they shipped (or are someone else's); left untouched.",
    )


SHIPPED_DIGESTS_FILE = Path(__file__).resolve().parents[2] / "src" / "artifacts" / "design_system_shipped_digests.json"


def bundle_digest(bundle: dict) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(bundle, ensure_ascii=False).encode("utf-8")).hexdigest()


def load_shipped_digests() -> dict[str, list[str]]:
    if not SHIPPED_DIGESTS_FILE.is_file():
        return {}
    return json.loads(SHIPPED_DIGESTS_FILE.read_text(encoding="utf-8"))


def _examples_unavailable() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "error": "examples_unavailable",
            "message": f"no starter design systems found at {EXAMPLE_DESIGN_SYSTEMS_DIR}",
        },
    )


@admin_router.get(
    "/examples",
    response_model=DesignSystemExamplesResponse,
    responses={503: {"description": "The image ships no starter design systems."}},
)
def list_example_design_systems(user: Any = Depends(require_admin)) -> DesignSystemExamplesResponse:
    """The starter design systems shipped with the source tree — a
    read-only listing of what ``POST .../import-examples`` would create, so
    a caller can tell which of them are already installed without importing
    anything."""
    examples = load_example_design_systems()
    if not examples:
        raise _examples_unavailable()
    return DesignSystemExamplesResponse(
        data=[
            DesignSystemExampleOut(slug=e["slug"], name=e["name"], description=e.get("description")) for e in examples
        ]
    )


@admin_router.post("/import-examples", response_model=ImportExamplesResponse)
def import_example_design_systems(
    user: Any = Depends(require_admin), repo: Any = Depends(_repo)
) -> ImportExamplesResponse:
    """Create the starter design systems an instance ships with (spec §12).

    Idempotent by slug. A slug whose head already carries the current
    bundle is ``skipped``. A slug whose head is a bundle Agnes shipped
    earlier, unchanged (its digest is in ``design_system_shipped_digests.json``),
    gets the current bundle as a new version and is reported as
    ``upgraded``. Any other existing slug — edited since, or someone's own
    design system under that name — is a ``conflict`` and is never touched.

    Each created row also gets its bundle as version 1, which is what makes
    it usable from the "New artifact" dialog immediately (a design system
    with no version has nothing to render against).
    """
    examples = load_example_design_systems()
    if not examples:
        raise _examples_unavailable()

    uid = human_id(user)
    limits = _limits()
    pending = [e for e in examples if repo.get(e["slug"]) is None]
    store = None
    skipped: list[str] = []
    upgraded: list[str] = []
    conflicts: list[str] = []
    shipped = load_shipped_digests()
    to_upgrade: list[tuple[dict, dict]] = []
    for example in (e for e in examples if e not in pending):
        try:
            bundle, _warnings = validate_bundle(example["bundle"], limits=limits)
        except BundleError as exc:
            raise _bundle_error(exc) from exc
        outcome = _upgrade_outcome(repo, example["slug"], bundle_digest(bundle), shipped)
        if outcome == "upgrade" and len(repo.list_versions(repo.get(example["slug"])["id"])) >= limits.max_versions:
            outcome = "conflict"
        if outcome == "upgrade":
            to_upgrade.append((repo.get(example["slug"]), bundle))
        elif outcome == "conflict":
            conflicts.append(example["slug"])
        else:
            skipped.append(example["slug"])
    if pending and repo.count_for_owner(uid) + len(pending) > limits.max_per_owner:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "quota_exceeded",
                "message": (
                    f"importing {len(pending)} starter design systems would take you past "
                    f"{limits.max_per_owner}, the per-owner limit"
                ),
            },
        )
    if to_upgrade:
        store = _store_or_503()
    for ds, bundle in to_upgrade:
        _add_bundle_version(repo, store, ds["id"], _bundle_payload(bundle), uid)
        log_safe(user_id=uid, action="design_system.version", resource=ds["id"], params={"slug": ds["slug"]})
        upgraded.append(ds["slug"])
    if not pending:
        return ImportExamplesResponse(
            imported=[], skipped=sorted(skipped), upgraded=sorted(upgraded), conflicts=sorted(conflicts)
        )

    store = store or _store_or_503()
    imported: list[str] = []
    for example in pending:
        try:
            bundle, _warnings = validate_bundle(example["bundle"], limits=limits)
        except BundleError as exc:
            raise _bundle_error(exc) from exc
        try:
            ds = repo.create(
                slug=example["slug"],
                name=example["name"],
                description=example["description"],
                owner_user_id=uid,
            )
        except Exception:
            # Lost a race with a concurrent import (or a hand-created slug)
            # between the pre-scan above and here — that is exactly the state
            # "skip what exists" wants, so record it and carry on.
            skipped.append(example["slug"])
            continue
        _add_first_version(repo, store, ds["id"], _bundle_payload(bundle), uid)
        # One row per created design system, under the same cataloged action
        # the ordinary create path writes — an admin bootstrap is still ten
        # creations, not one unnamed bulk event.
        log_safe(user_id=uid, action="design_system.create", resource=ds["id"], params={"slug": ds["slug"]})
        imported.append(ds["slug"])

    return ImportExamplesResponse(
        imported=imported, skipped=sorted(skipped), upgraded=sorted(upgraded), conflicts=sorted(conflicts)
    )


def _upgrade_outcome(repo: Any, slug: str, current_digest: str, shipped: dict[str, list[str]]) -> str:
    ds = repo.get(slug)
    head = ds.get("head_version") if ds else None
    version = repo.get_version(ds["id"], int(head)) if head else None
    head_digest = version.get("bundle_sha256") if version else None
    if head_digest == current_digest:
        return "skip"
    if head_digest and head_digest in shipped.get(slug, []):
        return "upgrade"
    return "conflict"


def _bundle_payload(bundle: dict) -> bytes:
    return json.dumps(bundle, ensure_ascii=False).encode("utf-8")


def _add_bundle_version(repo: Any, store: Any, ds_id: str, payload: bytes, uid: str) -> dict:
    import hashlib

    with repo.engine.begin() as conn:
        number = repo.allocate_version_number(conn, ds_id)
        key = f"design-systems/{ds_id}/v{number}/bundle.json"
        store.put_bytes(key, payload, hashlib.md5(payload, usedforsecurity=False).hexdigest())
        return repo.add_version(
            conn,
            ds_id,
            number,
            bundle_key=key,
            bundle_sha256=hashlib.sha256(payload).hexdigest(),
            bundle_bytes=len(payload),
            author_user_id=uid,
        )


def _add_first_version(repo: Any, store: Any, ds_id: str, payload: bytes, uid: str) -> dict:
    try:
        return _add_bundle_version(repo, store, ds_id, payload, uid)
    except Exception:
        repo.delete_if_unversioned(ds_id)
        raise


__all__ = ["admin_router", "router"]
