from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.artifacts.access import effective_level, human_id, require_artifacts_enabled
from app.auth.access import require_admin
from src.artifacts import lifecycle
from src.artifacts.errors import ArtifactError, BaseNotHead
from src.audit_helpers import log_safe
from src.content_systems.examples import ShippedExample, shipped_examples
from src.repositories.content_system_example_imports_pg import ImportBusy


def _repo() -> Any:
    from src.repositories import content_system_example_imports_repo

    return content_system_example_imports_repo()


def _service() -> Any:
    from app.api.artifacts import _service as artifacts_service

    return artifacts_service()


router = APIRouter(
    prefix="/api/admin/content-systems",
    tags=["content-systems"],
    dependencies=[Depends(require_admin), Depends(require_artifacts_enabled)],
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


def _keywords(example: ShippedExample) -> list[str]:
    return ["agnes-example", f"agnes-example:{example.slug}"]


def _actor_for(user: Any) -> dict:
    from app.api.artifacts import _actor

    return {**_actor(user, level="admin"), "credential_surface": "all"}


def _html_sha(example: ShippedExample) -> str:
    return hashlib.sha256(example.html.encode("utf-8")).hexdigest()


def _publish(svc: Any, repo: Any, user: Any, example: ShippedExample) -> None:
    created = svc.create(
        actor=_actor_for(user),
        title=example.title,
        content=_content(example),
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
        content_system_ref=example.content_system,
        keywords=_keywords(example),
    )
    log_safe(
        user_id=human_id(user),
        action="artifact.create",
        resource=created["id"],
        params={"visibility": "instance", "source_type": created.get("source_type")},
    )
    repo.upsert(example.slug, created["id"], int(created["head_version"]), example.digest, human_id(user))


def _update(svc: Any, repo: Any, user: Any, example: ShippedExample, row: dict) -> None:
    written = svc.submit_version(
        actor=_actor_for(user),
        artifact_id=row["artifact_id"],
        content=_content(example),
        note="Updated worked example",
        base_version=int(row["imported_version_number"]),
        title=None,
        design_system_ref=None,
        content_system_ref=example.content_system,
        keywords=_keywords(example),
        require_head=True,
    )
    log_safe(
        user_id=human_id(user),
        action="artifact.version.submit",
        resource=row["artifact_id"],
        params={"number": written["number"], "state": written["state"]},
    )
    repo.upsert(example.slug, row["artifact_id"], int(written["number"]), example.digest, human_id(user))


def _newest(svc: Any, artifact_id: str) -> tuple[int | None, str | None]:
    number = svc._latest_version_number(artifact_id)
    if number is None:
        return None, None
    version = svc.repo.get_version(artifact_id, number) or {}
    return number, version.get("html_sha256")


def _heal(repo: Any, user: Any, example: ShippedExample, artifact_id: str, number: int) -> None:
    repo.upsert(example.slug, artifact_id, number, example.digest, human_id(user))


def _outcome(svc: Any, repo: Any, user: Any, example: ShippedExample, row: dict | None) -> tuple[str, dict | None]:
    artifact = svc.repo.get(row["artifact_id"]) if row else None
    if artifact is None:
        candidates = repo.find_live_artifacts_by_keyword(f"agnes-example:{example.slug}", _html_sha(example))
        for candidate_id in candidates:
            number, sha = _newest(svc, candidate_id)
            if number is not None and sha == _html_sha(example):
                _heal(repo, user, example, candidate_id, number)
                return "skip", None
        return ("conflict", None) if candidates else ("publish", None)
    number, sha = _newest(svc, artifact["id"])
    if number != row["imported_version_number"]:
        if number is not None and sha == _html_sha(example):
            _heal(repo, user, example, artifact["id"], number)
            return "skip", None
        return "conflict", None
    if row["content_digest"] == example.digest:
        return ("skip", None) if sha == _html_sha(example) else ("conflict", None)
    if lifecycle.visible_status(artifact.get("status")) not in ("draft", None):
        return "conflict", None
    return "update", row


@router.post(
    "/import-examples",
    response_model=ContentSystemImportExamplesResponse,
    responses={409: {"description": "Another import is running; retry shortly."}},
)
def import_content_system_examples(user: Any = Depends(require_admin)) -> ContentSystemImportExamplesResponse:
    """Publish the worked examples Agnes ships — one per document type plus the writing-style showcase.

    Each becomes an artifact owned by the calling admin, visible to everyone on the instance. Idempotent:
    an example whose newest version is the imported one is skipped, or updated when the shipped text
    changed. An artifact that gained any later version is a conflict and is never touched. An interrupted
    earlier import is completed rather than duplicated. A second import running at the same time answers
    409 content_system_import_busy.
    """
    svc = _service()
    repo = _repo()
    result: dict[str, list[str]] = {"imported": [], "updated": [], "skipped": [], "conflicts": []}
    try:
        with repo.import_lock():
            for example in shipped_examples():
                row = repo.get(example.slug)
                outcome, update_row = _outcome(svc, repo, user, example, row)
                if outcome == "publish":
                    _publish(svc, repo, user, example)
                    result["imported"].append(example.slug)
                elif outcome == "update":
                    try:
                        _update(svc, repo, user, example, update_row)
                    except BaseNotHead:
                        result["conflicts"].append(example.slug)
                        continue
                    result["updated"].append(example.slug)
                elif outcome == "skip":
                    result["skipped"].append(example.slug)
                else:
                    result["conflicts"].append(example.slug)
    except ImportBusy as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "content_system_import_busy",
                "message": "Another import of the worked examples is running.",
                "hint": "wait a few seconds and run it again",
            },
        ) from exc
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    log_safe(
        user_id=human_id(user),
        action="content_system.import_examples",
        resource="content-systems",
        params={key: len(value) for key, value in result.items()},
    )
    return ContentSystemImportExamplesResponse(**result)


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


def showcase_link_for(style: str, viewer: Any) -> str | None:
    artifact = _openable_example("showcase", viewer)
    if artifact is None:
        return None
    try:
        html = _service().read_html_text(artifact["id"])
    except Exception:
        return None
    if 'data-style="' + style + '"' not in html:
        return None
    url = _service().reader_urls(artifact).get("url") or f"/artifacts/{artifact['id']}"
    return f"{url}#style={style}"


__all__ = ["example_artifact_for", "example_link_for", "router", "showcase_link_for"]
