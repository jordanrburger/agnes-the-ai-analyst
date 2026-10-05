from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.artifacts.access import effective_level, human_id, require_artifacts_enabled
from app.auth.access import require_admin
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe
from src.content_systems.examples import ShippedExample, shipped_examples


def _repo() -> Any:
    from src.repositories import content_system_example_imports_repo

    return content_system_example_imports_repo()


def _service() -> Any:
    from app.api.artifacts import _service as artifacts_service

    return artifacts_service()


router = APIRouter(
    prefix="/api/admin/content-systems",
    tags=["content-systems"],
    dependencies=[Depends(require_artifacts_enabled)],
)


class ContentSystemImportExamplesResponse(BaseModel):
    imported: list[str] = Field(description="Example slugs published as new artifacts by this call.")
    updated: list[str] = Field(
        default_factory=list,
        description="Example slugs whose artifact was still the imported version and got the shipped text as a new version.",
    )
    skipped: list[str] = Field(description="Example slugs already imported and unchanged.")
    conflicts: list[str] = Field(
        default_factory=list,
        description="Example slugs whose artifact has a later version or is trashed or final; left untouched.",
    )


def _content(example: ShippedExample) -> dict:
    content: dict[str, Any] = {"html": example.html}
    if example.markdown_source is not None:
        content["markdown_source"] = example.markdown_source
    return content


def _publish(svc: Any, repo: Any, user: Any, example: ShippedExample) -> None:
    actor = {"id": human_id(user), "agent_id": None}
    created = svc.create(
        actor=actor,
        title=example.title,
        content=_content(example),
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
        content_system_ref=example.content_system,
        keywords=["agnes-example"],
    )
    repo.upsert(example.slug, created["id"], int(created["head_version"]), example.digest, human_id(user))
    log_safe(
        user_id=human_id(user),
        action="artifact.create",
        resource=created["id"],
        params={"visibility": "instance", "source_type": created.get("source_type")},
    )


def _update(svc: Any, repo: Any, user: Any, example: ShippedExample, row: dict) -> None:
    actor = {"id": human_id(user), "agent_id": None}
    written = svc.submit_version(
        actor=actor,
        artifact_id=row["artifact_id"],
        content=_content(example),
        note="Updated worked example",
        base_version=int(row["imported_version_number"]),
        title=None,
        design_system_ref=None,
        content_system_ref=example.content_system,
        require_head=True,
    )
    repo.upsert(example.slug, row["artifact_id"], int(written["number"]), example.digest, human_id(user))
    log_safe(
        user_id=human_id(user),
        action="artifact.version.submit",
        resource=row["artifact_id"],
        params={"number": written["number"], "state": written["state"]},
    )


def _outcome(svc: Any, example: ShippedExample, row: dict | None) -> str:
    if row is None:
        return "publish"
    artifact = svc.repo.get(row["artifact_id"])
    if artifact is None:
        return "publish"
    if artifact.get("head_version") != row["imported_version_number"]:
        return "conflict"
    if row["content_digest"] == example.digest:
        return "skip"
    if artifact.get("status") != "draft":
        return "conflict"
    return "update"


@router.post("/import-examples", response_model=ContentSystemImportExamplesResponse)
def import_content_system_examples(user: Any = Depends(require_admin)) -> ContentSystemImportExamplesResponse:
    """Publish the worked examples Agnes ships — one per document type plus the writing-style showcase.

    Each becomes an artifact owned by the calling admin, visible to everyone on the instance. Idempotent:
    an example whose artifact still has the imported version as head is skipped, or updated when the shipped
    text changed. An artifact that gained any later version is a conflict and is never touched.
    """
    svc = _service()
    repo = _repo()
    result: dict[str, list[str]] = {"imported": [], "updated": [], "skipped": [], "conflicts": []}
    try:
        with repo.import_lock():
            for example in shipped_examples():
                row = repo.get(example.slug)
                outcome = _outcome(svc, example, row)
                if outcome == "publish":
                    _publish(svc, repo, user, example)
                    result["imported"].append(example.slug)
                elif outcome == "update":
                    _update(svc, repo, user, example, row)
                    result["updated"].append(example.slug)
                elif outcome == "skip":
                    result["skipped"].append(example.slug)
                else:
                    result["conflicts"].append(example.slug)
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    log_safe(
        user_id=human_id(user),
        action="content_system.import_examples",
        resource="content-systems",
        params={key: len(value) for key, value in result.items()},
    )
    return ContentSystemImportExamplesResponse(**result)


def missing_example_slugs() -> list[str]:
    artifacts = _service().repo
    present = {
        row["example_slug"] for row in _repo().list() if artifacts.get(row["artifact_id"]) is not None
    }
    return [example.slug for example in shipped_examples() if example.slug not in present]


def _openable_example(slug: str, viewer: Any) -> dict | None:
    row = _repo().get(slug)
    if row is None:
        return None
    artifact = _service().repo.get(row["artifact_id"])
    if artifact is None or effective_level(viewer, artifact) is None:
        return None
    return artifact


def example_artifact_for(slug: str, viewer: Any) -> str | None:
    artifact = _openable_example(slug, viewer)
    return str(artifact["id"]) if artifact else None


def example_link_for(slug: str, viewer: Any) -> str | None:
    artifact = _openable_example(slug, viewer)
    if artifact is None:
        return None
    return _service().reader_urls(artifact).get("url") or f"/artifacts/{artifact['id']}"


__all__ = ["example_artifact_for", "example_link_for", "missing_example_slugs", "router"]
