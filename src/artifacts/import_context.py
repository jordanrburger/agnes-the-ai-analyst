from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.engine import Connection

from src.artifacts.errors import ArtifactError


class ImportAborted(ArtifactError):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__("import_aborted", 409, message, extra={"reason": reason})
        self.reason = reason


class ImportMismatch(ArtifactError):
    def __init__(self, message: str) -> None:
        super().__init__("import_mismatch", 422, message)


@dataclass(frozen=True)
class ImportedVersion:
    original_number: int
    original_id: str
    html_sha256: str
    author_name: str | None
    created_at: datetime | None
    summary_source: str | None = None
    queries_evidence: bytes | None = None
    cover: Any = None
    keep_number: bool = True


@dataclass(frozen=True)
class ImportedPageVersion:
    original_page_id: str
    original_number: int
    original_id: str
    html_sha256: str
    author_name: str | None
    created_at: datetime | None
    summary_source: str | None = None
    aliases: tuple[str, ...] = ()


class ImportContext:
    __slots__ = ("_fence", "_record", "artifact_id", "owner_user_id", "versions_left")

    def __init__(
        self,
        *,
        artifact_id: str,
        owner_user_id: str,
        fence: Callable[[Connection], None],
        record: Callable[[Connection, list[str], Any], None],
        versions_left: int,
    ) -> None:
        self.artifact_id = artifact_id
        self.owner_user_id = owner_user_id
        self._fence = fence
        self._record = record
        self.versions_left = versions_left

    def fence(self, conn: Connection) -> None:
        self._fence(conn)

    def record(self, conn: Connection, path: list[str], value: Any) -> None:
        self._record(conn, path, value)

    def take_version(self) -> None:
        if self.versions_left <= 0:
            raise ImportAborted("budget", "the archive holds more versions than the instance keeps per artifact")
        self.versions_left -= 1
