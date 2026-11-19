from __future__ import annotations

from app.auth.group_sources import entra, entra_config
from app.auth.group_sources.entra_client import GraphClient, GraphNotFound, GraphUnavailable
from src.directory.sync import MISSING_SCOPE, ProfileGone, ProfileUnavailable, ReadResult, clean_profile


def _object_id(client: GraphClient, user_id: str, email: str, tenant_id: str) -> str | ReadResult:
    from src.repositories import group_sync_state_repo

    state = group_sync_state_repo().get(user_id, entra.SOURCE) or {}
    if state.get("external_id") and state.get("external_tenant") == tenant_id:
        return str(state["external_id"])
    known = entra._oid_from_sign_in(user_id, tenant_id)
    if known:
        return known
    hits = client.find_by_login(email)
    if not hits:
        return ProfileGone()
    if len(hits) > 1:
        return ProfileUnavailable("ambiguous_login")
    return hits[0].id


def read(user_id: str, email: str) -> ReadResult:
    cfg = entra_config.load()
    secret = entra_config.client_secret() if cfg.enabled and cfg.complete else None
    if not secret:
        return ProfileUnavailable("not_configured")
    try:
        client = entra._client(cfg, secret)
        object_id = _object_id(client, user_id, email, cfg.tenant_id)
        if not isinstance(object_id, str):
            return object_id
        try:
            profile = client.get_org_profile(object_id)
        except GraphNotFound:
            return ProfileGone()
    except GraphUnavailable as exc:
        return ProfileUnavailable(exc.code, MISSING_SCOPE["entra"] if exc.code == "permission_missing" else None)
    if not profile.account_enabled:
        return ProfileGone()
    return clean_profile(
        profile.id,
        unit_path=[profile.department] if profile.department else None,
        manager=profile.manager_mail or profile.manager_upn,
        title=profile.job_title,
        name=profile.display_name,
    )
