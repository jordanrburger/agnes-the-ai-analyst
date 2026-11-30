from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from src.content_systems import starters
from src.content_systems.render import Header
from src.content_systems.schema import PayloadError, content_kind, payload_digest, validate_payload

STARTER_REF_RE = re.compile(r"^agnes/(?P<slug>[a-z0-9][a-z0-9-]{1,39})@(?P<version>[1-9][0-9]{0,8})$")
STORE_REF_RE = re.compile(r"^(?P<entity>[0-9a-f]{32})@(?P<version>[1-9][0-9]{0,8})$")
PAYLOAD_FILE = "content-system.json"
ACCEPTED_SUBMISSION_STATUSES = frozenset({"approved", "overridden"})
UNPUBLISHED_STATUS = "unpublished"


class ContentSystemError(Exception):
    code = "content_system_invalid"


class ContentSystemNotFound(ContentSystemError):
    code = "content_system_not_found"


class ContentSystemInvalid(ContentSystemError):
    code = "content_system_invalid"


@dataclass(frozen=True)
class ResolvedContentSystem:
    kind: str
    ref: str
    digest: str
    payload: dict
    header: Header

    @property
    def title(self) -> str:
        return self.payload["skill"]["title"]

    @property
    def content_kind(self) -> str:
        return content_kind(self.payload)

    def summary(self) -> dict:
        return {
            "ref": self.ref,
            "kind": self.kind,
            "content_kind": self.content_kind,
            "title": self.title,
            "purpose": self.payload["purpose"],
            "when_to_use": self.payload.get("when_to_use"),
            "publisher": self.header.publisher,
            "provenance": self.header.provenance,
            "digest": self.digest,
            "sections": [
                {"id": s["id"], "title": s["title"], "presence": s["presence"]}
                for s in self.payload.get("sections") or []
            ],
        }


class Viewer(str):
    restricted: bool = False
    only_ids: frozenset[str] | None = None

    def __new__(cls, user_id: str, *, restricted: bool = False, only_ids: frozenset[str] | None = None) -> Self:
        viewer = super().__new__(cls, user_id)
        viewer.restricted = restricted
        viewer.only_ids = only_ids
        return viewer


def viewer_user_id(actor: Any) -> str:
    from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal, DataAppViewerPrincipal

    if isinstance(actor, AgentPrincipal):
        return Viewer(str(actor.owner_user_id), restricted=True)
    if isinstance(actor, DataAppViewerPrincipal):
        return Viewer(str(actor.viewer_user_id), restricted=True)
    if isinstance(actor, ChannelAnswerPrincipal):
        from app.resource_types import ResourceType

        return Viewer(
            str(actor.participant_user_ids[0]),
            restricted=True,
            only_ids=frozenset(actor.intersection.get(ResourceType.STORE_ENTITY.value, frozenset())),
        )
    if isinstance(actor, dict):
        return str(actor["id"])
    return str(actor)


def is_ref_syntax(text: Any) -> bool:
    return isinstance(text, str) and bool(STARTER_REF_RE.match(text.strip()) or STORE_REF_RE.match(text.strip()))


def resolve(text: Any, viewer: str) -> ResolvedContentSystem:
    if not isinstance(text, str):
        raise ContentSystemInvalid(f"{text!r} is not a content-system reference")
    ref = text.strip()
    if match := STARTER_REF_RE.match(ref):
        return _starter(match["slug"], int(match["version"]))
    if match := STORE_REF_RE.match(ref):
        return _store(match["entity"], int(match["version"]), viewer)
    raise ContentSystemInvalid(
        f"{ref!r} is not a content-system reference; use 'agnes/<slug>@<n>' or '<store item id>@<version>'"
    )


def verify_pinned(ref: str, digest: str | None, viewer: str) -> ResolvedContentSystem:
    resolved = resolve(ref, viewer)
    if digest and resolved.digest != digest:
        raise ContentSystemInvalid(f"{ref} no longer matches the content it was pinned with")
    return resolved


def _starter(slug: str, version: int) -> ResolvedContentSystem:
    try:
        found = starters.get(slug, version)
    except starters.StarterNotFound as exc:
        raise ContentSystemNotFound(f"no such content system: agnes/{slug}@{version}") from exc
    return ResolvedContentSystem("starter", found.ref, found.digest, found.payload, found.header)


