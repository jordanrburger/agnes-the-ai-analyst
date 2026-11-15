from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints

from app.api.admin_directory_sync import require_directory_sync
from app.auth.access import require_admin
from app.auth.directory_sync import hr_sweep, source_admin
from src.audit_helpers import log_safe
from src.directory.sources.hr import HR_KINDS, SCIM_KIND, HrError
from src.repositories import directory_hr_repo

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

RESOURCE = "directory"
SourceKind = Literal["hris:workday", "hris:personio", "scim"]
SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


def _gate() -> None:
    from app.api.directory import require_directory
    from app.api.people_gate import require_people

    require_people()
    require_directory()


class DirectorySourceCreate(BaseModel):
    """A new HR or SCIM source. `name` is the source's name in the source order (lowercase letters, digits and hyphens). The other fields depend on `kind`: Workday needs `base_url` (the tenant's web services host), `tenant` and `username` (the Integration System User, `name@tenant`); Personio needs `client_id` and may set `company_id`, `delivery` and `daily_check_at`; SCIM needs nothing more. `secret` is the Integration System User's password or Personio's client secret; it is stored in the vault and never returned."""

    name: SourceName
    kind: SourceKind
    base_url: str | None = Field(
        default=None,
        max_length=300,
        description="HTTPS address of the vendor's API; Workday requires it, Personio defaults to its public API.",
    )
    tenant: str | None = Field(default=None, max_length=120, description="Workday tenant name.")
    username: str | None = Field(
        default=None, max_length=200, description="Workday Integration System User, written `name@tenant`."
    )
    client_id: str | None = Field(default=None, max_length=200, description="Personio API client id.")
    company_id: str | None = Field(
        default=None,
        max_length=60,
        description="Personio company id; when set, a webhook delivery for another company is refused.",
    )
    interval_minutes: int | None = Field(
        default=None, ge=5, le=10080, description="Workday only: minutes between reads, 360 when unset."
    )
    delivery: Literal["webhook", "daily"] | None = Field(
        default=None,
        description="Personio only: `webhook` (signed webhooks plus a daily check, the default) or `daily` (the daily check only).",
    )
    daily_check_at: str | None = Field(
        default=None, max_length=5, description="Personio only: the UTC time of the daily check, `03:00` when unset."
    )
    show_future_hires: bool | None = Field(
        default=None, description="Show people before their start date; off when unset."
    )
    request_budget: int | None = Field(default=None, ge=10, le=1000000, description="Most requests one read may use.")
    rank: int | None = Field(default=None, ge=1)
    secret: str | None = Field(
        default=None, max_length=4000, description="Write-only; see `PUT /sources/{name}/secret`."
    )


class DirectorySourceConfig(BaseModel):
    name: str
    kind: str
    base_url: str | None = None
    tenant: str | None = None
    username: str | None = None
    client_id: str | None = None
    company_id: str | None = None
    interval_minutes: int | None = None
    delivery: str | None = None
    daily_check_at: str | None = None
    show_future_hires: bool = False
    request_budget: int | None = None
    secret_set: bool = Field(description="Whether the vault holds the client secret or password.")
    webhook_secret_set: bool = Field(description="Whether the vault holds the webhook signing secret.")
    rank: int | None = None
    row_count: int = 0
    last_sweep_at: datetime | None = None
    last_check_at: datetime | None = None
    last_error: str | None = None
    last_error_message: str | None = None
    missing_scope: str | None = None
    unmatched: int = 0
    webhook_id: str | None = None
    webhook_registered_at: datetime | None = None
    last_event_at: datetime | None = None
    last_ping_at: datetime | None = None
    events_24h: dict[str, int] = Field(
        default_factory=dict,
        description="Webhook deliveries of the last 24 hours: `accepted`, `duplicate`, `ignored` and `rejected` (refused for a bad signature, a stale timestamp, a wrong company or a malformed body, counted across all workers).",
    )
    scim_users: int | None = Field(
        default=None, description="SCIM sources: how many users the identity provider pushed."
    )
    scim_endpoint: str | None = Field(
        default=None, description="SCIM sources: the base URL to give the identity provider."
    )


class DirectorySourceSecret(BaseModel):
    secret: str = Field(
        min_length=1, max_length=4000, description="The Integration System User password or the Personio client secret."
    )


class DirectorySourceSecretSet(BaseModel):
    name: str
    secret_set: bool


class TestedPerson(BaseModel):
    key: str
    name: str | None = None
    email: str | None = None
    title: str | None = None
    unit: list[str] | None = None
    status: str
    start_date: str | None = None
    end_date: str | None = None


