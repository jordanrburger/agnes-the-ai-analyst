"""Route-auth guard (Task 10 of the 2026-07-14 chat-sandbox-secret-broker
plan, AC-G-route-auth).

The broker routes are ticket-authed rather than session-authed — a novel
auth mode for this codebase. This guard makes sure that novelty doesn't
quietly widen into "some /api/* route has no auth at all": it walks the
FastAPI dependant tree of every live ``/api/*`` route and asserts each one
carries a recognized auth dependency, or is explicitly named in ``_EXEMPT``
with a documented reason.

This is a full sweep, not a forward-only ratchet (contrast
``tests/test_documentation_api_triple_surface.py``) — as of this writing
only 8 routes are legitimately exempt (health/version probes, webhooks
verified by HMAC signature outside the Depends chain, and one deliberate
bootstrap endpoint), so a full sweep stays cheap and actually catches a
newly-added unauthenticated ``/api/*`` handler instead of only guarding the
routes this task happened to touch.
"""

from __future__ import annotations

import os

# Public-by-design /api/* endpoints. Each entry documents WHY it carries no
# FastAPI Depends()-chain auth dependency (webhook HMAC signature verified
# in the handler body, a liveness/build-info probe, or a manual
# get_optional_user + explicit 401/redirect check).
_EXEMPT: dict[str, str] = {
    "/api/v1/computers/{computer_id}/logins/extension/poll": (
        "system-to-system call from the saved-logins filler inside a computer's browser, which holds no user "
        "session by design; the computer's own X-Agnes-Computer-Token is checked IN the handler against its vault "
        "row with hmac.compare_digest, and the answer is a signed grant, never a login value. See "
        "src/computers/logins.py::next_request"
    ),
    "/api/v1/computers/{computer_id}/logins/extension/redeem": (
        "system-to-system call from the saved-logins filler inside a computer's browser, which holds no user "
        "session by design; the computer's own X-Agnes-Computer-Token is checked IN the handler with "
        "hmac.compare_digest, and the signed, single-use, unexpired fill grant must verify with it and name a tab "
        "on the login's own site. See src/computers/logins.py::redeem"
    ),
    "/api/v1/computers/{computer_id}/logins/extension/result": (
        "system-to-system call from the saved-logins filler inside a computer's browser, which holds no user "
        "session by design; the computer's own X-Agnes-Computer-Token is checked IN the handler with "
        "hmac.compare_digest, and the body carries field kinds and an error code, never a value. See "
        "src/computers/logins.py::report"
    ),
    "/api/v1/computers/{computer_id}/teach/extension/poll": (
        "system-to-system call from the recorder inside a computer's browser, which holds no user session by "
        "design; the computer's own X-Agnes-Computer-Token is checked IN the handler against its vault row with "
        "hmac.compare_digest, and the answer is a recording flag and a test step, never a secret. See "
        "src/computers/teach.py::next_command"
    ),
    "/api/v1/computers/{computer_id}/teach/extension/steps": (
        "system-to-system call from the recorder inside a computer's browser, which holds no user session by "
        "design; the computer's own X-Agnes-Computer-Token is checked IN the handler with hmac.compare_digest, "
        "only the allowed step fields are kept, trimmed, with saved passwords hidden. See "
        "src/computers/teach.py::ingest"
    ),
    "/api/v1/computers/{computer_id}/teach/extension/result": (
        "system-to-system call from the recorder inside a computer's browser, which holds no user session by "
        "design; the computer's own X-Agnes-Computer-Token is checked IN the handler with hmac.compare_digest, "
        "and the body carries an ok flag and an error code. See src/computers/teach.py::report_result"
    ),
    "/api/v1/computers/{computer_id}/login-store/extension/poll": (
        "system-to-system call from the helper in the owner's browser inside a computer, which holds no user "
        "session by design; the computer's own X-Agnes-Computer-Token is checked IN the handler against its vault "
        "row with hmac.compare_digest, and the answer is a capture flag, never a value. See "
        "src/computers/login_store.py::next_command"
    ),
    "/api/v1/computers/{computer_id}/login-store/capture": (
        "system-to-system call from the helper in the owner's browser inside a computer, which holds no user "
        "session by design; the computer's own X-Agnes-Computer-Token is checked IN the handler with "
        "hmac.compare_digest, a capture must have been requested by a hand back, and the answer carries counts "
        "only. See src/computers/login_store.py::capture"
    ),
    "/api/v1/computers/{computer_id}/login-store/extension/values": (
        "system-to-system call from the helper in an agent's browser profile inside a computer, which holds no "
        "user session by design; the computer's own X-Agnes-Computer-Token is checked IN the handler with "
        "hmac.compare_digest, the values are limited to the computer's allowed sites and every release is audited "
        "with counts. See src/computers/login_store.py::values"
    ),
    "/api/health": "liveness probe — no secrets, must be reachable pre-auth",
    "/api/data-apps/runner-events": (
        "system-to-system audit report from the apps-runner sidecar, which holds "
        "the Docker socket but no database access — this is its only path to an "
        "audit_log row. It carries no user session by design; the shared "
        "APPS_RUNNER_TOKEN is checked IN the handler with hmac.compare_digest "
        "plus a 32-char length floor (a shorter secret is treated as auth "
        "disabled), and the action is validated against a server-side whitelist "
        "so a compromised sidecar cannot mint arbitrary rows. No user_id is ever "
        "taken from the request body, so nothing here is attributable to a "
        "person. See app/api/data_apps.py::record_runner_event"
    ),
    "/api/data-apps-tls-check": (
        "Caddy's on-demand-TLS `ask` probe — Caddy sends a plain GET carrying no "
        "credential and reads ANY non-2xx as 'cancel issuance', so a Depends() auth "
        "chain would refuse every certificate and leave hosted apps unreachable. "
        "Leaks nothing new: it answers 2xx only for a registered, non-hidden slug "
        "under the configured data_apps.subdomain_base, and proxy_app already "
        "resolves _get_row_or_404 BEFORE authenticating — so a real slug is already "
        "distinguishable from a made-up one on the proxy itself. Rate-limited. "
        "See app/api/data_apps_proxy.py::tls_check"
    ),
    "/api/v1/files/shared/{token}": (
        "signed share link for an agent-produced file — a browser or desktop "
        "client opens it with no Authorization header, so the link is the "
        "credential. The handler verifies the HS256 server-key token (typ "
        "`agent_file_link`, short exp from `agent_runtime.file_link_ttl_s`) and "
        "re-checks against live state that the minting user is active and still "
        "owns the session and that the path still resolves, answering every "
        "failure with the same 404. Read-only (GET, no mutation), so no CSRF "
        "token applies. See app/api/agent_runtime.py::download_shared_agent_file"
    ),
    "/api/support/changes": (
        "inbound receiver for the configured external support tracker — the "
        "caller is a machine, not a person, so there is no session or PAT to "
        "require. The instance's push secret is compared in the handler body "
        "with hmac.compare_digest on bytes, BEFORE any repository is resolved, "
        "so an unauthenticated caller cannot even learn which app-state backend "
        "this instance runs; an unset secret fails closed with 503 rather than "
        "matching an empty bearer. Same webhook carve-out class as "
        "/api/webhooks/sharepoint/{connection_id} and /webhooks/jira. See "
        "app/api/support.py::receive_support_changes"
    ),
    "/api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}": (
        "signed download link for a reporter's file over the support transport's "
        "attachment cap, followed from the support tracker by someone with no account "
        "on this instance. Admission is an HMAC-SHA256 signature over the report, the "
        "upload and the expiry (30 days), compared in constant time before any "
        "repository is resolved; bad, expired and deleted all answer 404; served as an "
        "attachment only; audit-logged. See app/api/issues.py::download_linked_upload"
    ),
    "/api/issue-screenshot-links/{issue_id}/{expires}/{signature}": (
        "signed view link for a report's screenshot, carried by the operator chat mirror "
        "to channel readers who are neither the reporter nor an admin. Admission is an "
        "HMAC-SHA256 signature over the report and the expiry (30 days), compared in "
        "constant time before any repository is resolved; bad, expired and deleted all "
        "answer 404; only the stored PNG is served; audit-logged. See "
        "app/api/issues.py::view_linked_screenshot"
    ),
    "/api/version": "build/version info — public, no secrets (app/api/health.py)",
    "/api/auth/login-options": "signed-out sign-in page data — offered providers and branding, no secrets (app/api/login_options.py)",
    "/api/setup/install": "signed-out /setup page data — server URL, version and CLI profile name; the setup script only for a signed-in caller (app/api/setup_install.py)",
    "/api/sync/status": (
        "public sync-in-flight probe used by the host auto-upgrade cron to avoid "
        "killing a running extractor mid-flight; documented no-auth-by-design in "
        "app/api/sync.py's sync_status docstring"
    ),
    "/api/slack/events": "Slack webhook — authenticated via verify_slack_signature (HMAC), not a session/JWT",
    "/api/slack/commands": "Slack webhook — authenticated via verify_slack_signature (HMAC), not a session/JWT",
    "/api/slack/interactivity": "Slack webhook — authenticated via verify_slack_signature (HMAC), not a session/JWT",
    "/api/teams/messages": "Teams webhook - authenticated by the Bot Framework token (bot_framework_claims), not a session/JWT",
    "/api/voice/twilio/incoming": (
        "Twilio voice webhook — authenticated by the X-Twilio-Signature HMAC over the public URL and form "
        "params under the vault's Twilio auth token, plus an AccountSid match, verified in the handler body"
    ),
    "/api/voice/twilio/status": (
        "Twilio status callback — same X-Twilio-Signature HMAC and AccountSid check as "
        "/api/voice/twilio/incoming, verified in the handler body"
    ),
    "/api/voice/twilio/outbound/opening": (
        "Twilio Gather callback of a workflow phone call - same X-Twilio-Signature HMAC (over the action URL "
        "including its query) and AccountSid check as /api/voice/twilio/incoming, plus the call correlation, "
        "numbers and direction, verified in the handler body"
    ),
    "/api/voice/twilio/extension": (
        "Twilio Gather callback on the switchboard — same X-Twilio-Signature HMAC (over the action URL "
        "including its query) and AccountSid check as /api/voice/twilio/incoming, verified in the handler body"
    ),
    "/api/voice/twilio/pin": (
        "Twilio Gather callback for a PIN-protected agent — same X-Twilio-Signature HMAC and AccountSid "
        "check as /api/voice/twilio/incoming, verified in the handler body"
    ),
    "/api/auth/exchange-setup-token": (
        "the one deliberately unauthenticated bootstrap endpoint — exchanges a "
        "one-time setup token for a PAT; documented in app/api/cowork_bundle.py's "
        "module docstring as 'no auth required'"
    ),
    "/api/mcp/sources/{source_id}/oauth/authorize": (
        "browser landing page starting the OAuth connect flow — uses "
        "Depends(get_optional_user) plus a manual redirect-to-/login (with "
        "next= back to this URL) so the CLI's printed URL works in a browser "
        "without a live session (Devin Review on #1130)"
    ),
    "/api/mcp/oauth-client/callback": (
        "browser landing page for the OAuth connect flow — uses "
        "Depends(get_optional_user) plus a manual redirect-to-/login in the "
        "handler body so an expired Agnes session mid-flow lands on the login "
        "page instead of a raw 401 JSON body (same pattern as "
        "/api/initial-workspace.zip; Devin Review on #1130)"
    ),
    "/api/source-credentials/{connection}/connect": (
        "browser landing page starting the per-user source OAuth connect flow — "
        "Depends(get_optional_user) plus a manual redirect-to-/login with next= "
        "back to this URL, same pattern as /api/mcp/sources/{source_id}/oauth/authorize"
    ),
    "/api/source-credentials/callback": (
        "browser landing page Google redirects to after consent — "
        "Depends(get_optional_user); the flow is bound by the signed state and a "
        "single-use nonce owned by the signed-in user, every outcome a 303 to "
        "/me/connections (app/api/source_credentials.py)"
    ),
    "/api/data-apps/{slug}/readiness": (
        "authenticates INSIDE the handler via the proxy's own resolver "
        "(app/api/data_apps_proxy.py::_resolve_proxy_caller) rather than a "
        "Depends chain, because the holding page this endpoint serves is "
        "rendered by that proxy and its callers include a "
        "`data-app-preview:<slug>` scoped token — a credential "
        "get_current_user rejects outright, so a Depends(get_current_user) "
        "here 401'd the poll on a page the same request chain had just "
        "served (Devin Review on #1272). Unauthenticated callers still get "
        "401 and the preview token is pinned to the slug being polled; "
        "tests/test_data_apps_proxy.py covers both"
    ),
    "/api/initial-workspace.zip": (
        "uses Depends(get_optional_user) plus a manual 401/redirect check in the "
        "handler body (not a Depends-chain auth dependency) so an anonymous browser "
        "hit can redirect to /login instead of only ever raising a raw 401"
    ),
    "/api/v1/triggers/{trigger_id}/fire": (
        "inbound agent-trigger receiver — an external system (a code host, a "
        "ticket tracker, a script) is the caller, so there is no session/PAT to "
        "require. Admission is the delivery's HMAC signature under THIS "
        "trigger's own secret, compared with hmac.compare_digest on bytes in "
        "src/agent_triggers.py, plus the agents.inbound_triggers.enabled gate "
        "(404 when off, default off). Same webhook class as the Slack and "
        "SharePoint receivers. See app/api/agent_triggers.py::fire_trigger"
    ),
    "/api/v1/workflow-triggers/{artifact_id}/fire": (
        "inbound workflow-trigger receiver: an external system is the caller, so there is no session or PAT to "
        "require. Admission is the delivery's signature under this workflow's own secret, compared with "
        "hmac.compare_digest on bytes in src/agent_triggers.py, plus the agent_workflows switch (404 when off)"
    ),
    "/api/directory/sources/{name}/webhook": (
        "Personio webhook receiver — Personio is the caller, so there is no session or PAT to require. "
        "Admission is the delivery's HMAC-SHA256 signature over the timestamp and the exact raw body, compared "
        "with hmac.compare_digest on bytes in src/directory/sources/personio_events.py before the body is parsed, "
        "with a 5 minute timestamp tolerance; every refusal for an unknown, non-Personio or secret-less source "
        "answers the same 401 as a bad signature. See app/api/directory_webhooks.py"
    ),
    "/api/webhooks/sharepoint/{connection_id}": (
        "Microsoft Graph change-notification receiver — Graph is the caller, so "
        "there is no session/PAT to require. Admission control is the router-level "
        "sharepoint switch gate (404 when off) plus a per-notification "
        "clientState check verified with hmac.compare_digest inside the handler "
        "body, never a Depends chain — same class as the Slack webhooks above."
    ),
}


