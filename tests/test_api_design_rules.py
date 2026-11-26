"""API design rule enforcement — prevents new violations from accumulating.

Existing violations are captured in allowlists: visible, deliberate,
and documented so they can be shrunk over time.

See: https://github.com/keboola/agnes-the-ai-analyst/issues/337
"""

import json
from pathlib import Path

import pytest

SNAPSHOT_PATH = Path(__file__).parent / "snapshots" / "openapi.json"
_HTTP_METHODS = {"get", "post", "put", "delete", "patch", "head", "options"}

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def spec():
    from app.instance_config import get_value

    if get_value("plugins", "admin_routers", default=[]):
        from app.main import create_app

        return create_app().openapi()
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def _ops(spec):
    for path, methods in spec.get("paths", {}).items():
        for method, op in methods.items():
            if method in _HTTP_METHODS:
                yield path, method, op


# ---------------------------------------------------------------------------
# Rule 1 — No new verbs in URL path segments
#
# Rationale: verb-in-URL encodes intent in the path rather than the HTTP method,
# which breaks REST client assumptions, prevents generic caching/retry logic,
# and makes the API surface harder to discover.
#
# Exceptions: RPC-style command-bus operations where the HTTP method genuinely
# cannot express the intent (e.g. fire-and-forget triggers, state machines).
# These are explicitly listed below so the allowlist is self-documenting.
# ---------------------------------------------------------------------------

_VERBS = frozenset(
    {
        "trigger",
        "run",
        "activate",
        "deactivate",
        "approve",
        "reject",
        "revoke",
        "register",
        "discover",
        "refresh",
        "reset",
        "send",
        "import",
        "export",
        "push",
        "pull",
        "enable",
        "disable",
        "rebuild",
        "reload",
        "bulk",
        "precheck",
        "rescan",
    }
)

