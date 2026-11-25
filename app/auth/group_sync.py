"""Sync a user's Google Workspace group membership.

``fetch_user_groups`` is the read primitive: keyless Domain-Wide Delegation
fetches the user's Workspace groups via the Admin SDK. ``apply_user_groups``
combines that fetch with the same prefix-filter + system-group-mapping +
``user_group_members`` write the OAuth callback performs, so any caller —
the browser OAuth callback in ``app/auth/providers/google.py``, the
``POST /auth/refresh-groups`` endpoint, etc. — refreshes the snapshot the
same way.

Uses keyless Domain-Wide Delegation: the VM service account signs the
impersonation JWT via the IAM ``signJwt`` API (no private key on disk),
then exchanges that JWT for a short-lived OAuth token scoped to
``admin.directory.group.readonly``. The Admin SDK ``groups.list?userKey=``
endpoint returns the user's static AND dynamic group memberships in one
call.

Required GCP setup (one-off):

  - The VM SA grants itself ``roles/iam.serviceAccountTokenCreator`` so it
    can call ``IAMCredentials.signJwt`` for its own identity.
  - A Domain-Wide Delegation entry exists in admin.google.com → Security →
    API controls → Domain-wide Delegation, mapping the VM SA's numeric
    Unique ID to scope ``admin.directory.group.readonly``.

Required env on the VM:

  - ``GOOGLE_ADMIN_SDK_SUBJECT`` — the Workspace admin email the SA
    impersonates. Must be a real Workspace user with directory read
    privileges.
  - ``GOOGLE_ADMIN_SDK_SA_EMAIL`` (optional) — explicit SA email override.
    When unset, the SA is auto-detected from the GCE metadata server, i.e.
    whichever SA the VM is currently running as. Useful off-VM (CI, tests).

Local dev / CI:

  Set ``GOOGLE_ADMIN_SDK_MOCK_GROUPS`` to a comma-separated list of group
  emails to bypass all Google calls. Empty value → empty list. Unset →
  the real keyless-DWD path.
"""

from __future__ import annotations

import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.auth.group_sources.google_config import MOCK_ENV, SA_EMAIL_ENV, SUBJECT_ENV

logger = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/admin.directory.group.readonly"

_METADATA_SA_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/email"


@dataclass
class FetchOutcome:
    groups: list[str] = field(default_factory=list)
    user_gone: bool = False


def fetch_user_groups(email: str) -> list[str]:
    """Return the list of group emails ``email`` is a member of."""
    mock = os.environ.get(MOCK_ENV)
    if mock is not None:
        return [g.strip() for g in mock.split(",") if g.strip()]
    return _fetch_real(email)


def fetch_user_groups_outcome(email: str) -> FetchOutcome:
    mock = os.environ.get(MOCK_ENV)
    if mock is not None:
        return FetchOutcome([g.strip() for g in mock.split(",") if g.strip()])
    return _fetch_real_outcome(email, detect_gone=True)


def _detect_sa_email(explicit: str | None = None) -> str | None:
    """Return the SA email this process should impersonate as.

    Order of resolution:
      1. The configured service account (``group_sources.google.sa_email``
         when managed, ``GOOGLE_ADMIN_SDK_SA_EMAIL`` otherwise).
      2. GCE metadata server — the SA the VM is attached to.

    Returns ``None`` when neither is available (off-VM with no override).
    """
    if explicit is None:
        from app.auth.group_sources import google_config

        explicit = google_config.load().sa_email
    if explicit:
        return explicit
    try:
        req = urllib.request.Request(
            _METADATA_SA_URL,
            headers={"Metadata-Flavor": "Google"},
        )
        with urllib.request.urlopen(req, timeout=2) as resp:
            return resp.read().decode("ascii").strip()
    except (urllib.error.URLError, urllib.error.HTTPError, OSError):
        return None


def directory_credentials(subject: str, sa_email: str | None, key: dict | None, scope: str = SCOPE) -> Any:
    from google.auth import default, iam
    from google.oauth2 import service_account

    from app.auth.group_sources.google_client import BoundedRequest

    if key is not None:
        return service_account.Credentials.from_service_account_info(key, scopes=[scope], subject=subject)
    source, _ = default()
    signer = iam.Signer(BoundedRequest(), source, sa_email)
    return service_account.Credentials(
        signer=signer,
        service_account_email=sa_email,
        token_uri="https://oauth2.googleapis.com/token",
        scopes=[scope],
        subject=subject,
    )


def build_directory_service(subject: str, sa_email: str | None, key: dict | None, scope: str = SCOPE):
    from googleapiclient.discovery import build

    return build(
        "admin",
        "directory_v1",
        credentials=directory_credentials(subject, sa_email, key, scope),
        cache_discovery=False,
    )