def _live_api_routes():
    """Return the live (path, route) pairs for every APIRoute under /api/.

    Builds the app under a pinned, canonical env so the route set is
    deterministic regardless of what a sibling test left in ``os.environ``
    (some tests raw-mutate ``LOCAL_DEV_MODE`` / ``DEBUG`` / ``TESTING`` and can
    run earlier on the same xdist worker). Without this the enumeration was
    order-sensitive under the sharded CI run.
    """
    os.environ["TESTING"] = "1"
    for var in ("LOCAL_DEV_MODE", "DEBUG", "AGNES_E2E"):
        os.environ.pop(var, None)
    from fastapi.routing import APIRoute

    from app.main import create_app

    app = create_app()
    return [route for route in app.routes if isinstance(route, APIRoute) and route.path.startswith("/api/")]


def _is_authenticated(dependant, recognized_calls, seen=None) -> bool:
    """Recursively walk a FastAPI dependant tree for a recognized auth dependency.

    ``require_resource_access`` is a dependency *factory* (returns a fresh
    closure per call site), so it's matched by qualname prefix rather than
    identity; everything else is matched by direct callable identity.
    """
    if seen is None:
        seen = set()
    for sub in dependant.dependencies:
        call = sub.call
        key = id(call)
        if key in seen:
            continue
        seen.add(key)
        if call in recognized_calls:
            return True
        if getattr(call, "__qualname__", "").startswith("require_resource_access.<locals>"):
            return True
        if getattr(call, "__qualname__", "").startswith("require_artifact_level.<locals>"):
            return True
        if _is_authenticated(sub, recognized_calls, seen):
            return True
    return False