# Existing violations — grandfathered. Do not extend this list.
# Each entry should include a brief note on why it is intentional RPC.
_VERB_PATH_ALLOWLIST = frozenset(
    {
        "/api/admin/product-events/export",
        "/api/v1/agent-exchanges/send",
        "/api/v1/computers/{computer_id}/reset",
        "/api/artifacts/{artifact_id}/sheet/import",
        "/api/artifacts/{artifact_id}/sheet/reset",
        # Command-bus triggers — fire-and-forget, no idiomatic REST resource
        "/api/sync/trigger",
        "/api/scripts/run",
        "/api/scripts/run-due",
        "/api/scripts/{script_id}/run",
        "/api/marketplaces/{marketplace_id}/sync",
        "/api/marketplaces/sync-all",
        # Process a facet-extraction batch now. Same command-bus shape as
        # /api/sync/trigger above: it dispatches the scheduled work early, it
        # owns no resource, and there is no row whose state "ran" would be.
        "/api/admin/session-analysis/run",
        # State transitions on governance resources
        "/api/metric-approvals/{metric_id}/revoke",
        "/api/admin/artifact-data-approvals/{approval_id}/revoke",
        "/api/certified-queries/{query_id}/certification/revoke",
        # Memory-domain suggestion lifecycle — pending → approved/rejected
        # state-machine. Approve also creates the real memory_domains row as
        # a side effect, so it's not a clean PATCH on a single field.
        "/api/admin/memory-domain-suggestions/{sid}/approve",
        "/api/admin/memory-domain-suggestions/{sid}/reject",
        # Authoring-studio suggestion lifecycle — same pending → approved/rejected
        # state-machine (approve also replays the payload into the real resource).
        "/api/admin/authoring-suggestions/{sid}/approve",
        "/api/admin/authoring-suggestions/{sid}/reject",
        "/api/data-apps/{slug}/deployments/{deployment_id}/approve",
        # NOTE: share-request lifecycle (C6) deliberately does NOT join the
        # three entries above. It was allowlisted here for one round, then
        # reworked instead to PATCH /api/admin/share-requests/{id} with
        # {"decision": "approve"|"reject"} in the body — the state-changing
        # side effect (writing resource_grants via ensure_grant) still lands
        # atomically inside that one PATCH request, exactly like the sibling
        # PATCH /api/v1/agents/{agent_id}/memories/{memory_id} precedent
        # (app/api/agents_admin.py's MemoryActionRequest) also does a
        # non-trivial side effect ("approve" activates a memory) through a
        # body field rather than a verb segment. See
        # app/api/share_requests_admin.py for the endpoint.
        # User lifecycle — activate/deactivate map to a boolean field (acceptable PATCH candidate)
        "/api/users/{user_id}/activate",
        "/api/users/{user_id}/deactivate",
        "/api/users/{user_id}/reset-password",
        # Admin operations — discovery + registration (complex multi-step, no single resource)
        "/api/admin/discover-and-register",
        "/api/admin/discover-tables",
        "/api/admin/register-table",
        "/api/admin/register-table/precheck",
        # Outbound MCP OAuth client registration (2026-07-30 spec §2) — RFC
        # 9728/8414 discovery + PKCE-S256 check + RFC 7591 dynamic client
        # registration in one call; same "discovery + registration,
        # multi-step, no single resource" shape as discover-and-register
        # above. The manual-config sibling PUT …/oauth/client has no verb
        # ("client" isn't in _VERBS) and needs no allowlist entry.
        "/api/admin/mcp-sources/{source_id}/oauth/register",
        "/api/admin/metadata/{table_id}/push",
        "/api/admin/metrics/import",
        # `clone` is the action of creating a sibling connection from this one (same
        # credential material, zero scopes) — an action on a sub-resource, the same
        # shape as the allowlisted marketplace /sync; there is no noun that names it.
        "/api/admin/sharepoint/connections/{connection_id}/clone",
        # `bulk` = one-shot scope creation from a list of folder paths — the same
        # action-on-a-sub-resource shape as /clone above; the noun form (`POST …/scopes`
        # with a list body) is the interactive wizard's single-scope confirm and has a
        # different contract.
        "/api/admin/sharepoint/connections/{connection_id}/scopes/bulk",
        # Ontology builder draft state machine (spec §13.2): the draft is
        # filled by two RPC actions with no idiomatic REST noun — `import`
        # translates a pasted/uploaded ontology into the unsaved draft (mirrors
        # the allowlisted `/api/admin/metrics/import` upstream), `save`
        # materializes the frozen draft into a semantic model. Both act on the
        # draft, not on a fresh sub-resource.
        "/api/admin/ontology/drafts/{draft_id}/import",
        "/api/admin/ontology/drafts/{draft_id}/save",
        # Profile refresh — triggers async re-profiling of table metadata
        "/api/catalog/profile/{table_name}/refresh",
        # BQ metadata cache refresh — on-demand operator trigger for a single registry row
        "/api/v2/metadata-cache/refresh",
        # Artifact live-data refresh — enqueues one deduplicated worker job
        # that re-runs the artifact's queries; same trigger shape as the
        # profile/metadata-cache refreshes above (the reader host mirrors it).
        "/api/artifacts/{artifact_id}/data/refresh",
        # Cache warmup — manual trigger (idempotent fire-and-forget)
        "/api/admin/cache-warmup/run",
        "/api/admin/directory/sync/run",
        "/api/certified-queries/{query_id}/run",
        # Registry rebuild — fire-and-forget; rebuilds the extract + master
        # views once. Companion to register-table's defer_rebuild (bulk onboarding).
        "/api/admin/registry/rebuild",
        # Node-graph collection-stats summary rebuild (TCRD-296 synthesis
        # E.21) — same fire-and-forget recompute-in-place shape as the
        # registry rebuild directly above; "rebuild" isn't a state change on
        # a single addressable resource.
        "/api/admin/graph/stats/rebuild",
        "/api/admin/graph/alias-provenance/rebuild",
        "/api/admin/graph/records/reconcile",
        "/api/admin/graph/records/remove",
        # Store submission rescan — re-runs guardrail scan on an existing submission
        "/api/admin/store/submissions/{submission_id}/rescan",
        # Telemetry export — GET because it streams a report, not a resource collection
        "/api/admin/telemetry/export",
        # Auth flows — /auth/* uses verb-style paths by convention across the industry
        "/auth/email/send-link",
        "/auth/password/reset",
        "/auth/password/reset/confirm",
        "/auth/password/setup",
        "/auth/password/setup/confirm",
        "/auth/password/setup/request",
        # Sync sub-resources — "sync" is the resource namespace here, not the verb
        "/api/sync/manifest",
        "/api/sync/settings",
        "/api/sync/table-subscriptions",
        # Built-in plugin admin disable/enable toggles — RPC state-machine actions
        # on a sub-resource (mirrors the allowlisted marketplace /sync action).
        "/api/marketplaces/{marketplace_id}/plugins/{plugin_name}/disable",
        "/api/marketplaces/{marketplace_id}/plugins/{plugin_name}/enable",
        "/api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/approve",
        "/api/v1/chat-channels/{channel_id}/contributions/{contribution_id}/reject",
    }
)


