from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.auth.access import require_admin_not_agent_token
from app.auth.dependencies import (
    get_optional_user,
    non_interactive_credential_kind,
    request_credential_token,
    require_session_token,
)
from app.auth.elevation import admin_reach
from app.auth.jwt import verify_token_allow_expired
from app.auth.session_principal import PRINCIPAL_TYPES
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.knowledge_import import service, settings
from src.knowledge_import.inventory import INVENTORY_KIND, STAGE_NAMES
from src.knowledge_import.run import switch_problem
from src.repositories import knowledge_imports_repo, system_secrets_repo
from src.repositories.knowledge_imports_pg import RUN_KIND, ImportConflict

router = APIRouter(prefix="/api/knowledge-imports", tags=["knowledge-imports"])

LANDING = "/artifacts"
EVIDENCE_CHUNK = 1 << 20

MESSAGES: dict[str, str] = {
    "allowed_site_missing": "Set the allowed Confluence site in Instance settings, Integrations, before connecting.",
    "client_id_missing": "Set the Confluence OAuth client id in Instance settings, Integrations, to use OAuth.",
    "client_secret_missing": "Set the Confluence OAuth client secret to use OAuth.",
    "public_url_unset": "The server's public URL is not set, so Atlassian has nowhere to send you back.",
    "inventory_running": "An inventory is running. Wait for it or cancel it before connecting again.",
    "import_open": "Another import is already open. Close it first.",
    "state_invalid": "The connect request is invalid or expired. Start again.",
    "flow_consumed": "The connect request was already used or expired. Start again.",
    "session_mismatch": "The connect request does not match your session. Start again.",
    "config_changed": "The OAuth settings changed while you were connecting. Start again.",
    "site_not_allowed": "That Confluence site is not the one this instance may connect to.",
    "site_invalid": "Enter the site as https://name.atlassian.net.",
    "email_invalid": "Enter the email address of the Atlassian account that owns the API token.",
    "token_invalid": "Enter the API token without spaces.",
    "credentials_rejected": "Atlassian rejected that email and API token.",
    "unreachable": "Atlassian could not be reached. Try again.",
    "token_exchange_failed": "Atlassian refused the authorization. Start again.",
    "import_changed": "The import changed or was closed while you were connecting. Start again.",
    "denied": "Authorization was declined at Atlassian.",
    "missing_code": "Atlassian sent you back without a code. Start again.",
    "forbidden": "Only a signed-in admin can connect Confluence.",
    "import_closed": "This import is closed. Start a new one.",
    "reconnect_required": "Reconnect Confluence before starting an inventory.",
    "not_connected": "Connect Confluence before starting an inventory.",
    "not_running": "There is no running inventory to cancel.",
    "run_active": "A Space import is already running. Wait for it or stop it first.",
    "run_not_running": "That Space import is not running.",
    "inventory_required": "Run the inventory to the end before importing a Space.",
    "space_unknown": "That Space is not in the inventory.",
    "nothing_imported": "This Space has no imported artifacts to import again.",
    "artifacts_not_trashed": "Move every artifact imported from this Space to the trash before importing it again.",
    "space_personal": "Personal Spaces are not imported.",
    "artifacts_trashed": "Some artifacts an earlier import of this Space made are in the trash. Restore them, or delete them from the trash for good, and run the import again.",
    "plan_required": "Check the plan of this Space before importing it.",
    "plan_unknown": "That plan is not available any more. Check the plan again.",
    "already_imported": "This Space is already imported. Run the import again to continue it, or trash what was imported and check the plan again.",
    "source_changed": "The Space changed after the plan was checked. Check the plan again.",
    "too_many_members": "A Space in this plan would hold more than 1,000 items. This import does not handle that yet.",
    "nothing_to_import": "Nothing in this Space can be imported.",
    "plan_invalid": "The stored plan is not valid. Check the plan again.",
    "confluence_import_disabled": "The Confluence import is turned off.",
    "artifact_knowledge_spaces_disabled": "Turn on Artifact knowledge spaces to import pages.",
    "artifact_space_reader_disabled": "Turn on the Space reader to import pages.",
    "verify_needs_import": "Import this Space before verifying it.",
}