def test_all_routes_authenticated():
    """Every live /api/* route is either auth-gated or explicitly exempted.

    Recognized auth dependencies: ``require_admin``, anything derived from
    ``require_resource_access`` (incl. its convenience aliases like
    ``require_chat_access``), ``get_current_user``, ``require_session_token``,
    and the broker's ``require_broker_ticket`` (opaque short-lived ticket,
    not a user session — but still a real auth gate, per AC-G-ticket-reuse
    and AC-G-rbac-fidelity elsewhere in this suite).

    ``app/api/kai.py``'s ``_require_session_credential`` is recognized on the
    same footing: same opaque-credential store, resolved the same way, plus a
    scope check that a broker ticket cannot satisfy. It is the embedded turn
    engine's equivalent gate, not an exemption.
    """
    from app.api.broker import require_broker_ticket
    from app.api.kai import _require_session_credential
    from app.api.otlp import require_otlp_principal
    from app.auth.access import require_admin
    from app.auth.dependencies import get_current_user, require_session_token

    recognized_calls = (
        require_admin,
        get_current_user,
        require_session_token,
        require_broker_ticket,
        _require_session_credential,
        require_otlp_principal,
    )

    offenders = []
    for route in _live_api_routes():
        if route.path in _EXEMPT:
            continue
        if not _is_authenticated(route.dependant, recognized_calls):
            offenders.append(route.path)

    assert not offenders, (
        f"{len(offenders)} /api/* route(s) without a recognized auth dependency:\n  "
        + "\n  ".join(sorted(set(offenders)))
        + "\n\nAdd Depends(require_admin) / Depends(require_resource_access(...)) / "
        "Depends(get_current_user) / Depends(require_session_token) / "
        "Depends(require_broker_ticket) to the route, or — only if it is genuinely "
        "public or authenticated outside the Depends chain (webhook signature, "
        "liveness probe) — add it to _EXEMPT above with a documented reason."
    )