def test_no_new_verbs_in_path(spec):
    """New path segments must not contain action verbs."""
    violations = []
    for path, method, _ in _ops(spec):
        if path in _VERB_PATH_ALLOWLIST:
            continue
        segs = [s for s in path.split("/") if s and not s.startswith("{")]
        hits = [s for s in segs if s.lower() in _VERBS]
        if hits:
            violations.append(f"  {method.upper():6} {path}  (verbs: {hits})")

    assert not violations, (
        f"{len(violations)} new verb-in-URL violation(s):\n" + "\n".join(violations) + "\n\n"
        "Fix: model the action as a resource state change (noun + HTTP method).\n"
        "If the operation is genuinely RPC (fire-and-forget, state machine), add to "
        "_VERB_PATH_ALLOWLIST with a comment explaining why."
    )


# ---------------------------------------------------------------------------
# Rule 2 — DELETE must return 204 No Content
#
# Rationale: DELETE is idempotent; 204 signals successful removal without a
# response body. Returning 200 with a body on DELETE conflates "removed" with
# "here is the removed representation" — which is a read concern, not a write one.
#
# Originally no allowlist: the two pre-existing violations were fixed in
# that PR. One genuine case has since shown up — an unlink endpoint whose
# client (the CLI) wants the remaining linked ids back without a follow-up
# GET, mirroring its linking POST sibling's response shape. Each entry here
# must declare a `response_model` at the route (checked by hand, not by this
# test) — an undocumented body is exactly what 204 exists to rule out.
# ---------------------------------------------------------------------------

_DELETE_200_WITH_BODY_ALLOWLIST = frozenset(
    {
        "/api/data-apps/{slug}/secrets/{name}",
        "/api/notifications",
        "/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}",
        "/api/v1/agents/{agent_id}/avatar",
        "/api/artifacts/working-copies/{working_copy_id}/assist/chat",
        # Symmetric with the linking POST at the same path: both return the
        # model's current `package_ids` so the CLI/UI can redraw without a
        # follow-up GET. response_model=SemanticModelPackageIds.
        "/api/admin/semantic-models/{slug}/packages/{package_id}",
        # Untick tells the wizard whether the scope's collection was kept
        # (it holds indexed files → the admin is pointed at the Library for
        # the deliberate delete) or tidied away because it was empty — a
        # fact only this write can report, not a follow-up read.
        # response_model=ScopeRemovalOut.
        "/api/admin/sharepoint/connections/{connection_id}/scopes",
        # Graph subscription teardown is PARTIAL by nature: one subscription's
        # DELETE can fail (Graph 5xx, a revoked permission) while the rest
        # succeed, and a failed one's record is deliberately kept so a later
        # call retries. An admin has to see WHICH, and a bodyless 204 cannot
        # say. response_model=SubscriptionTeardownResult.
        "/api/admin/sharepoint/connections/{connection_id}/subscriptions",
        "/api/admin/directory/sources/{source}",
        "/api/sharepoint/connections/{connection_id}/sites",
        "/api/admin/directory/people/{person}/edits/{field}",
        "/api/admin/directory/people/{person}/link",
        "/api/admin/directory/people/{person}/aliases/{email}",
        # Library membership remove returns the row's authoritative,
        # post-removal `access` block (spec §5.2: "never the request's own
        # optimistic guess") — the same reason `agnes library remove` prints
        # the resulting state rather than a bare confirmation. A bodyless
        # 204 cannot report that.
        "/api/library/{kind}/{item_id}/membership",
        "/api/upload/sessions/{filename}",
        "/api/directory/me/capabilities/{capability_id}",
    }
)


def test_delete_returns_204(spec):
    """DELETE operations must declare 204 No Content."""
    violations = []
    for path, method, op in _ops(spec):
        if method != "delete":
            continue
        if path in _DELETE_200_WITH_BODY_ALLOWLIST:
            continue
        codes = set(op.get("responses", {}).keys())
        if "204" not in codes:
            violations.append(f"  DELETE {path}  (declares: {sorted(codes)})")

    assert not violations, (
        f"{len(violations)} DELETE endpoint(s) not declaring 204:\n" + "\n".join(violations) + "\n\n"
        "Fix: return Response(status_code=204) and remove any response body.\n"
        "If the endpoint intentionally returns content after deletion, return 200 and "
        "add a response_model — then add it to an allowlist here with a comment."
    )