def _visible(entity: dict, viewer: str) -> bool:
    from app.auth.access import can_access, granted_store_entity_ids, is_user_admin
    from app.resource_types import ResourceType

    if entity.get("visibility_status") == "approved":
        return True
    only_ids = getattr(viewer, "only_ids", None)
    if only_ids is not None:
        return str(entity["id"]) in only_ids
    if entity.get("owner_user_id") == viewer:
        return True
    if getattr(viewer, "restricted", False):
        return str(entity["id"]) in granted_store_entity_ids(str(viewer))
    if is_user_admin(viewer):
        return True
    return can_access(viewer, ResourceType.STORE_ENTITY.value, str(entity["id"]))


def _submission_for(entity: dict, version: int) -> dict | None:
    from src.repositories import store_submissions_repo

    entry = next(
        (e for e in entity.get("version_history") or [] if _int(e.get("n")) == version),
        None,
    )
    if entry is None or not entry.get("submission_id"):
        return None
    return store_submissions_repo().get(entry["submission_id"])


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def provenance_of(submission: dict) -> str:
    status = submission.get("status")
    if status == "overridden":
        return "approved by an admin override"
    if status == UNPUBLISHED_STATUS:
        return "not reviewed (private)"
    if submission.get("reviewed_by_model"):
        return "Store-reviewed"
    return "approved without an automated review"


def _payload_path(entity_id: str, version: int) -> Path | None:
    from app.utils import get_store_dir

    skills = get_store_dir() / entity_id / "versions" / f"v{version}" / "plugin" / "skills"
    found = sorted(skills.glob(f"*/{PAYLOAD_FILE}")) if skills.is_dir() else []
    return found[0] if len(found) == 1 else None


def read_store_payload(entity_id: str, version: int) -> dict | None:
    path = _payload_path(entity_id, version)
    if path is None:
        return None
    try:
        return validate_payload(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, PayloadError):
        return None


def _store(entity_id: str, version: int, viewer: str) -> ResolvedContentSystem:
    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(entity_id)
    if entity is None or entity.get("type") != "skill" or not _visible(entity, viewer):
        raise ContentSystemNotFound(f"no such content system: {entity_id}@{version}")
    submission = _submission_for(entity, version)
    if submission is None:
        raise ContentSystemNotFound(f"no such content system: {entity_id}@{version}")
    status = submission.get("status")
    owner_side = entity.get("owner_user_id") == viewer or (
        entity.get("visibility_status") == "hidden" and _visible(entity, viewer)
    )
    if status not in ACCEPTED_SUBMISSION_STATUSES and not (status == UNPUBLISHED_STATUS and owner_side):
        raise ContentSystemInvalid(f"{entity_id}@{version} is not an approved version (review status: {status})")
    payload = read_store_payload(entity_id, version)
    if payload is None:
        raise ContentSystemInvalid(f"{entity_id}@{version} is not a content system")
    header = Header(
        ref=f"{entity_id}@{version}",
        publisher=str(entity.get("owner_username") or entity.get("owner_user_id") or "unknown"),
        provenance=provenance_of(submission),
    )
    return ResolvedContentSystem("store", header.ref, payload_digest(payload), payload, header)


def live_version(entity: dict) -> int | None:
    live_hash = entity.get("version")
    for entry in reversed(entity.get("version_history") or []):
        if live_hash and entry.get("hash") == live_hash:
            return _int(entry.get("n"))
    return _int(entity.get("version_no"))


def is_content_system_entity(entity: dict) -> bool:
    version = live_version(entity)
    return (
        entity.get("type") == "skill" and version is not None and _payload_path(str(entity["id"]), version) is not None
    )


LIST_PAGE = 500


def _visible_skills(viewer: str, granted: set[str]):
    from src.repositories import store_entities_repo

    skip = 0
    while True:
        rows, total = store_entities_repo().list(
            skip=skip,
            limit=LIST_PAGE,
            type="skill",
            visibility_status=["approved"],
            include_owner_id=viewer,
            include_ids=sorted(granted),
        )
        yield from rows
        skip += len(rows)
        if not rows or skip >= total:
            return


def list_available(viewer: str, *, content_kind: str | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
    from app.auth.access import granted_store_entity_ids

    items = [_starter(s.slug, s.version).summary() for s in starters.latest_versions()]
    for entity in _visible_skills(viewer, granted_store_entity_ids(str(viewer))):
        if not is_content_system_entity(entity):
            continue
        try:
            items.append(_store(str(entity["id"]), live_version(entity) or 0, viewer).summary())
        except ContentSystemError:
            continue
    if content_kind is not None:
        items = [item for item in items if item["content_kind"] == content_kind]
    return items[offset : offset + limit]