_RESOLVED_BEFORE_AUTH_OK: dict[str, str] = {
    "app.auth.dependencies._get_db": "opens the connection, refuses nothing",
    "src.request_memo.request_memo_scope": "opens the per-request memo, refuses nothing",
    "app.auth.provider_registry.require_provider.<locals>._dep": (
        "sign-in provider state is public anyway: GET /api/auth/login-options lists the enabled providers"
    ),
    "app.api.kai._require_mcp_surface": (
        "503 means the embedded engine is not on this instance; decided before any ticket is inspected on purpose"
    ),
}


def _resolution_order(dependant, acc):
    for sub in dependant.dependencies:
        _resolution_order(sub, acc)
        acc.append(sub.call)
    return acc


def test_auth_resolves_before_feature_gates():
    """On an authenticated /api/* route nothing that can refuse the request
    resolves before authentication, so an anonymous caller gets 401 and
    never learns which features are switched off (TEAG-549). A feature gate
    takes ``Depends(get_current_user)`` (or ``require_admin`` on an
    admin-only surface), as ``require_artifacts_enabled`` does."""
    from app.api.broker import require_broker_ticket
    from app.api.kai import _require_session_credential
    from app.api.otlp import require_otlp_principal
    from app.auth.access import require_admin
    from app.auth.dependencies import get_current_user, require_session_token

    auth_calls = (
        require_admin,
        get_current_user,
        require_session_token,
        require_broker_ticket,
        _require_session_credential,
        require_otlp_principal,
    )

    offenders = []
    for route in _live_api_routes():
        if route.path in _EXEMPT or not _is_authenticated(route.dependant, auth_calls):
            continue
        for call in _resolution_order(route.dependant, []):
            if call in auth_calls:
                break
            name = f"{call.__module__}.{getattr(call, '__qualname__', repr(call))}"
            if name not in _RESOLVED_BEFORE_AUTH_OK:
                offenders.append(f"{sorted(route.methods)} {route.path}: {name}")
                break

    assert not offenders, (
        f"{len(offenders)} route(s) resolve a dependency before authentication:\n  "
        + "\n  ".join(sorted(offenders))
        + "\n\nGive the dependency a Depends(get_current_user) (or Depends(require_admin)) parameter."
    )


