from __future__ import annotations

import logging
import re
from datetime import UTC
from typing import TYPE_CHECKING

from connectors.bigquery.access import BqAccess, BqAccessError, BqProjects, BqQueryTimeout, get_bq_access
from src.source_access.credentials import get_valid_access_token, refreshed_access_token
from src.source_access.principal import PassthroughHuman, resolve_passthrough_human
from src.source_access.refusals import SourceAccessRefusal
from src.source_access.session_audience import claim_private

if TYPE_CHECKING:
    import pyarrow as pa
    from google.oauth2.credentials import Credentials

logger = logging.getLogger(__name__)

_CONNECTION = "bigquery"


class UserBqAccess(BqAccess):
    def __init__(
        self,
        projects: BqProjects,
        *,
        user_id: str,
        credential_generation: int,
        delegated_credentials: Credentials,
        person: PassthroughHuman | None = None,
        session_id: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(projects, **kwargs)
        self.user_id = user_id
        self.credential_generation = credential_generation
        self.delegated_credentials = delegated_credentials
        self.person = person
        self.session_id = session_id

    def client(self):
        return self._client_factory(self._projects)


def _renewing_credentials(user_id: str, token: str, generation: int, quota_project_id: str):
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials

    held: dict[str, Credentials] = {}

    def _renew(_request, scopes=None):
        try:
            fresh, expires_at = refreshed_access_token(
                user_id, _CONNECTION, generation=generation, stale_token=held["credentials"].token
            )
        except SourceAccessRefusal as refusal:
            raise RefreshError(refusal.reason) from refusal
        return fresh, expires_at.astimezone(UTC).replace(tzinfo=None)

    held["credentials"] = Credentials(token, refresh_handler=_renew, quota_project_id=quota_project_id)
    return held["credentials"]


def user_bq_access(user, *, session_id: str | None) -> BqAccess:
    human = resolve_passthrough_human(user)
    projects = get_bq_access().projects
    if not projects.billing:
        raise BqAccessError("not_configured", "BigQuery project not configured")
    token, generation = get_valid_access_token(human.user_id, connection_key=_CONNECTION)
    claim_private(session_id, human)

    from google.cloud import bigquery

    user_id = human.user_id
    credentials = _renewing_credentials(user_id, token, generation, projects.billing)

    def _client_factory(p: BqProjects):
        return bigquery.Client(project=p.billing, credentials=credentials)

    def _forbidden_duckdb_session(_p: BqProjects):
        raise SourceAccessRefusal("passthrough_path_unsupported", connection=_CONNECTION, user_id=user_id)

    return UserBqAccess(
        projects,
        user_id=user_id,
        credential_generation=generation,
        delegated_credentials=credentials,
        person=human,
        session_id=session_id,
        client_factory=_client_factory,
        duckdb_session_factory=_forbidden_duckdb_session,
    )


def _default_location() -> str | None:
    from app.instance_config import get_value

    value = get_value("data_source", "bigquery", "location")
    if not isinstance(value, str):
        return None
    return value.strip() or None


def query_timeout_s() -> float | None:
    from app.instance_config import get_value

    raw = get_value("data_source", "bigquery", "query_timeout_ms", default=600_000)
    try:
        ms = int(raw)
    except (TypeError, ValueError):
        return None
    return ms / 1000 if ms > 0 else None


def run_user_query_to_arrow(
    bq: BqAccess,
    sql: str,
    *,
    labels: dict[str, str] | None = None,
    query_parameters: list | None = None,
    max_bytes_billed: int | None = None,
    timeout_s: float | None = None,
    location: str | None = None,
) -> tuple[pa.Table, dict]:
    if not isinstance(bq, UserBqAccess):
        raise SourceAccessRefusal("passthrough_path_unsupported", connection=_CONNECTION)

    from google.cloud import bigquery

    client = bq.client()
    job_config = bigquery.QueryJobConfig(labels=labels or {}, query_parameters=query_parameters or [])
    if max_bytes_billed is not None:
        job_config.maximum_bytes_billed = int(max_bytes_billed)
    if timeout_s:
        job_config.job_timeout_ms = max(1, int(timeout_s * 1000))
    job = client.query(
        sql,
        job_config=job_config,
        location=location if location is not None else _default_location(),
        api_method="QUERY",
        timeout=timeout_s,
    )
    if timeout_s:
        try:
            rows = job.result(timeout=timeout_s)
        except TimeoutError:
            try:
                job.cancel()
            except Exception:  # noqa: BLE001
                logger.warning("BQ job %s could not be cancelled after its deadline", getattr(job, "job_id", None))
            raise BqQueryTimeout(timeout_s) from None
    else:
        rows = job.result()
    table = rows.to_arrow(create_bqstorage_client=False)
    if bq.person is not None:
        claim_private(bq.session_id, bq.person)
    return table, _job_info(client, job, location)


def _job_info(client, job, location: str | None) -> dict:
    job_id = getattr(job, "job_id", None)
    processed = getattr(job, "total_bytes_processed", None)
    billed = getattr(job, "total_bytes_billed", None)
    if job_id and (processed is None or billed is None):
        from google.api_core.exceptions import GoogleAPICallError

        try:
            loaded = client.get_job(job_id, location=getattr(job, "location", None) or location)
        except GoogleAPICallError:
            logger.warning("could not reload BQ job %s for its byte statistics", job_id)
        else:
            if processed is None:
                processed = getattr(loaded, "total_bytes_processed", None)
            if billed is None:
                billed = getattr(loaded, "total_bytes_billed", None)
    return {"bq_job_id": job_id, "bytes_scanned": processed, "bytes_billed": billed}


_UNAVAILABLE_REASONS = frozenset({"quotaExceeded", "rateLimitExceeded"})
_POLICY_COLUMN_RE = re.compile(r"on column ([A-Za-z0-9_\-.:$]{1,1024}?)\.?(?=[\s;,]|$)")
_DENIED_OBJECT_RE = re.compile(r"Access Denied: (?:Table|View|Dataset|Routine|Model) (\S{1,1024}?):\s")
_PROJECT_PERMISSION_RE = re.compile(
    r"'?bigquery\.(jobs|readsessions)\.create'? permission (?:in|for) "
    r"(?:project )?'?(?:projects/)?([A-Za-z0-9_\-.:]{1,256}?)'?\.?(?=[\s;,]|$)"
)
_QUOTA_PROJECT_RE = re.compile(
    r"(?:Caller does not have required permission to use project|"
    r"does not have serviceusage\.services\.use access to the Google Cloud project|"
    r"serviceusage\.services\.use'? denied on resource(?: project)?) "
    r"'?(?:projects/)?([A-Za-z0-9_\-.:]{1,256}?)'?\.?(?=[\s;,)]|$)"
)
_PROJECT_ROLE = {"jobs": "roles/bigquery.jobUser", "readsessions": "roles/bigquery.readSessionUser"}
_SERVICE_USAGE_ROLE = "roles/serviceusage.serviceUsageConsumer"
_SCOPE_INSUFFICIENT = "ACCESS_TOKEN_SCOPE_INSUFFICIENT"
_SCOPE_INSUFFICIENT_TEXT = "insufficient authentication scopes"
_SCOPE_HINT = (
    "Google refused this BigQuery read because the connection's access scope does not cover it. "
    "Ask your Agnes administrator; the scope Agnes requests is fixed, and connecting again only helps "
    "if you unticked the BigQuery box when you connected."
)
_NEUTRAL_HINT = "You do not have access to the requested data in the source. Ask its owner for access."
_MAX_CHAIN = 8


def _chain(exc: BaseException):
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen and len(seen) < _MAX_CHAIN:
        seen.add(id(cur))
        yield cur
        if cur.__cause__ is not None:
            cur = cur.__cause__
        elif cur.__suppress_context__:
            cur = None
        else:
            cur = cur.__context__


def _reasons_and_messages(exc) -> tuple[list[str], list[str]]:
    reasons: list[str] = []
    messages: list[str] = []
    errors = getattr(exc, "errors", None)
    if isinstance(errors, list):
        for err in errors:
            if not isinstance(err, dict):
                continue
            reason = err.get("reason")
            if isinstance(reason, str):
                reasons.append(reason)
            message = err.get("message")
            if isinstance(message, str):
                messages.append(message)
    top = getattr(exc, "message", None)
    if isinstance(top, str):
        messages.append(top)
    return reasons, messages


def _project_permission(messages: list[str], user_id: str | None) -> SourceAccessRefusal | None:
    try:
        for text in messages:
            if "serviceusage" in text.lower():
                quota = _QUOTA_PROJECT_RE.search(text)
                project = quota.group(1) if quota else None
                where = f"project {project}" if project else "the BigQuery billing project"
                return SourceAccessRefusal(
                    "protected_in_source",
                    connection=_CONNECTION,
                    user_id=user_id,
                    hint=(
                        f"You need permission to use {where} for BigQuery "
                        f"(role {_SERVICE_USAGE_ROLE}). Ask your BigQuery administrator."
                    ),
                    required_role=_SERVICE_USAGE_ROLE,
                    **({"object": project} if project else {}),
                )
            found = _PROJECT_PERMISSION_RE.search(text)
            if found:
                project, role = found.group(2), _PROJECT_ROLE[found.group(1)]
                return SourceAccessRefusal(
                    "protected_in_source",
                    connection=_CONNECTION,
                    user_id=user_id,
                    hint=(
                        f"You need permission to run BigQuery jobs in project {project} "
                        f"(role {role}). Ask your BigQuery administrator."
                        if role.endswith("jobUser")
                        else f"You need permission to read BigQuery results in project {project} "
                        f"(role {role}). Ask your BigQuery administrator."
                    ),
                    object=project,
                    required_role=role,
                )
    except Exception:  # noqa: BLE001
        logger.warning("could not parse a BigQuery project permission denial")
    return None


def _protected(messages: list[str], object_hint: str | None, user_id: str | None) -> SourceAccessRefusal:
    extra: dict[str, object] = {}
    try:
        source_columns: list[str] = []
        named_object: str | None = None
        for text in messages:
            for match in _POLICY_COLUMN_RE.finditer(text):
                path = match.group(1)
                if path and path not in source_columns:
                    source_columns.append(path)
            if named_object is None:
                found = _DENIED_OBJECT_RE.search(text)
                if found:
                    named_object = found.group(1)
        if source_columns:
            extra["columns"] = list(dict.fromkeys(p.rsplit(".", 1)[-1] for p in source_columns))
            extra["source_columns"] = source_columns
            if object_hint is None and "." in source_columns[0]:
                named_object = source_columns[0].rsplit(".", 1)[0]
        obj = named_object if (named_object and not source_columns) else (object_hint or named_object)
        if obj:
            extra["object"] = obj
    except Exception:  # noqa: BLE001
        logger.warning("could not parse a BigQuery access denial; refusing without column detail")
        extra = {"object": object_hint} if object_hint else {}
    hint = None
    if "columns" not in extra:
        if extra.get("object"):
            hint = (
                f"You do not have access to {extra['object']} in the source. "
                "Ask its owner for access, or query tables you can read."
            )
        else:
            hint = _NEUTRAL_HINT
    return SourceAccessRefusal("protected_in_source", connection=_CONNECTION, hint=hint, user_id=user_id, **extra)


def _is_scope_insufficient(exc: BaseException, messages: list[str]) -> bool:
    if getattr(exc, "reason", None) == _SCOPE_INSUFFICIENT:
        return True
    texts = [*messages, str(exc)]
    return any(_SCOPE_INSUFFICIENT in t or _SCOPE_INSUFFICIENT_TEXT in t.lower() for t in texts)


def _map_one(exc: BaseException, object_hint: str | None, user_id: str | None) -> SourceAccessRefusal | None:
    from google.api_core import exceptions as gexc

    if isinstance(exc, gexc.GoogleAPICallError):
        reasons, messages = _reasons_and_messages(exc)
        if _UNAVAILABLE_REASONS.intersection(reasons) or isinstance(exc, gexc.TooManyRequests):
            return SourceAccessRefusal("source_unavailable", connection=_CONNECTION, user_id=user_id)
        if isinstance(exc, gexc.Unauthorized):
            return SourceAccessRefusal("credential_expired", connection=_CONNECTION, user_id=user_id)
        if isinstance(exc, gexc.Forbidden):
            if _is_scope_insufficient(exc, messages):
                return SourceAccessRefusal(
                    "source_unavailable", connection=_CONNECTION, hint=_SCOPE_HINT, user_id=user_id
                )
            project_denial = _project_permission(messages, user_id)
            if project_denial is not None:
                return project_denial
            if "accessDenied" in reasons:
                return _protected(messages, object_hint, user_id)
            return None
        if isinstance(exc, (gexc.ServiceUnavailable, gexc.InternalServerError, gexc.BadGateway, gexc.GatewayTimeout)):
            return SourceAccessRefusal("source_unavailable", connection=_CONNECTION, user_id=user_id)
        return None

    try:
        from google.auth import exceptions as gauth_exc
    except ImportError:  # pragma: no cover - google-auth ships with the bigquery extra
        gauth_exc = None
    if gauth_exc is not None:
        if isinstance(exc, gauth_exc.RefreshError):
            return SourceAccessRefusal("credential_expired", connection=_CONNECTION, user_id=user_id)
        if isinstance(exc, gauth_exc.TransportError):
            return SourceAccessRefusal("source_unavailable", connection=_CONNECTION, user_id=user_id)
    try:
        import requests
    except ImportError:  # pragma: no cover
        return None
    if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
        return SourceAccessRefusal("source_unavailable", connection=_CONNECTION, user_id=user_id)
    return None


def map_bigquery_error(
    exc: BaseException, *, object_hint: str | None = None, user_id: str | None = None
) -> SourceAccessRefusal | None:
    try:
        for link in _chain(exc):
            refusal = _map_one(link, object_hint, user_id)
            if refusal is not None:
                return refusal
    except Exception:
        logger.warning("map_bigquery_error failed; leaving the original error to the caller", exc_info=True)
    return None


_TOKEN_REJECTED_HINT = (
    "BigQuery did not accept your access token. Agnes renews it before your next query; run it again."
)


def _own_refusal(exc: BaseException, user_id: str | None) -> SourceAccessRefusal | None:
    for link in _chain(exc):
        if isinstance(link, SourceAccessRefusal):
            if link.user_id is None:
                link.user_id = user_id
            return link
    return None


def map_user_bigquery_error(
    exc: BaseException, bq: BqAccess, *, object_hint: str | None = None
) -> SourceAccessRefusal | None:
    user_id = getattr(bq, "user_id", None)
    own = _own_refusal(exc, user_id)
    if own is not None:
        return own
    refusal = map_bigquery_error(exc, object_hint=object_hint, user_id=user_id)
    if refusal is not None and refusal.reason == "credential_expired" and isinstance(bq, UserBqAccess):
        from src.source_access.credentials import invalidate_access_token

        invalidate_access_token(
            bq.user_id,
            _CONNECTION,
            generation=bq.credential_generation,
            rejected_token=bq.delegated_credentials.token,
            error=_rejection_kind(exc),
        )
        return SourceAccessRefusal(
            "source_unavailable", connection=_CONNECTION, hint=_TOKEN_REJECTED_HINT, user_id=user_id
        )
    return refusal


def _rejection_kind(exc: BaseException) -> str:
    for link in _chain(exc):
        name = type(link).__name__
        if name in {"Unauthorized", "RefreshError"}:
            return name.lower()
    return "unauthorized"


def is_bytes_billed_limit_exceeded(exc: BaseException) -> bool:
    try:
        for link in _chain(exc):
            reasons, _messages = _reasons_and_messages(link)
            if "bytesBilledLimitExceeded" in reasons:
                return True
    except Exception:
        logger.warning("could not inspect a BigQuery error for bytesBilledLimitExceeded", exc_info=True)
    return False