# ---------------------------------------------------------------------------
# Rule 3 — True creator POSTs must declare 201 Created
#
# Heuristic: a POST is a "creator" if the same path also has a GET method
# (i.e. it is a collection endpoint with read+write).  Pure RPC commands
# (/api/query, /api/sync/trigger) have no GET counterpart and are excluded.
#
# Allowlist: false positives from the heuristic (upserts, config saves,
# auth flows that respond with 200 by design).
# ---------------------------------------------------------------------------

_CREATOR_POST_ALLOWLIST = frozenset(
    {
        # Chat upload (TEAG-212): POST predates the sibling GET added for the
        # cross-chat attach picker, and has shipped as 200 (the response
        # names the on-disk path/table registration outcome, not a distinct
        # resource id a client would GET back) since before this rule
        # existed. GET on the same path lists the caller's own uploads.
        "/api/chat/uploads",
        "/api/chat/{chat_id}/question-offer",
        "/api/data-apps/{slug}/ui-commands",
        # One decision card per conversation: a repeat POST returns the same card or none, so the body is the
        # conversation's card envelope, never a new resource.
        "/api/chat/{chat_id}/decision-offer",
        "/api/admin/semantic-coverage/drafter-access",
        # Config upserts — update existing config, not create a new resource
        "/api/admin/server-config",
        "/api/sync/settings",
        # Select-mode Keboola project import — idempotent provisioning upsert
        # over the caller's discovered projects (rows are found-or-created,
        # re-importing reconciles in place) answering a report, not a fresh
        # resource; the slow tail continues in a background task.
        "/api/auth/keboola/projects",
        # Logout (#1675) — GET renders the CSRF confirm form, POST ends the
        # session and redirects (303). Nothing is created; the path only has
        # both verbs because mutating on a GET is forbidden here.
        "/auth/logout",
        # Subscription upsert — sets per-table enabled flags, not a pure create
        "/api/sync/table-subscriptions",
        # Saved-view upsert — saving a name that already exists REPLACES that
        # view (two identical names in a dropdown are worse than an
        # overwrite), so the same call is as often an edit as a create.
        "/api/admin/sessions/views",
        # Auth flows — 200 is conventional for token/session responses
        "/auth/email/verify",
        "/auth/email/verify/confirm",
        "/auth/password/reset",
        "/auth/password/setup",
        # Self-serve password change (B6) — mutates the caller's own
        # existing account, not a resource create; GET on the same path
        # renders the change-password page/form.
        "/auth/password/change",
        "/cli/auth/start",
        # Register/update upsert — saves config, not a pure create
        "/api/admin/initial-workspace",
        # Saved-view upsert — ON CONFLICT updates existing name rather than creating
        "/api/admin/observability/views",
        "/api/admin/mcp-tools/{tool_id}/grants",
        # Slack identity bind — the POST redeems a bind code from a web form and
        # re-renders HTML (200), not a JSON resource create. The GET on the same
        # path renders the confirmation form (security audit F2 CSRF fix).
        "/slack/bind",
        "/api/v1/agents/{agent_id}/pause",
        "/api/metric-approvals/{metric_id}/preview",
    }
)


def test_creator_post_declares_201(spec):
    """POST on a collection endpoint (path also has GET) must declare 201 or 202."""
    violations = []
    paths = spec.get("paths", {})
    for path, methods in paths.items():
        if "post" not in methods or "get" not in methods:
            continue
        if path in _CREATOR_POST_ALLOWLIST:
            continue
        last = path.rstrip("/").split("/")[-1]
        if last.startswith("{"):
            continue  # item endpoint, not collection
        op = methods["post"]
        codes = set(op.get("responses", {}).keys())
        if "201" not in codes and "202" not in codes:
            violations.append(f"  POST {path}  (declares: {sorted(codes)})")

    assert not violations, (
        f"{len(violations)} creator POST(s) missing 201/202:\n" + "\n".join(violations) + "\n\n"
        "Fix: add responses={{201: {{...}}}} (sync create) or 202 (async create) to the decorator.\n"
        "If the POST is an upsert or config save rather than a create, add to "
        "_CREATOR_POST_ALLOWLIST with a comment."
    )


# ---------------------------------------------------------------------------
# Rule 4 — Protected /api/* endpoints must declare 401 and 403
#
# Rationale: auth errors are real contract elements. Clients (including LLMs)
# that read the spec to understand retry / fallback behaviour need to know
# these codes exist.  The declarations are injected centrally via
# _add_auth_error_responses() in app/main.py, so per-route boilerplate is
# not required.
#
# Public paths: intentionally unauthenticated (health probes, auth entry points).
# ---------------------------------------------------------------------------