PROGRESS_KEYS = (
    "stage",
    "done",
    "not_covered",
    "forbidden",
    "stage_counts",
    "requests",
    "rate_limit",
    "wait_until",
    "capped",
    "started_at",
)


class KnowledgeImport(BaseModel):
    id: str
    source: str
    state: str
    auth_kind: str | None = None
    cloud_id: str | None = None
    site_url: str | None = None
    connected_account: str | None = None
    scopes: str | None = None
    progress: dict[str, Any] | None = None
    report: dict[str, Any] | None = None
    error: str | None = None
    created_by: str | None = None
    connected_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    closed_at: str | None = None


class KnowledgeImportRunStart(BaseModel):
    space_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    fresh: bool = False
    plan_id: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9-]+$")


class PlanStart(BaseModel):
    space_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    fresh: bool = False


class VerificationStart(BaseModel):
    space_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class RunArtifact(BaseModel):
    id: str
    root_page_id: str
    ordinal: int
    title: str
    role: str = "artifact"
    parent_key: str | None = None
    position: int = 0
    synthetic: bool = False
    state: str
    artifact_id: str | None = None
    artifact_trashed: bool = False
    error: str | None = None
    notes: dict[str, Any] | None = None


class KnowledgeImportRun(BaseModel):
    id: str
    import_id: str
    space_id: str
    mode: str = "import"
    bound_plan_id: str | None = None
    verified_import_run_id: str | None = None
    state: str
    phase: str
    error: str | None = None
    cancel_requested: bool = False
    progress: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    artifacts: list[RunArtifact] = []
    created_at: str | None = None
    updated_at: str | None = None
    finished_at: str | None = None


class KnowledgeImportRunList(BaseModel):
    runs: list[KnowledgeImportRun]


class NdjsonResponse(StreamingResponse):
    media_type = "application/x-ndjson"


class InventoryReport(BaseModel):
    id: str
    state: str
    error: str | None = None
    progress: dict[str, Any] | None = None
    report: dict[str, Any] | None = None


class SetupStatus(BaseModel):
    allowed_site: str | None = None
    allowed_site_set: bool
    client_id_set: bool
    client_secret_set: bool
    public_url_set: bool


class KnowledgeImportList(BaseModel):
    setup: SetupStatus
    imports: list[KnowledgeImport]


class ConnectStart(BaseModel):
    authorize_url: str


class TokenConnect(BaseModel):
    site: str = Field(max_length=300)
    email: str = Field(max_length=300)
    api_token: str = Field(max_length=4096)


class ClientSecretStatus(BaseModel):
    is_set: bool


class ClientSecretBody(BaseModel):
    value: str = Field(max_length=4096)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _progress(row: dict[str, Any], counts: dict[str, int] | None) -> dict[str, Any] | None:
    stored = row["progress"]
    if not isinstance(stored, dict) and counts is None:
        return None
    out: dict[str, Any] = {key: stored[key] for key in PROGRESS_KEYS if isinstance(stored, dict) and key in stored}
    out["stages"] = list(STAGE_NAMES)
    if counts is not None:
        out["counts"] = counts
    return out


def _public(row: dict[str, Any], counts: dict[str, int] | None = None) -> KnowledgeImport:
    return KnowledgeImport(
        id=row["id"],
        source=row["source"],
        state=row["state"],
        auth_kind=row["auth_kind"],
        cloud_id=row["cloud_id"],
        site_url=row["site_url"],
        connected_account=row["connected_account"],
        scopes=row["scopes"],
        progress=_progress(row, counts),
        report=row["report"],
        error=row["error"],
        created_by=row["created_by"],
        connected_at=_iso(row["connected_at"]),
        created_at=_iso(row["created_at"]),
        updated_at=_iso(row["updated_at"]),
        closed_at=_iso(row["closed_at"]),
    )


