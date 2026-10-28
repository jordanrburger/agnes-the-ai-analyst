from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.workflows.errors import ReplayRefused, SeedNotAllowed


@dataclass(frozen=True)
class SeedGrant:
    reader_user_id: str
    artifact_id: str

    @classmethod
    def from_principal(cls, user: Any, artifact_id: str) -> SeedGrant:
        from app.artifacts.access import at_least, effective_level, human_id
        from src.repositories import artifacts_repo

        artifact = artifacts_repo().get(artifact_id)
        if artifact is None or not at_least(effective_level(user, artifact), "manage"):
            raise SeedNotAllowed("only an Editor of the workflow may start from a saved run")
        return cls(reader_user_id=human_id(user), artifact_id=artifact_id)


@dataclass(frozen=True)
class ReplayGrant:
    reader_user_id: str
    artifact_id: str
    source_run_id: str

    @classmethod
    def from_principal(cls, user: Any, artifact_id: str, source_run_id: str) -> ReplayGrant:
        from app.artifacts.access import at_least, effective_level, human_id
        from src.repositories import artifacts_repo

        artifact = artifacts_repo().get(artifact_id)
        if artifact is None or not at_least(effective_level(user, artifact), "manage"):
            raise ReplayRefused("replay_not_allowed", "only an Editor of the workflow may replay a run")
        return cls(reader_user_id=human_id(user), artifact_id=artifact_id, source_run_id=source_run_id)