_PUBLIC_API_PATHS = frozenset(
    {
        "/api/health",
        "/api/health/detailed",
        "/api/version",
        # Microsoft Graph change-notification receiver — Graph is the only
        # caller; gated by the sharepoint switch (404 when off), never
        # a session/PAT (app/api/sharepoint_webhooks.py). Mirrors app/main.py's
        # own _PUBLIC_API_PATHS.
        "/api/webhooks/sharepoint/{connection_id}",
        # Inbound agent-trigger receiver — an external system is the caller,
        # admitted by the trigger's HMAC signature, gated by
        # agents.inbound_triggers.enabled (app/api/agent_triggers.py).
        # Mirrors app/main.py's own _PUBLIC_API_PATHS.
        "/api/v1/triggers/{trigger_id}/fire",
        "/api/v1/workflow-triggers/{artifact_id}/fire",
        "/api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}",
        "/api/issue-screenshot-links/{issue_id}/{expires}/{signature}",
    }
)


def test_protected_endpoints_declare_auth_errors(spec):
    """Every /api/* endpoint not in PUBLIC must declare 401 and 403."""
    violations = []
    for path, method, op in _ops(spec):
        if not path.startswith("/api/"):
            continue
        if path in _PUBLIC_API_PATHS:
            continue
        codes = set(op.get("responses", {}).keys())
        missing = [c for c in ("401", "403") if c not in codes]
        if missing:
            violations.append(f"  {method.upper():6} {path}  (missing: {', '.join(missing)})")

    assert not violations, (
        f"{len(violations)} protected endpoint(s) missing auth error declarations:\n"
        + "\n".join(violations[:40])
        + ("\n  … (truncated)" if len(violations) > 40 else "")
        + "\n\nFix: ensure the path is covered by _add_auth_error_responses() in app/main.py, "
        "or add to _PUBLIC_API_PATHS above if it is genuinely unauthenticated."
    )


_PUBLIC_ADMIN_MUTATING: frozenset[str] = frozenset(
    # Example entry shape (none currently):
    # "/api/admin/some-public-endpoint",  # reason: liveness probe, no secrets
)


_RESOURCE_GRANT_GATED_ADMIN_PATHS: frozenset[str] = frozenset({"/api/admin/data-packages/access-requests/decision"})


def test_admin_endpoints_all_require_admin(shared_app):
    from fastapi.routing import APIRoute

    from app.auth.access import require_admin, require_admin_all_surface
    from app.auth.super_admin import require_audit_log_access, require_super_admin, require_transcript_access

    app = shared_app

    # `require_admin_all_surface` is the STRICTER sibling (admin AND a
    # full-surface credential -- a `surface='stack'` admin PAT is refused);
    # a route carrying it is at least as gated as one carrying
    # `require_admin`, so it satisfies this rule (#1979, security review:
    # the access-policy previews moved to it because they return raw,
    # unpolicied rows).
    _ADMIN_GATES = (require_admin, require_admin_all_surface, require_super_admin)
    _READ_ONLY_GATES = (require_transcript_access, require_audit_log_access)

    def _has_require_admin(dependant, gates) -> bool:
        """Recursively walk the FastAPI dependant tree for an admin gate."""
        for sub in dependant.dependencies:
            if sub.call in gates:
                return True
            if _has_require_admin(sub, gates):
                return True
        return False

    offenders: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if not route.path.startswith("/api/admin/"):
            continue
        if route.path in _PUBLIC_ADMIN_MUTATING and route.methods.isdisjoint({"GET", "HEAD", "OPTIONS"}):
            continue
        if route.path in _RESOURCE_GRANT_GATED_ADMIN_PATHS:
            continue
        gates = _ADMIN_GATES + _READ_ONLY_GATES if route.methods <= {"GET", "HEAD"} else _ADMIN_GATES
        if not _has_require_admin(route.dependant, gates):
            offenders.append(f"{','.join(sorted(route.methods))} {route.path}")

    assert not offenders, (
        "These /api/admin/ endpoints lack Depends(require_admin):\n  "
        + "\n  ".join(offenders)
        + "\n\nEvery method under /api/admin/ is admin-gated, reads included. "
        "Do NOT add an exception here, or to _PUBLIC_ADMIN_MUTATING, without explicit security sign-off."
    )
