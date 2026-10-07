from __future__ import annotations

import logging
from dataclasses import dataclass

from app.auth.agent_file_link import file_link_ttl_s, mint_file_link_token
from app.auth.public_url import shareable_origin
from app.chat.manager import get_current_chat_manager
from app.chat.session_files import deliverables, list_session_files
from src.audit_helpers import log_safe
from src.repositories import users_repo

logger = logging.getLogger(__name__)

MAX_LINKS = 10


@dataclass(frozen=True)
class DeliverableFile:
    session_id: str
    path: str
    name: str
    size_bytes: int

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.session_id, self.path, self.size_bytes)


@dataclass(frozen=True)
class LinkedFile:
    file: DeliverableFile
    url: str


@dataclass(frozen=True)
class FileLinks:
    linked: list[LinkedFile]
    omitted: int
    expires_in_s: int


async def deliverable_files(chat_id: str, owner_email: str) -> list[DeliverableFile]:
    manager = get_current_chat_manager()
    if manager is None:
        return []
    owner = users_repo().get_by_email(owner_email)
    if owner is None or not bool(owner.get("active", True)):
        return []
    listing = await list_session_files(
        manager._repo, manager._config, {"id": owner["id"], "email": owner["email"]}, chat_id
    )
    return [
        DeliverableFile(
            session_id=entry.session_id or chat_id,
            path=entry.path,
            name=entry.name,
            size_bytes=entry.size_bytes,
        )
        for entry in deliverables(listing.files, path_of=lambda e: e.path, name_of=lambda e: e.name)
    ]


def mint_links(owner_email: str, files: list[DeliverableFile], *, surface: str) -> FileLinks | None:
    origin = shareable_origin(None)
    if origin is None:
        return None
    owner = users_repo().get_by_email(owner_email)
    if owner is None:
        return None
    linked: list[LinkedFile] = []
    for file in files[:MAX_LINKS]:
        token, _expires_at = mint_file_link_token(
            user_id=owner["id"], email=owner["email"], session_id=file.session_id, path=file.path
        )
        log_safe(
            user_id=owner["id"],
            action="agent.session_file_link",
            resource=f"{surface} session_id={file.session_id}",
            params={"path": file.path, "surface": surface},
        )
        linked.append(LinkedFile(file=file, url=f"{origin}/api/v1/files/shared/{token}"))
    return FileLinks(linked=linked, omitted=max(0, len(files) - MAX_LINKS), expires_in_s=file_link_ttl_s())
