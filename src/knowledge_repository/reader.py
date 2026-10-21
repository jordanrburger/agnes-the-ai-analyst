from __future__ import annotations

from dataclasses import dataclass

OWNER = "owner"
METADATA = "metadata"


@dataclass(frozen=True)
class RepositoryReader:
    kind: str
    user_id: str | None = None

    @classmethod
    def owner(cls, user_id: str) -> RepositoryReader:
        if not user_id:
            raise ValueError("a repository owner reader needs the owner's user id")
        return cls(kind=OWNER, user_id=str(user_id))

    @classmethod
    def metadata(cls) -> RepositoryReader:
        return cls(kind=METADATA)

    def require_owner(self) -> str:
        if self.kind != OWNER or not self.user_id:
            raise ValueError("this repository read serves the repository's owner only")
        return self.user_id

    def require_metadata(self) -> None:
        if self.kind != METADATA:
            raise ValueError("this repository read serves counts only")