class TestError(BaseModel):
    code: str
    message: str | None = None
    missing_scope: str | None = None


class DirectorySourceTest(BaseModel):
    name: str
    kind: str
    ok: bool
    people: list[TestedPerson] = Field(
        default_factory=list, description="Up to five people read from the source; nothing is stored."
    )
    requests: int = 0
    error: TestError | None = Field(
        default=None,
        description="When `ok` is false: the vendor's own error text in `message`, and the permission to grant in `missing_scope`.",
    )
    scim_users: int | None = None
    scim_endpoint: str | None = None


class DirectorySourceSweep(BaseModel):
    name: str
    kind: str
    read: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    unmatched: int = 0
    gone: int = 0
    departed: int = 0
    failed: int = 0
    blocked: int = 0
    full: bool = False
    timed_out: bool = False
    missing_scope: str | None = None
    message: str | None = None


class ScimTokenIn(BaseModel):
    expires_in_days: int = Field(default=365, ge=1, le=730)


class ScimTokenOut(BaseModel):
    source: str
    token: str = Field(description="The bearer token; shown once and never retrievable again.")
    token_id: str
    scope: str
    expires_at: datetime
    scim_endpoint: str = Field(description="Base URL to give the identity provider as the SCIM connector URL.")
    note: str


class DirectoryWebhookRegistered(BaseModel):
    name: str
    webhook_id: str
    url: str
    is_delivered: bool | None = None
    status_code: int | None = None
    message: str | None = None


def _hr_source_or_404(name: str, kinds: tuple[str, ...] = (*HR_KINDS, SCIM_KIND)) -> dict[str, Any]:
    header = directory_hr_repo().header(name)
    if header is None or header["kind"] not in kinds:
        raise source_admin.invalid("directory_source_not_found", f"No source named {name!r} of this kind.", status=404)
    return header


def config_out(name: str) -> DirectorySourceConfig:
    repo = directory_hr_repo()
    header = repo.header(name) or {}
    config = source_admin.config_of(name) or {"name": name, "kind": header.get("kind", "")}
    kind = config["kind"]
    out: dict[str, Any] = {k: config.get(k) for k in DirectorySourceConfig.model_fields if k in config}
    out.update(source_admin.secret_state(name))
    out["kind"] = kind
    if kind != "hris:workday":
        out["interval_minutes"] = None
        out["tenant"] = None
        out["username"] = None
    if kind != "hris:personio":
        out["delivery"] = None
        out["daily_check_at"] = None
        out["client_id"] = None
        out["company_id"] = None
    out.update(
        rank=header.get("rank"),
        row_count=header.get("row_count") or 0,
        last_sweep_at=header.get("last_sweep_at"),
        last_check_at=header.get("last_check_at"),
        last_error=header.get("last_error"),
        last_error_message=header.get("last_error_detail"),
        missing_scope=header.get("missing_scope"),
        unmatched=repo.unmatched_count(name),
        webhook_id=header.get("webhook_id"),
        webhook_registered_at=header.get("webhook_registered_at"),
        last_event_at=header.get("last_event_at"),
        last_ping_at=header.get("last_ping_at"),
    )
    if kind == "hris:personio":
        from app.api.directory_webhooks import rejection_count

        out["events_24h"] = {**repo.event_counts(name), "rejected": rejection_count(name)}
    if kind == SCIM_KIND:
        from src.repositories import directory_scim_repo

        out["scim_users"] = directory_scim_repo().count(name)
        out["scim_endpoint"] = source_admin.scim_endpoint()
    return DirectorySourceConfig(**out)