def test_admin_check_resolves_before_feature_gates_on_admin_routes():
    from app.api.ui_previews import _person
    from app.auth.access import require_admin
    from app.auth.dependencies import (
        get_current_user,
        reject_keboola_header_credential,
        require_human_credential,
        require_person_credential,
        require_session_token,
    )
    from app.auth.super_admin import require_audit_log_access, require_super_admin, require_transcript_access

    admin_gates = (require_admin, require_super_admin, require_transcript_access, require_audit_log_access)
    credential_checks = (
        get_current_user,
        require_session_token,
        require_person_credential,
        require_human_credential,
        reject_keboola_header_credential,
        _person,
    )

    offenders = []
    for route in _live_api_routes():
        calls = _resolution_order(route.dependant, [])
        if not any(call in admin_gates for call in calls):
            continue
        for call in calls:
            if call in admin_gates:
                break
            if call in credential_checks:
                continue
            name = f"{call.__module__}.{getattr(call, '__qualname__', repr(call))}"
            if name not in _RESOLVED_BEFORE_AUTH_OK:
                offenders.append(f"{sorted(route.methods)} {route.path}: {name}")
                break

    assert not offenders, (
        f"{len(offenders)} admin route(s) resolve a dependency before the admin check, so a non-admin "
        "learns that a feature is off instead of getting 403:\n  "
        + "\n  ".join(sorted(offenders))
        + "\n\nPut Depends(require_admin) before the gate: first in the route's dependencies, or on an "
        "admin router whose dependencies start with it."
    )


def test_exempt_has_no_stale_entries():
    """Every _EXEMPT path must still be a live /api/* route.

    Prevents the exemption list from silently accumulating entries for
    routes that were renamed or removed (which would otherwise make the
    guard above quietly weaker than it looks)."""
    live_paths = {route.path for route in _live_api_routes()}
    stale = set(_EXEMPT) - live_paths
    assert not stale, f"_EXEMPT lists path(s) no longer live (remove them): {sorted(stale)}"
