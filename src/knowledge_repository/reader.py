from __future__ import annotations

from dataclasses import dataclass

OWNER = "owner"
SESSION = "session"
INDEXER = "indexer"
CAPTURE = "capture"
METADATA = "metadata"
PRIVACY = "privacy"
LEASE_KEEPER = "lease_keeper"


@dataclass(frozen=True)
class RepositoryReader:
    kind: str
    user_id: str | None = None
    session_id: str | None = None
    normal_notes_only: bool = False

    @classmethod
    def owner(cls, user_id: str) -> RepositoryReader:
        if not user_id:
            raise ValueError("a repository owner reader needs the owner's user id")
        return cls(kind=OWNER, user_id=str(user_id))

    @classmethod
    def private_session(cls, user_id: str, session_id: str, *, normal_notes_only: bool) -> RepositoryReader:
        if not user_id or not session_id:
            raise ValueError("a session reader needs the session's starter and the session")
        return cls(
            kind=SESSION, user_id=str(user_id), session_id=str(session_id), normal_notes_only=bool(normal_notes_only)
        )

    @classmethod
    def indexer(cls, user_id: str) -> RepositoryReader:
        if not user_id:
            raise ValueError("the index job reads one owner's repository")
        return cls(kind=INDEXER, user_id=str(user_id))

    @classmethod
    def capture(cls, user_id: str) -> RepositoryReader:
        if not user_id:
            raise ValueError("capture reads one owner's repository into that owner's memory")
        return cls(kind=CAPTURE, user_id=str(user_id))

    @classmethod
    def metadata(cls) -> RepositoryReader:
        return cls(kind=METADATA)

    @classmethod
    def privacy(cls, user_id: str) -> RepositoryReader:
        if not user_id:
            raise ValueError("a privacy check reads one owner's repository labels")
        return cls(kind=PRIVACY, user_id=str(user_id))

    @classmethod
    def lease_keeper(cls) -> RepositoryReader:
        return cls(kind=LEASE_KEEPER)

    def require_owner(self) -> str:
        if self.kind != OWNER or not self.user_id:
            raise ValueError("this repository read serves the repository's owner only")
        return self.user_id

    def require_content(self) -> str:
        if self.kind not in (OWNER, SESSION) or not self.user_id:
            raise ValueError("repository content is read by its owner, or in a session private to its owner")
        return self.user_id

    def require_indexer(self) -> str:
        if self.kind != INDEXER or not self.user_id:
            raise ValueError("this repository read serves the index job only")
        return self.user_id

    def require_capture(self) -> str:
        if self.kind != CAPTURE or not self.user_id:
            raise ValueError("this repository read serves capture into its owner's personal memory only")
        return self.user_id

    def require_privacy(self) -> str:
        if self.kind != PRIVACY or not self.user_id:
            raise ValueError("this repository read serves the privacy check of a repository-derived note only")
        return self.user_id

    def require_metadata(self) -> None:
        if self.kind != METADATA:
            raise ValueError("this repository read serves counts only")

    def require_lease_keeper(self) -> None:
        if self.kind != LEASE_KEEPER:
            raise ValueError("this lease write serves the server's own lease keeping only")