@router.post("/sources", response_model=DirectorySourceConfig, status_code=201)
def add_directory_source(
    body: DirectorySourceCreate, user: dict = Depends(require_admin), _g: None = Depends(_gate)
) -> DirectorySourceConfig:
    """Add an HR system (`hris:workday`, `hris:personio`) or a SCIM endpoint (`scim`) as a directory source. The settings are written to `directory.sources.<name>` in the instance configuration, read on every call; `secret`, when sent, goes to the vault and is never returned (set or replace it later with `PUT /sources/{name}/secret`). A new HR source goes first in the source order, a SCIM source last; reorder with `PATCH /sources/{source}`. Nothing is read until you `test` or `sweep` it or the schedule runs, which needs `directory.sync.enabled`. `422 directory_source_invalid` names the field to fix; `409 directory_source_exists` for a name that is taken; `409 vault_not_ready` when the instance cannot store secrets. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    values = body.model_dump(exclude={"name", "secret"}, exclude_none=True)
    source_admin.create_source(body.name, values, body.secret)
    log_safe(
        user_id=user.get("id"),
        action="directory.source_add",
        resource=RESOURCE,
        params={"source": body.name, "kind": body.kind, "fields": sorted(values), "secret_set": bool(body.secret)},
    )
    return config_out(body.name)


@router.get("/sources/{source}", response_model=DirectorySourceConfig)
def get_directory_source(
    source: SourceName = Path(description="Name of the HR or SCIM source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectorySourceConfig:
    """One HR or SCIM source: its settings, whether its secrets are set (never the secrets), when it last read and the last error in the vendor's own words, and for Personio the webhook and the deliveries of the last 24 hours (`accepted`, `duplicate`, `ignored`), for SCIM the endpoint and how many users were pushed. `404 directory_source_not_found` for any other source. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source)
    return config_out(source)