RUN_PROGRESS_KEYS = (
    "phase",
    "detail",
    "total",
    "completed",
    "failed",
    "current",
    "in_flight",
    "concurrency",
    "requests",
    "request_total",
    "timings",
    "gaps",
)
RUN_REPORT_KEYS = (
    "excluded",
    "excluded_total",
    "stripped_macros",
    "attachments_skipped",
    "attachments_inferred",
    "attachments_dropped",
    "revisions_missing",
    "counters",
    "incomplete",
    "partial",
    "links_left",
)


def _run_result(row: dict[str, Any]) -> dict[str, Any] | None:
    if row.get("mode") == "verify":
        return row.get("result") if isinstance(row.get("result"), dict) else None
    stored = row.get("plan")
    if not isinstance(stored, dict):
        return None
    top = next(
        (
            a
            for a in row.get("artifacts") or []
            if a.get("parent_key") is None
            and a.get("role") == "space"
            and a.get("state") == "done"
            and a.get("artifact_id")
            and not a.get("artifact_trashed")
        ),
        None,
    )
    return {
        "summary": stored.get("summary"),
        "refused": stored.get("refused"),
        "top_space": {"artifact_id": top["artifact_id"], "title": top["title"]} if top else None,
        "space": stored.get("space"),
        "strip_macros": bool(stored.get("strip_macros")),
        "skipped": stored.get("skipped") or [],
        "skipped_total": stored.get("skipped_total") or 0,
        "incomplete": stored.get("incomplete") or {},
        "notes": stored.get("notes") or [],
    }


def _run_public(row: dict[str, Any]) -> KnowledgeImportRun:
    stored = row.get("progress") if isinstance(row.get("progress"), dict) else {}
    return KnowledgeImportRun(
        id=row["id"],
        import_id=row["import_id"],
        space_id=row["space_id"],
        mode=row.get("mode") or "import",
        bound_plan_id=row.get("bound_plan_id"),
        verified_import_run_id=row.get("verified_import_run_id"),
        state=row["state"],
        phase=row["phase"],
        error=row["error"],
        cancel_requested=row["cancel_requested_at"] is not None,
        progress={key: stored[key] for key in RUN_PROGRESS_KEYS if key in stored} if stored else None,
        result=_run_result(row),
        artifacts=[
            RunArtifact(
                id=a["id"],
                root_page_id=a["root_page_id"],
                ordinal=a["ordinal"],
                title=a["title"],
                role=a.get("role") or "artifact",
                parent_key=a.get("parent_key"),
                position=a.get("position") or 0,
                synthetic=bool(a.get("synthetic")),
                state=a["state"],
                artifact_id=a["artifact_id"],
                artifact_trashed=bool(a.get("artifact_trashed")),
                error=a["error"],
                notes={k: a["report"][k] for k in RUN_REPORT_KEYS if k in a["report"]}
                if isinstance(a.get("report"), dict)
                else None,
            )
            for a in row.get("artifacts") or []
        ],
        created_at=_iso(row["created_at"]),
        updated_at=_iso(row["updated_at"]),
        finished_at=_iso(row["finished_at"]),
    )


def _require_on() -> None:
    from src.artifacts.page_tree import enabled

    if not enabled():
        raise HTTPException(
            status_code=404,
            detail={"error": "confluence_import_disabled", "message": "The Confluence import is turned off."},
        )


def _refuse(code: str, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, "message": MESSAGES.get(code, code)})


def _session_hash(request: Request) -> str | None:
    token = request_credential_token(request)
    payload = verify_token_allow_expired(token) if token else None
    jti = (payload or {}).get("jti")
    if not isinstance(jti, str) or not jti:
        return None
    return hashlib.sha256(jti.encode()).hexdigest()