def keyless_credentials(subject: str, sa_email: str, scope: str) -> Any:
    from google.auth.exceptions import DefaultCredentialsError

    account = _service_account(sa_email)
    try:
        return directory_credentials(subject, account, None, scope)
    except DefaultCredentialsError as e:
        raise GroupFetchUnavailable(f"no Google credentials to sign as {account}: {e}", "not_configured") from e


def list_directory_groups(service, email: str) -> list[str]:
    groups: list[str] = []
    page_token: str | None = None
    while True:
        resp = (
            service.groups()
            .list(
                userKey=email,
                maxResults=200,
                pageToken=page_token,
            )
            .execute()
        )
        for g in resp.get("groups", []):
            gid = g.get("email")
            if gid:
                groups.append(gid)
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return groups


def _fetch_real(email: str) -> list[str]:
    return _fetch_real_outcome(email, detect_gone=False).groups


def directory_settings() -> tuple[str, dict | None, str]:
    try:
        import google.auth  # noqa: F401
        import googleapiclient.discovery  # noqa: F401
    except ImportError as e:
        raise GroupFetchUnavailable("google-api-python-client / google-auth not installed", "not_configured") from e

    from app.auth.group_sources import google_config

    cfg = google_config.load()
    subject = cfg.subject
    if not subject:
        raise GroupFetchUnavailable(
            f"no Workspace admin address to impersonate ({SUBJECT_ENV} or group_sources.google.subject)",
            "not_configured",
        )

    key = None
    if cfg.managed:
        try:
            key = google_config.service_account_key()
            if key is None and google_config.key_present():
                raise ValueError("the stored key is not a usable service-account key")
        except Exception as e:
            raise GroupFetchUnavailable(f"service-account key unavailable: {e}", "bad_key") from e
    return subject, key, cfg.sa_email


def _service_account(configured: str) -> str:
    sa_email = _detect_sa_email(configured)
    if not sa_email:
        raise GroupFetchUnavailable(
            f"could not determine the VM service account email (metadata server unreachable and {SA_EMAIL_ENV} not set)",
            "not_configured",
        )
    return sa_email


def _directory_credentials() -> tuple[str, str | None, dict | None]:
    subject, key, configured = directory_settings()
    return subject, None if key is not None else _service_account(configured), key


def _fetch_real_outcome(email: str, *, detect_gone: bool) -> FetchOutcome:
    subject, sa_email, key = _directory_credentials()
    from googleapiclient.errors import HttpError

    from app.auth.group_sources.google import failure_code

    try:
        service = build_directory_service(subject, sa_email, key)
    except Exception as e:
        raise GroupFetchUnavailable(f"Admin SDK init failed: {e}", failure_code(e, sa_email, building=True)) from e

    try:
        return FetchOutcome(list_directory_groups(service, email))
    except HttpError as e:
        if detect_gone and getattr(e.resp, "status", None) == 404:
            logger.info("Group fetch for %s: Workspace has no such user", email)
            return FetchOutcome(user_gone=True)
        raise GroupFetchUnavailable(f"Admin SDK group list failed: {e}", failure_code(e, sa_email)) from e
    except Exception as e:
        raise GroupFetchUnavailable(f"Admin SDK group list failed: {e}", failure_code(e, sa_email)) from e


