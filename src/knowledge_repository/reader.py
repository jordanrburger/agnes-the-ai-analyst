from __future__ import annotations

from dataclasses import dataclass

OWNER = "owner"
SESSION = "session"
INDEXER = "indexer"
CAPTURE = "capture"
METADATA = "metadata"
PRIVACY = "privacy"
LEASE_KEEPER = "lease_keeper"
SHARED = "shared"
SHARED_DIRECTORY = "shared_directory"
RELABEL_SWEEP = "relabel_sweep"
VECTOR_STATE = "vector_state"


@dataclass(frozen=True)
class RepositoryReader:
    kind: str
    user_id: str | None = None
    session_id: str | None = None
    normal_notes_only: bool = False
    reader_user_id: str | None = None
    principals: tuple[str, ...] = ()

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

    @classmethod
    def relabel_sweep(cls) -> RepositoryReader:
        return cls(kind=RELABEL_SWEEP)

    @classmethod
    def vector_state(cls) -> RepositoryReader:
        return cls(kind=VECTOR_STATE)

    @classmethod
    def shared(cls, reader_user_id: str, owner_user_id: str, session_id: str | None = None) -> RepositoryReader:
        from src.knowledge_repository.shared import admitting_principals

        if not reader_user_id or not owner_user_id:
            raise ValueError("a shared reader needs the person reading and the repository's owner")
        if str(reader_user_id) == str(owner_user_id):
            raise ValueError("a repository's owner reads it through the owner readers")
        return cls(
            kind=SHARED,
            user_id=str(owner_user_id),
            session_id=str(session_id) if session_id else None,
            normal_notes_only=True,
            reader_user_id=str(reader_user_id),
            principals=admitting_principals(str(reader_user_id), str(owner_user_id)),
        )

    @classmethod
    def shared_directory(cls, reader_user_id: str, principals: tuple[str, ...]) -> RepositoryReader:
        if not reader_user_id:
            raise ValueError("a shared directory read names the person it is for")
        return cls(kind=SHARED_DIRECTORY, reader_user_id=str(reader_user_id), principals=tuple(principals))

    def require_owner(self) -> str:
        if self.kind != OWNER or not self.user_id:
            raise ValueError("this repository read serves the repository's owner only")
        return self.user_id

    def require_content(self) -> str:
        if self.kind not in (OWNER, SESSION) or not self.user_id:
            raise ValueError("repository content is read by its owner, or in a session private to its owner")
        return self.user_id

    def require_index_read(self) -> str:
        if self.kind not in (OWNER, SESSION, SHARED) or not self.user_id:
            raise ValueError(
                "this index read serves its owner, their private session, or a person a note is shared with"
            )
        return self.user_id

    def require_shared_directory(self) -> str:
        if self.kind != SHARED_DIRECTORY or not self.reader_user_id:
            raise ValueError("this index read lists who shares with one person, and nothing else")
        return self.reader_user_id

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

    def require_relabel_sweep(self) -> None:
        if self.kind != RELABEL_SWEEP:
            raise ValueError("this index read lists repositories to relabel for the sweep job only")

    def require_vector_state(self) -> None:
        if self.kind != VECTOR_STATE:
            raise ValueError(
                "this index read reports which embedding models the stored vectors use and removes the old ones, for the model switch only"
            )

    def require_lease_keeper(self) -> None:
        if self.kind != LEASE_KEEPER:
            raise ValueError("this lease write serves the server's own lease keeping only")