@router.get("", response_model=KnowledgeImportList)
def list_imports(user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImportList:
    _require_on()
    repo = knowledge_imports_repo()
    status = settings.status()
    site = settings.allowed_site()
    return KnowledgeImportList(
        setup=SetupStatus(allowed_site=site or None, **status),
        imports=[
            _public(r, repo.item_counts(r["id"]) if r["state"] != "closed" else None) for r in repo.list_imports()
        ],
    )


@router.post("", response_model=ConnectStart, status_code=202)
def start_connect(
    request: Request,
    user: dict = Depends(require_admin_not_agent_token),
    _session: dict = Depends(require_session_token),
) -> ConnectStart:
    _require_on()
    session_hash = _session_hash(request)
    if session_hash is None:
        raise _refuse("session_mismatch", 403)
    try:
        url = service.start_oauth(user_id=user["id"], session_hash=session_hash)
    except service.ConnectError as exc:
        raise _refuse(exc.code) from None
    return ConnectStart(authorize_url=url)


@router.post("/token", response_model=KnowledgeImport)
def connect_with_token(
    body: TokenConnect,
    user: dict = Depends(require_admin_not_agent_token),
    _session: dict = Depends(require_session_token),
) -> KnowledgeImport:
    _require_on()
    try:
        row = service.connect_token(user_id=user["id"], site=body.site, email=body.email, api_token=body.api_token)
    except service.ConnectError as exc:
        log_safe(
            user_id=user["id"],
            action="knowledge_import.connect_refused",
            resource="knowledge_import",
            params={"auth_kind": "token", "reason": exc.code},
        )
        raise _refuse(exc.code) from None
    log_safe(
        user_id=user["id"],
        action="knowledge_import.connect",
        resource=f"knowledge_import:{row['id']}",
        params={"auth_kind": "token"},
    )
    return _public(row)


def _landing(code: str) -> RedirectResponse:
    return RedirectResponse(url=f"{LANDING}?knowledge_import={code}", status_code=303)


def _refused_landing(user_id: str | None, code: str) -> RedirectResponse:
    log_safe(
        user_id=user_id,
        action="knowledge_import.connect_refused",
        resource="knowledge_import",
        params={"auth_kind": "oauth", "reason": code},
    )
    return _landing(code)


@router.get("/confluence/callback", response_class=RedirectResponse)
def confluence_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    user: dict | None = Depends(get_optional_user),
) -> RedirectResponse:
    _require_on()
    if user is None:
        return RedirectResponse(url=f"/login?next={LANDING}", status_code=303)
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not isinstance(user.get("id"), str):
        return _refused_landing(None, "forbidden")
    user_id = user["id"]
    session_hash = _session_hash(request)
    if non_interactive_credential_kind(request) is not None or session_hash is None or not admin_reach(user):
        return _refused_landing(user_id, "forbidden")
    if not state:
        return _refused_landing(user_id, "state_invalid")
    try:
        flow = service.claim_flow(state=state, user_id=user_id, session_hash=session_hash)
    except service.ConnectError as exc:
        return _refused_landing(user_id, exc.code)
    if error:
        return _refused_landing(user_id, "denied")
    if not code:
        return _refused_landing(user_id, "missing_code")
    try:
        row = service.complete_oauth(flow=flow, code=code)
    except service.ConnectError as exc:
        return _refused_landing(user_id, exc.code)
    log_safe(
        user_id=user_id,
        action="knowledge_import.connect",
        resource=f"knowledge_import:{row['id']}",
        params={"auth_kind": "oauth"},
    )
    return _landing("connected")


@router.get("/confluence/client-secret", response_model=ClientSecretStatus)
def client_secret_status(user: dict = Depends(require_admin_not_agent_token)) -> ClientSecretStatus:
    _require_on()
    return ClientSecretStatus(is_set=bool(settings.client_secret()))


@router.put("/confluence/client-secret", status_code=204)
def set_client_secret(body: ClientSecretBody, user: dict = Depends(require_admin_not_agent_token)) -> Response:
    _require_on()
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail={"error": "empty_secret", "message": "The secret is empty."})
    try:
        system_secrets_repo().upsert(settings.SECRET_NAME, value)
    except VaultKeyNotConfiguredError:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "vault_key_not_configured",
                "message": "Set AGNES_VAULT_KEY on the server before storing secrets.",
            },
        ) from None
    return Response(status_code=204)