@router.put("/sources/{source}/secret", response_model=DirectorySourceSecretSet)
def set_directory_source_secret(
    body: DirectorySourceSecret,
    source: SourceName = Path(description="Name of the Workday or Personio source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectorySourceSecretSet:
    """Set or replace the secret of a Workday or Personio source: the Integration System User's password or Personio's client secret. Write-only: it goes to the vault, no route returns it. `404 directory_source_not_found` for a source that is not an HR source; `409 vault_not_ready` when the instance cannot store secrets. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source, HR_KINDS)
    source_admin.store_secret(source, body.secret)
    log_safe(user_id=user.get("id"), action="directory.source_secret", resource=RESOURCE, params={"source": source})
    return DirectorySourceSecretSet(name=source, secret_set=True)


def test_result(name: str) -> DirectorySourceTest:
    header = _hr_source_or_404(name)
    kind = header["kind"]
    if kind == SCIM_KIND:
        from src.repositories import directory_scim_repo

        return DirectorySourceTest(
            name=name,
            kind=kind,
            ok=True,
            scim_users=directory_scim_repo().count(name),
            scim_endpoint=source_admin.scim_endpoint(),
        )
    try:
        found = hr_sweep.test_source(name)
    except HrError as error:
        return DirectorySourceTest(
            name=name,
            kind=kind,
            ok=False,
            error=TestError(code=error.code, message=error.detail, missing_scope=error.missing_scope),
        )
    except Exception as exc:
        from app.auth.directory_sync import retry

        if isinstance(exc, retry.OutOfTime):
            cause = getattr(exc, "cause", None)
            return DirectorySourceTest(
                name=name,
                kind=kind,
                ok=False,
                error=TestError(code=getattr(cause, "code", "rate_limited"), message=getattr(cause, "detail", None)),
            )
        raise
    return DirectorySourceTest(
        name=name, kind=kind, ok=True, people=[TestedPerson(**p) for p in found["people"]], requests=found["requests"]
    )


@router.post("/sources/{source}/test", response_model=DirectorySourceTest)
async def test_directory_source(
    source: SourceName = Path(description="Name of the HR or SCIM source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectorySourceTest:
    """Try a source without storing anything: read five people from the HR system and answer them with their status and dates, or on failure answer `ok: false` with the vendor's own error text (`error.message`), the error code and the permission to grant (`error.missing_scope`). A SCIM source answers its endpoint and how many users were pushed. Answers `200` either way; `404 directory_source_not_found` for an unknown source. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    result = await run_in_threadpool(test_result, source)
    log_safe(
        user_id=user.get("id"),
        action="directory.source_test",
        resource=RESOURCE,
        params={
            "source": source,
            "kind": result.kind,
            "ok": result.ok,
            "error": result.error.code if result.error else None,
        },
    )
    return result


@router.post("/sources/{source}/sweep", response_model=DirectorySourceSweep)
async def sweep_directory_source(
    source: SourceName = Path(description="Name of the HR source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(require_directory_sync),
) -> DirectorySourceSweep:
    """Read an HR source in full now, outside the schedule (Personio: the daily check): everyone is read, new people are added, renames, leavers, leave and future hires are followed, people no longer listed become leavers, and people are paired by employee id, then work email, then alias; ambiguous ones wait under Review > Unmatched. Answers how many people were read, created, updated, left unchanged, no longer found (`gone`) and failed; a failure carries the vendor's words in `message`, and a missing permission is `blocked` with `missing_scope`. `404 directory_source_not_found` for a source that is not an HR source. While the People section is off it answers `409 people_disabled`, and while `directory.sync.enabled` is off `409 directory_sync_off`."""
    header = _hr_source_or_404(source, HR_KINDS)
    tally = await run_in_threadpool(hr_sweep.sweep_source, source, force_full=True, budget_seconds=80.0)
    result = DirectorySourceSweep(
        name=source,
        kind=header["kind"],
        **{
            k: tally.get(k) or 0
            for k in ("read", "created", "updated", "unchanged", "unmatched", "gone", "departed", "failed", "blocked")
        },
        full=bool(tally.get("full")),
        timed_out=bool(tally.get("timed_out")),
        missing_scope=tally.get("missing_scope"),
        message=tally.get("message"),
    )
    log_safe(
        user_id=user.get("id"),
        action="directory.sweep",
        resource=RESOURCE,
        params={
            "source": source,
            "kind": header["kind"],
            "trigger": "admin",
            "read": result.read,
            "failed": result.failed,
        },
    )
    return result


@router.post("/sources/{source}/scim-token", response_model=ScimTokenOut, status_code=201)
def issue_scim_token(
    body: ScimTokenIn | None = None,
    source: SourceName = Path(description="Name of the SCIM source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> ScimTokenOut:
    """Issue the bearer token an identity provider uses at this SCIM source's endpoint (`scim_endpoint`, the SCIM connector URL). The token is shown once and cannot be read again; issuing a new one revokes the earlier one of this source. It belongs to a service account made for the source and works at `/scim/v2` only, for this source only. `expires_in_days` is 365 unless set (1 to 730). `404 directory_source_not_found` for a source that is not a SCIM source. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source, (SCIM_KIND,))
    issued = source_admin.issue_scim_token(source, (body or ScimTokenIn()).expires_in_days)
    log_safe(
        user_id=user.get("id"),
        action="directory.scim_token_issue",
        resource=RESOURCE,
        params={"source": source, "token_id": issued["token_id"], "expires_at": issued["expires_at"].isoformat()},
    )
    return ScimTokenOut(
        source=source,
        token=issued["token"],
        token_id=issued["token_id"],
        scope=issued["scope"],
        expires_at=issued["expires_at"],
        scim_endpoint=source_admin.scim_endpoint(),
        note="Shown once. Give it to the identity provider as the secret token of the SCIM connector.",
    )


@router.post("/sources/{source}/webhook", response_model=DirectoryWebhookRegistered, status_code=201)
async def register_directory_webhook(
    source: SourceName = Path(description="Name of the Personio source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectoryWebhookRegistered:
    """Register Agnes's receiver with Personio for this source (needs the client credentials to carry `personio:webhooks:write`): Personio is given `server.public_url` plus `/api/directory/sources/{name}/webhook` and the eight person and employment events, and returns the signing secret once, which goes straight to the vault. Then Personio is asked to ping the receiver and the answer (`is_delivered`, `status_code`) is returned. `422 webhook_unreachable` when Personio refuses the address (not HTTPS, or a private host): set `delivery` to `daily` instead. `409 webhook_exists` when one is registered, `409 public_url_missing` without `server.public_url`, `409 secret_missing` without the client secret. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source, ("hris:personio",))

    def work() -> DirectoryWebhookRegistered:
        try:
            registered = source_admin.register_webhook(source)
        except HrError as error:
            if error.code == "request_rejected":
                raise source_admin.invalid(
                    "webhook_unreachable",
                    "This instance cannot be reached from the internet, or Personio refused the address"
                    + (f" ({error.detail})" if error.detail else "")
                    + "; use the daily check.",
                ) from error
            raise _hr_http(error) from error
        try:
            pinged = source_admin.ping_webhook(source)
        except (HrError, HTTPException) as error:
            return DirectoryWebhookRegistered(
                name=source,
                webhook_id=registered["webhook_id"],
                url=registered["url"],
                message=str(getattr(error, "detail", error)),
            )
        return DirectoryWebhookRegistered(
            name=source,
            webhook_id=registered["webhook_id"],
            url=registered["url"],
            is_delivered=pinged["is_delivered"],
            status_code=pinged["status_code"],
        )

    result = await run_in_threadpool(work)
    log_safe(
        user_id=user.get("id"),
        action="directory.webhook_register",
        resource=RESOURCE,
        params={"source": source, "webhook_id": result.webhook_id},
    )
    return result


@router.delete("/sources/{source}/webhook", status_code=204)
async def remove_directory_webhook(
    source: SourceName = Path(description="Name of the Personio source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> Response:
    """Delete the webhook Agnes registered with Personio for this source and the stored signing secret; later deliveries get `401`. The daily check keeps working. Answers `204` whether or not one was registered. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source, ("hris:personio",))

    def work() -> bool:
        try:
            return source_admin.remove_webhook(source)
        except HrError as error:
            raise _hr_http(error) from error

    removed = await run_in_threadpool(work)
    log_safe(
        user_id=user.get("id"),
        action="directory.webhook_remove",
        resource=RESOURCE,
        params={"source": source, "removed": removed},
    )
    return Response(status_code=204)


def _hr_http(error: HrError) -> HTTPException:
    status = 409 if error.code in ("secret_missing", "not_configured") else 502
    return HTTPException(
        status_code=status,
        detail={"error": error.code, "message": error.detail or error.code, "missing_scope": error.missing_scope},
    )


class DirectoryWebhookRotated(BaseModel):
    name: str
    webhook_id: str
    rotated: bool = True


class DirectoryWebhookPing(BaseModel):
    name: str
    webhook_id: str | None = None
    is_delivered: bool
    status_code: int | None = None


class DirectoryWebhookRedeliverIn(BaseModel):
    since: datetime = Field(description="Resend events that happened at or after this time; at most 30 days back.")


class DirectoryWebhookRedelivered(BaseModel):
    name: str
    webhook_id: str
    redelivery_id: str | None = None
    total: int | None = Field(default=None, description="How many events Personio resends; duplicates are absorbed.")


@router.post("/sources/{source}/webhook/rotate", response_model=DirectoryWebhookRotated)
async def rotate_directory_webhook(
    source: SourceName = Path(description="Name of the Personio source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectoryWebhookRotated:
    """Rotate the webhook signing secret of a Personio source: Personio makes a new secret, which is stored in the vault at once and never returned. For 7 days Personio signs with both the old and the new secret (two entries in the signature header), so no delivery is refused during the switch. `409 webhook_missing` when no webhook is registered. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source, ("hris:personio",))

    def work() -> str:
        try:
            return source_admin.rotate_webhook(source)
        except HrError as error:
            raise _hr_http(error) from error

    webhook_id = await run_in_threadpool(work)
    log_safe(
        user_id=user.get("id"),
        action="directory.webhook_rotate",
        resource=RESOURCE,
        params={"source": source, "webhook_id": webhook_id},
    )
    return DirectoryWebhookRotated(name=source, webhook_id=webhook_id)


@router.post("/sources/{source}/webhook/ping", response_model=DirectoryWebhookPing)
async def ping_directory_webhook(
    source: SourceName = Path(description="Name of the Personio source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectoryWebhookPing:
    """Ask Personio to send a ping to this source's receiver and answer whether it was delivered (`is_delivered`, `status_code`); the time of the ping is kept as `last_ping_at`. `409 webhook_missing` when no webhook is registered. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source, ("hris:personio",))

    def work() -> dict[str, Any]:
        try:
            return source_admin.ping_webhook(source)
        except HrError as error:
            raise _hr_http(error) from error

    result = await run_in_threadpool(work)
    log_safe(
        user_id=user.get("id"), action="directory.webhook_ping", resource=RESOURCE, params={"source": source, **result}
    )
    return DirectoryWebhookPing(name=source, **result)


@router.post("/sources/{source}/webhook/redeliver", response_model=DirectoryWebhookRedelivered)
async def redeliver_directory_webhook(
    body: DirectoryWebhookRedeliverIn,
    source: SourceName = Path(description="Name of the Personio source."),
    user: dict = Depends(require_admin),
    _g: None = Depends(_gate),
) -> DirectoryWebhookRedelivered:
    """Ask Personio to resend the events since `since` (at most 30 days back; Personio resends up to 100 per request and 500 an hour). Events already applied are absorbed as duplicates, so nothing changes twice. `422 since_too_old` beyond 30 days; `409 webhook_missing` when no webhook is registered. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _hr_source_or_404(source, ("hris:personio",))

    def work() -> dict[str, Any]:
        try:
            return source_admin.redeliver_webhook(source, body.since)
        except HrError as error:
            raise _hr_http(error) from error

    result = await run_in_threadpool(work)
    log_safe(
        user_id=user.get("id"),
        action="directory.webhook_redeliver",
        resource=RESOURCE,
        params={"source": source, "since": body.since.isoformat(), "total": result["total"]},
    )
    return DirectoryWebhookRedelivered(name=source, **result)