class GroupFetchUnavailable(Exception):
    def __init__(self, message: str = "", code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class GroupAnswer:
    started_at: datetime | None
    groups: list[str] | None
    user_gone: bool = False
    error: str | None = None


SNAPSHOT_GRACE = timedelta(days=7)


def fetch_group_answer(email: str) -> GroupAnswer:
    from app.auth.group_resync import fetch_clock
    from app.auth.group_sources import google_config

    try:
        started_at = fetch_clock()
    except Exception as e:  # noqa: BLE001
        logger.warning("Group sync for %s skipped: database clock unavailable: %s", email, e)
        return GroupAnswer(None, None)
    try:
        cfg = google_config.load()
        if cfg.managed and not cfg.enabled:
            return GroupAnswer(started_at, None)
        if google_config.switch_on():
            outcome = fetch_user_groups_outcome(email)
            return GroupAnswer(started_at, outcome.groups, user_gone=outcome.user_gone)
        groups = fetch_user_groups(email)
    except Exception as e:  # noqa: BLE001
        logger.warning("Group fetch failed for %s: %s", email, e)
        return GroupAnswer(started_at, None, error=getattr(e, "code", None))
    return GroupAnswer(started_at, groups)


def _gate() -> tuple[str, str]:
    from app.auth.group_sources import google_config

    cfg = google_config.active()
    return cfg.group_prefix, cfg.admin_group


def group_gate_configured() -> bool:
    return bool(_gate()[0])


def sign_in_refusal(answer: GroupAnswer, user_id: str | None) -> str | None:
    prefix, admin_group = _gate()
    if not prefix:
        return None
    if answer.groups is None:
        return None if user_id and _snapshot_admits(user_id, prefix, admin_group) else "group_check_unavailable"
    if any(g.lower().startswith(prefix) for g in answer.groups):
        return None
    return "not_in_allowed_group"


def _snapshot_admits(user_id: str, prefix: str, admin_group: str) -> bool:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import RequiresPostgresBackend, google_group_sync_state_repo, user_group_members_repo

    admin_under_prefix = admin_group.startswith(prefix)
    rows = user_group_members_repo().list_groups_with_meta_for_user(user_id)
    if not any(
        row.get("source") == "google_sync"
        and (
            str(row.get("name") or "").lower().startswith(prefix)
            or (admin_under_prefix and row.get("name") == SYSTEM_ADMIN_GROUP)
        )
        for row in rows
    ):
        return False
    try:
        repo = google_group_sync_state_repo()
    except RequiresPostgresBackend:
        return True
    synced_at = (repo.get(user_id) or {}).get("synced_at")
    return synced_at is not None and repo.db_now() - synced_at <= SNAPSHOT_GRACE


@dataclass
class SyncResult:
    """Outcome of an ``apply_user_groups`` call.

    Attributes:
      fetched: every group email returned by the Admin SDK (lowercased).
      relevant: subset that survived the prefix filter (lowercased).
      denied: True iff prefix is configured, fetch was non-empty, and
        zero groups matched the prefix. Caller decides what to do
        (OAuth callback redirects; refresh endpoint returns 403).
      applied: True iff ``replace_google_sync_groups`` wrote rows. False
        when ``soft_failed`` or ``denied``.
    """

    fetched: list[str] = field(default_factory=list)
    relevant: list[str] = field(default_factory=list)
    denied: bool = False
    soft_failed: bool = False
    applied: bool = False
    # True iff the write was refused because a snapshot whose fetch started
    # later was already applied (a concurrent sync won). Nothing was written.
    superseded: bool = False
    user_gone: bool = False
    error: str | None = None


def apply_user_groups(
    user_id: str,
    email: str,
    conn,
    *,
    clear_on_denied: bool = False,
    google_sign_in: bool = False,
    answer: GroupAnswer | None = None,
) -> SyncResult:
    """Refresh this user's ``source='google_sync'`` group memberships.

    Every call — whatever its outcome — also stamps the user's sync clock
    (``google_group_sync_state``, PG-only; a no-op on DuckDB), which is what
    lets ``app/auth/group_resync.py`` skip a user synced moments ago by the
    OAuth callback, the refresh endpoint, or another replica. See
    :func:`_apply_user_groups` for the outcome contract.

    ``google_sign_in=True`` (the Google OAuth callback only) also records
    that this account signs in with Google — the provenance the
    request-path resync requires before it syncs an account on its own.
    The explicit refresh endpoint deliberately does not set it.
    """
    result = _apply_user_groups(user_id, email, conn, clear_on_denied=clear_on_denied, answer=answer)
    from src.request_memo import clear as clear_request_memo

    clear_request_memo()
    from app.auth.group_resync import record_attempt

    outcome = (
        "user_gone"
        if result.user_gone
        else "applied"
        if result.applied
        else "superseded"
        if result.superseded
        else "denied"
        if result.denied
        else f"unavailable:{result.error}"
        if result.error
        else "soft_failed"
    )
    if result.superseded:
        # A newer snapshot won while this fetch was on the wire; its writer
        # stamped the clock. Stamping it again now would restart the 15-min
        # window from this losing fetch instead of the applied one.
        if google_sign_in:
            record_attempt(user_id, outcome, applied=False, google_sign_in=True, touch_clock=False)
        return result
    record_attempt(user_id, outcome, applied=result.applied, google_sign_in=google_sign_in)
    return result


def _apply_user_groups(
    user_id: str, email: str, conn, *, clear_on_denied: bool = False, answer: GroupAnswer | None = None
) -> SyncResult:
    """Fetch + write, without touching the sync clock.

    Same write path as the OAuth callback: fetch via DWD, apply prefix
    filter + admin/everyone mapping, then ``replace_google_sync_groups``.
    Splits out so the OAuth callback and the post-login refresh
    endpoint share one implementation. Fail-soft: any internal error
    (Admin SDK fetch, repo write, group ensure) is logged and returns a
    ``soft_failed=True`` result rather than raising — callers can treat
    the call as a no-op.

    Outcomes (mutually exclusive on a single call):

    - ``applied=True`` — fetch succeeded, write path ran. The user's
      ``source='google_sync'`` membership set now reflects ``relevant``
      (with admin/everyone mapping applied).
    - ``denied=True`` — fetch returned a non-empty set but the prefix
      filter dropped all of them. By default existing rows are **NOT**
      cleared and the caller decides what to do: the OAuth callback turns
      this into a ``/login?error=not_in_allowed_group`` redirect, the
      refresh endpoint surfaces ``denied=True`` in the response. With
      ``clear_on_denied=True`` (the request-path resync in
      ``app/auth/group_resync.py``, for a user who already holds a session
      or a PAT) the ``google_sync`` rows ARE cleared — the same verdict
      sign-in reaches, applied to a live credential.
    - ``superseded=True`` — the write was refused because a snapshot whose
      fetch started later is already applied (PG only). Nothing written.
    - ``soft_failed=True`` — fetch raised, fetch returned empty (Admin
      SDK quota / propagation), the database clock could not be read (PG),
      or the write path raised (DB lock / transient PG outage). Existing
      rows preserved.

    ``conn`` is accepted for backwards compatibility with the OAuth
    callback's pre-extraction signature, but the function routes its
    own reads/writes through the ``user_groups_repo()`` /
    ``user_group_members_repo()`` factory pair — so it respects the
    active state backend regardless of which engine ``conn`` happens
    to point at. The refresh endpoint relies on this for correct
    diff-computation on Postgres deploys (see PR #520 Devin review).

    The user-create / fanout side of the OAuth callback is NOT here —
    callers that need to mint a user run that themselves; this function
    assumes ``user_id`` already exists.
    """
    del conn  # unused — see docstring (backend selection via repo factories)
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo

    result = SyncResult()

    from app.auth.group_sources import google_config

    cfg = google_config.load()
    if cfg.managed and not cfg.enabled:
        result.soft_failed = True
        return result
    prefix = cfg.group_prefix
    admin_email = cfg.admin_group

    if answer is None:
        answer = fetch_group_answer(email)
    if answer.groups is None:
        result.soft_failed = True
        result.error = answer.error
        return result
    fetch_started_at = answer.started_at
    group_emails = answer.groups

    if answer.user_gone:
        from app.auth.group_resync import write_snapshot

        try:
            if write_snapshot(user_id, [], fetch_started_at):
                result.user_gone = True
                result.applied = True
            else:
                result.superseded = True
        except Exception as e:  # noqa: BLE001
            logger.warning("Group clear failed for %s: %s", email, e)
            result.soft_failed = True
        return result

    if not group_emails:
        logger.info(
            "Google group sync for %s: empty result, preserving existing memberships",
            email,
        )
        result.soft_failed = True
        return result

    fetched = [g.lower() for g in group_emails]
    result.fetched = fetched

    if prefix:
        relevant = [g for g in fetched if g.startswith(prefix)]
    else:
        relevant = list(fetched)
    result.relevant = relevant

    if prefix and not relevant:
        # No matching groups → caller has lost their prefix-policy fit. We
        # do NOT clear the existing `source='google_sync'` rows here: the
        # OAuth callback turns this into a `/login?error=not_in_allowed_group`
        # redirect (user can't sign in, so RBAC state is moot), and the
        # refresh endpoint surfaces `denied=True` so the operator can act
        # on it. Aggressively wiping their RBAC on a transient prefix
        # mismatch (e.g. Admin SDK lag, operator typo in the prefix env
        # var) would risk locking the user out of work they own. Operators
        # who need the strict policy can run the prefix-cleanup admin path.
        logger.info(
            "Google group sync for %s denied: no group with prefix %r in %s",
            email,
            prefix,
            fetched,
        )
        result.denied = True
        if clear_on_denied:
            # Opt-in (the request-path resync): Google answered with a
            # non-empty list and nothing under the prefix, the condition
            # sign-in refuses. Dropping the synced rows is the same verdict
            # for a user who already holds a session or a PAT.
            from app.auth.group_resync import write_snapshot

            try:
                if not write_snapshot(user_id, [], fetch_started_at):
                    result.superseded = True
            except Exception as e:  # noqa: BLE001 - fail-soft by design
                logger.warning("Group clear failed for %s: %s", email, e)
        return result

    # Group-ensure + write block. The OAuth callback's outermost handler
    # turns any uncaught exception here into `/login?error=oauth_failed`
    # — the user can't sign in at all — and the refresh endpoint turns
    # it into HTTP 500. The pre-extraction OAuth callback wrapped the
    # whole sync in a single `try/except Exception as sync_err` that
    # swallowed errors and let the user proceed with stale groups.
    # We preserve that fail-soft contract here so the docstring promise
    # ("any internal error is logged and returns soft_failed=True") and
    # the OAuth callback's "apply_user_groups never raises" comment stay
    # honest after the extraction. A transient `ug_repo.ensure()` /
    # `get_by_name()` hiccup (DuckDB write lock, PG connection drop)
    # downgrades to soft-fail rather than locking the user out.
    try:
        ug_repo = user_groups_repo()

        group_ids: list[str] = []
        for email_addr in relevant:
            if admin_email and email_addr == admin_email:
                sys_admin = ug_repo.get_by_name(SYSTEM_ADMIN_GROUP)
                if sys_admin:
                    group_ids.append(sys_admin["id"])
                continue
            # `AGNES_GROUP_EVERYONE_EMAIL` used to have a branch here,
            # routing its Workspace group's members into the seeded
            # `Everyone` row. That is what made "everyone" mean a SUBSET of
            # the instance on a mirrored deployment, while the marketplace's
            # own everyone meant all of it. Migration 0098 converts the
            # mapping to an ordinary group named after the Workspace email,
            # which is exactly what the fall-through below creates and keeps
            # in sync — so the mapping survives as a real audience and
            # "everyone" now always means every account.
            # Regular synced group: name = full email. ``ensure()`` is
            # get-or-create-by-name and stamps created_by='system:google-sync'
            # on first create.
            g = ug_repo.ensure(email_addr)
            if g is not None:
                group_ids.append(g["id"])

        from app.auth.group_resync import write_snapshot

        if not write_snapshot(user_id, group_ids, fetch_started_at):
            logger.info("Google group sync for %s superseded by a newer snapshot; not written", email)
            result.superseded = True
            return result
    except Exception as e:  # noqa: BLE001 - fail-soft by design
        logger.warning("Group write failed for %s: %s", email, e)
        result.soft_failed = True
        return result

    result.applied = True
    logger.info(
        "Google group sync for %s: %d group(s) (filtered from %d fetched, prefix=%r) [%s]",
        email,
        len(group_ids),
        len(fetched),
        prefix,
        ", ".join(relevant),
    )
    return result


_everyone_missing_warned = False


def ensure_everyone_membership(user_id: str, added_by: str) -> bool:
    """Grant ``user_id`` a ``source='system_seed'`` row in the Everyone group.

    Unconditional since 0098. It used to no-op whenever
    ``AGNES_GROUP_EVERYONE_EMAIL`` was set, because on those instances the
    seeded ``Everyone`` row was mirrored from a Workspace group and a stray
    local membership would have fought the Workspace-authoritative set.
    The mapping is now an ordinary group of its own (see
    ``apply_user_groups``), so nothing mirrors ``Everyone`` any more and it
    can go back to meaning what it says on every instance.

    Called at CREATION time only, never re-asserted at login/boot — an
    admin who manually removes a member via the admin path stays removed.
    Callers only invoke this once, at creation, so it never re-adds a row
    an admin already deleted later.

    Returns ``True`` iff a membership write was attempted (the group
    existed and ``add_member`` ran) — not "row was newly inserted";
    ``add_member`` is itself idempotent. Returns ``False`` when the
    Everyone system group is missing (unhealthy install / a test fixture
    that never seeded system groups) — logged once at warning level so
    repeated calls during a single unhealthy run don't spam.

    Routes through the ``src.repositories`` factory functions exclusively
    (never the raw DuckDB system-connection getter, never direct repo
    instantiation) so the active backend (DuckDB or Postgres) is
    respected — required by the dual-backend contract and enforced by
    ``tests/test_backend_split_guard.py``.
    """
    global _everyone_missing_warned

    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    if not everyone:
        if not _everyone_missing_warned:
            logger.warning(
                "ensure_everyone_membership: %r system group not found — "
                "skipping auto-grant for %s (subsequent occurrences logged "
                "at debug)",
                SYSTEM_EVERYONE_GROUP,
                user_id,
            )
            _everyone_missing_warned = True
        else:
            logger.debug(
                "ensure_everyone_membership: %r system group still not found — skipping auto-grant for %s",
                SYSTEM_EVERYONE_GROUP,
                user_id,
            )
        return False

    user_group_members_repo().add_member(
        user_id=user_id,
        group_id=everyone["id"],
        source="system_seed",
        added_by=added_by,
    )
    return True