@router.delete("/confluence/client-secret", status_code=204)
def clear_client_secret(user: dict = Depends(require_admin_not_agent_token)) -> Response:
    _require_on()
    system_secrets_repo().delete(settings.SECRET_NAME)
    return Response(status_code=204)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"error": "not_found", "message": "No such import."})


@router.get("/{import_id}", response_model=KnowledgeImport)
def get_import(import_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImport:
    _require_on()
    repo = knowledge_imports_repo()
    row = repo.get(import_id)
    if row is None:
        raise _not_found()
    return _public(row, repo.item_counts(import_id))


@router.get("/{import_id}/report", response_model=InventoryReport)
def get_report(import_id: str, user: dict = Depends(require_admin_not_agent_token)) -> InventoryReport:
    _require_on()
    repo = knowledge_imports_repo()
    row = repo.get(import_id)
    if row is None:
        raise _not_found()
    return InventoryReport(
        id=row["id"],
        state=row["state"],
        error=row["error"],
        progress=_progress(row, repo.item_counts(import_id)),
        report=row["report"],
    )


@router.post("/{import_id}/inventory", response_model=KnowledgeImport)
def start_inventory(import_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImport:
    _require_on()
    from app.worker.registry import job_max_attempts

    repo = knowledge_imports_repo()
    try:
        row = repo.start_inventory(import_id, max_attempts=job_max_attempts(INVENTORY_KIND))
    except ImportConflict as exc:
        raise _refuse(exc.code) from None
    if row is None:
        raise _not_found()
    return _public(row, repo.item_counts(import_id))


@router.post("/{import_id}/cancel", response_model=KnowledgeImport)
def cancel_inventory(import_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImport:
    _require_on()
    repo = knowledge_imports_repo()
    row, changed = repo.request_cancel(import_id)
    if row is None:
        raise _not_found()
    if not changed:
        raise _refuse("not_running")
    return _public(row, repo.item_counts(import_id))


@router.post("/{import_id}/runs", response_model=KnowledgeImportRun, status_code=202)
def start_run(
    import_id: str, body: KnowledgeImportRunStart, user: dict = Depends(require_admin_not_agent_token)
) -> KnowledgeImportRun:
    _require_on()
    problem = switch_problem()
    if problem is not None:
        raise _refuse(problem)
    from app.worker.registry import job_max_attempts

    repo = knowledge_imports_repo()
    try:
        row = repo.start_run(
            import_id,
            user_id=user["id"],
            space_id=body.space_id,
            max_attempts=job_max_attempts(RUN_KIND),
            fresh=body.fresh,
            plan_id=body.plan_id,
        )
    except ImportConflict as exc:
        raise _refuse(exc.code) from None
    if row is None:
        raise _not_found()
    log_safe(
        user_id=user["id"],
        action="knowledge_import.run_start",
        resource=f"knowledge_import:{import_id}",
        params={"run_id": row["id"], "space_id": body.space_id, "fresh": body.fresh},
    )
    return _run_public({**row, "artifacts": []})


@router.post("/{import_id}/plans", response_model=KnowledgeImportRun, status_code=202)
def start_plan(
    import_id: str, body: PlanStart, user: dict = Depends(require_admin_not_agent_token)
) -> KnowledgeImportRun:
    _require_on()
    problem = switch_problem()
    if problem is not None:
        raise _refuse(problem)
    from app.worker.registry import job_max_attempts

    repo = knowledge_imports_repo()
    try:
        row = repo.start_preview(
            import_id,
            user_id=user["id"],
            space_id=body.space_id,
            max_attempts=job_max_attempts(RUN_KIND),
            fresh=body.fresh,
        )
    except ImportConflict as exc:
        raise _refuse(exc.code) from None
    if row is None:
        raise _not_found()
    return _run_public({**row, "artifacts": []})


@router.post("/{import_id}/verifications", response_model=KnowledgeImportRun, status_code=202)
def start_verification(
    import_id: str, body: VerificationStart, user: dict = Depends(require_admin_not_agent_token)
) -> KnowledgeImportRun:
    _require_on()
    problem = switch_problem()
    if problem is not None:
        raise _refuse(problem)
    from app.worker.registry import job_max_attempts

    repo = knowledge_imports_repo()
    try:
        row = repo.start_verification(
            import_id, user_id=user["id"], space_id=body.space_id, max_attempts=job_max_attempts(RUN_KIND)
        )
    except ImportConflict as exc:
        raise _refuse(exc.code) from None
    if row is None:
        raise _not_found()
    log_safe(
        user_id=user["id"],
        action="knowledge_import.verify_start",
        resource=f"knowledge_import:{import_id}",
        params={"run_id": row["id"], "space_id": body.space_id, "import_run_id": row.get("verified_import_run_id")},
    )
    return _run_public({**row, "artifacts": []})


@router.get("/{import_id}/plans/{plan_id}", response_model=KnowledgeImportRun)
def get_plan(import_id: str, plan_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImportRun:
    _require_on()
    row = knowledge_imports_repo().get_run(import_id, plan_id)
    if row is None or row.get("mode") != "preview":
        raise _not_found()
    return _run_public(row)


@router.get("/{import_id}/runs", response_model=KnowledgeImportRunList)
def list_runs(import_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImportRunList:
    _require_on()
    repo = knowledge_imports_repo()
    if repo.get(import_id) is None:
        raise _not_found()
    return KnowledgeImportRunList(runs=[_run_public(r) for r in repo.list_runs(import_id)])


@router.get("/{import_id}/runs/{run_id}", response_model=KnowledgeImportRun)
def get_run(import_id: str, run_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImportRun:
    _require_on()
    row = knowledge_imports_repo().get_run(import_id, run_id)
    if row is None:
        raise _not_found()
    return _run_public(row)


@router.get(
    "/{import_id}/runs/{run_id}/evidence",
    response_class=NdjsonResponse,
    responses={200: {"content": {"application/x-ndjson": {"schema": {"type": "string"}}}}},
)
def get_evidence(import_id: str, run_id: str, user: dict = Depends(require_admin_not_agent_token)) -> NdjsonResponse:
    _require_on()
    from src.artifacts.service import service as artifacts_service
    from src.knowledge_import.verify import evidence_key

    row = knowledge_imports_repo().get_run(import_id, run_id)
    evidence = (row.get("result") or {}).get("evidence") if row and row.get("mode") == "verify" else None
    sha = evidence.get("sha256") if isinstance(evidence, dict) else None
    if not isinstance(sha, str):
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "No check results for this run."})
    store = artifacts_service().store
    key = evidence_key(import_id, run_id, sha)
    digest = hashlib.sha256()
    try:
        for block in store.iter_bytes(key, EVIDENCE_CHUNK):
            digest.update(block)
    except KeyError:
        digest = hashlib.sha256(b"missing")
    if digest.hexdigest() != sha:
        raise HTTPException(
            status_code=409,
            detail={"error": "evidence_unavailable", "message": "The stored check results are missing or changed."},
        )
    return NdjsonResponse(
        store.iter_bytes(key, EVIDENCE_CHUNK),
        headers={"Content-Disposition": f'attachment; filename="confluence-check-{run_id}.jsonl"'},
    )


@router.post("/{import_id}/runs/{run_id}/cancel", response_model=KnowledgeImportRun)
def cancel_run(import_id: str, run_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImportRun:
    _require_on()
    repo = knowledge_imports_repo()
    row, changed = repo.request_run_cancel(import_id, run_id)
    if row is None:
        raise _not_found()
    if not changed:
        raise _refuse("run_not_running")
    full = repo.get_run(import_id, run_id)
    return _run_public(full or {**row, "artifacts": []})


@router.post("/{import_id}/close", response_model=KnowledgeImport)
def close_import(import_id: str, user: dict = Depends(require_admin_not_agent_token)) -> KnowledgeImport:
    row, _changed = knowledge_imports_repo().close(import_id)
    if row is None:
        raise _not_found()
    return _public(row)
