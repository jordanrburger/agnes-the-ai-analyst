from __future__ import annotations

from typing import Any

from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal
from src.artifacts.errors import ArtifactError, InsufficientLevel, NotFound
from src.repositories import agents_repo, artifact_agent_content_grants_repo


BRAIN_PAGE_READ_ONLY = "brain_page_read_only"


class ArtifactContentAccess:
    def __init__(self, svc: Any):
        self.svc = svc

    def may_edit(self, actor: Any, artifact: dict) -> bool:
        if self._brain_page_by_someone_else(actor, artifact):
            return False
        try:
            self.svc._reauthorize(actor, artifact, "manage")
            return True
        except (InsufficientLevel, NotFound):
            pass
        principal = actor.get("principal") if isinstance(actor, dict) else actor
        if not isinstance(principal, AgentPrincipal):
            return False
        from app.artifacts.knowledge import enabled

        if not enabled() or artifact.get("status") == "trashed":
            return False
        if artifact["id"] not in principal.intersection.get("artifact", frozenset()):
            return False
        grant = artifact_agent_content_grants_repo().get(artifact["id"], principal.agent_id)
        return bool(grant and grant["granted_by"] == artifact["owner_user_id"])

    def _brain_page_by_someone_else(self, actor: Any, artifact: dict) -> bool:
        from app.auth.system_users import brain_user_id, is_brain_artifact

        return is_brain_artifact(artifact) and self.svc._user_id(actor, required=False) != brain_user_id()

    def require_edit(self, actor: Any, artifact: dict) -> None:
        if self._brain_page_by_someone_else(actor, artifact):
            raise ArtifactError(
                BRAIN_PAGE_READ_ONLY,
                403,
                "Agnes Brain publishes this artifact; nobody else changes its content.",
                hint="Comment on the page to suggest a change to company memory.",
            )
        if not self.may_edit(actor, artifact):
            raise InsufficientLevel(
                "Editing content requires Editor access or an explicit agent content grant",
                hint="Request access or leave a comment if comments are enabled.",
            )

    def _owner(self, actor: Any, artifact_id: str) -> tuple[dict, str]:
        from app.artifacts.knowledge import enabled

        if not enabled():
            raise ArtifactError("artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled")
        principal = actor.get("principal") if isinstance(actor, dict) else actor
        if (
            isinstance(principal, PRINCIPAL_TYPES)
            or self.svc._agent_id(actor)
            or (isinstance(actor, dict) and actor.get("pat_kind") == "agent_pat")
        ):
            raise InsufficientLevel("Only the artifact's human owner manages agent content grants")
        uid = self.svc._user_id(actor)
        artifact = self.svc.repo.get(artifact_id)
        if artifact is None:
            raise NotFound("Artifact not found")
        if uid != artifact["owner_user_id"]:
            raise InsufficientLevel("Only the artifact owner manages agent content grants")
        self.svc._refuse_if_trashed(artifact)
        return artifact, uid

    def list_grants(self, *, actor: Any, artifact_id: str) -> list[dict]:
        self._owner(actor, artifact_id)
        return artifact_agent_content_grants_repo().list_grants(artifact_id)

    def grant(self, *, actor: Any, artifact_id: str, agent_id: str) -> dict:
        _, uid = self._owner(actor, artifact_id)
        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            raise NotFound("Agent not found")
        try:
            return artifact_agent_content_grants_repo().grant(artifact_id, agent_id, uid)
        except LookupError as exc:
            raise InsufficientLevel("Artifact ownership changed") from exc

    def revoke(self, *, actor: Any, artifact_id: str, agent_id: str) -> None:
        _, uid = self._owner(actor, artifact_id)
        artifact_agent_content_grants_repo().revoke(artifact_id, agent_id, uid)
