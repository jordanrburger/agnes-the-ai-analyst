import json
import logging
import os
from typing import Any
from urllib.parse import quote, urlencode

import duckdb
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from app.api.me_debug import require_debug_auth_enabled
from app.auth.access import is_user_admin, require_admin
from app.auth.dependencies import _get_db, get_current_user, get_optional_user
from app.auth.read_scope import get_read_scope
from app.auth.super_admin import guard_protected_account, require_transcript_access
from app.instance_config import (
    get_connect_page_enabled,
    get_knowledge_enabled,
    get_mcp_connector_ui_enabled,
    get_named_browse_destinations_enabled,
    get_plugins_destination_enabled,
)
from app.library_page import facet_values
from app.library_page import facts_repo_if_available as _facts_repo_if_available
from app.artifacts import readable_link
from app.web.csrf import get_or_mint_web_csrf, refresh_web_csrf_cookie, web_csrf_ok
from app.web.shell_templates import _is_debug
from src.repositories import (
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.sharepoint_access.scope import ReadScope

logger = logging.getLogger(__name__)
router = APIRouter(tags=["web"])


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, user: dict | None = Depends(get_optional_user)):
    if user:
        from app.auth._common import resolve_post_login_redirect

        return RedirectResponse(url=resolve_post_login_redirect(user["id"]), status_code=302)
    return RedirectResponse(url="/login", status_code=302)


@router.get("/how-it-works", response_class=HTMLResponse)
def how_it_works_page(
    tool: str | None = None,
    user: dict = Depends(get_current_user),
):
    """Retired: folded into ``/home`` (connect and CLI setup) and the
    documentation (the prose). Answers 302 to ``/home``; the browser keeps the
    ``#connect`` / ``#cli`` fragment, and a known ``?tool=<agent id>`` carries
    over so ``/home`` opens that tool's connector guide."""
    from urllib.parse import quote

    from app.web.agent_registry import get_agent

    base = "/connect" if get_connect_page_enabled() else "/home"
    target = f"{base}?tool={quote(tool)}" if tool and get_agent(tool) else base
    return RedirectResponse(target, status_code=302)


@router.get("/me/ai-connector", response_class=HTMLResponse)
async def me_ai_connector_page(
    user: dict = Depends(get_current_user),
):
    """AI Connector — consolidated into /home#connect.

    Redirects there unconditionally (302, not 301: a permanent redirect is
    cached by the browser forever, so it would be very hard to walk back if
    the consolidation is revisited).

    Checked first (#1024): with the MCP connector UI hidden
    (``mcp.connector_ui_enabled: false`` — a VPN/intranet-only instance whose
    cloud-side MCP clients can never reach the endpoint), this whole page IS
    the surface being hidden, so it bounces home instead."""
    from fastapi.responses import RedirectResponse

    if not get_mcp_connector_ui_enabled():
        return RedirectResponse("/", status_code=302)

    return RedirectResponse("/connect" if get_connect_page_enabled() else "/home#connect", status_code=302)


@router.get("/me/mcp", response_class=HTMLResponse)
@router.get("/me/cowork", response_class=HTMLResponse)
async def me_mcp_redirect(request: Request):
    """Legacy aliases → /me/ai-connector.

    302, not 301: a permanent redirect is cached by the browser forever, so
    it would be very hard to walk back if the routing is revisited.
    """
    from fastapi.responses import RedirectResponse

    return RedirectResponse("/me/ai-connector", status_code=302)


@router.get("/me/stats", response_class=HTMLResponse)
async def me_stats_redirect(request: Request):
    """Legacy redirect — ``/me/stats`` → ``/me/activity``."""
    return RedirectResponse(url="/me/activity", status_code=301)


@router.get("/notifications", response_class=HTMLResponse)
async def notifications_redirect(request: Request, user: dict = Depends(get_current_user)):
    """Redirect the Notifications page's old address to the Inbox, keeping its query."""
    query = request.url.query
    return RedirectResponse(url="/inbox?" + query if query else "/inbox", status_code=308)


@router.get("/activity", response_class=HTMLResponse)
async def activity_alias(request: Request):
    """``/activity`` → ``/me/activity`` — a plain alias for whoever types the
    rail's label rather than following its link, in EITHER
    `named_browse_destinations` state (design doc §3.6). The route stays
    distinct from `/me/stats` (a legacy rename, 301) because this one is not
    correcting an old URL, only meeting a guess; 302 either way, so it is
    never cached against a page this module might one day want to render at
    this path instead.

    Deliberately NOT `/activity-center`: that path is a permanently-cached
    308 to `/admin/activity` (see that route's own docstring) and repointing
    it would strand everyone who has ever followed it — this is a new path
    precisely to avoid touching that one.
    """
    return RedirectResponse(url="/me/activity", status_code=302)


@router.get("/catalog", response_class=HTMLResponse)
async def catalog(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The Catalog is folded into the Library.

    It browsed the same rows the Library already renders — data packages,
    memory domains, marketplace plugins and recipes, off the same
    ``StackResolver.browse()`` — sliced by kind tabs where the Library groups
    by type into collapsible sections. Two destinations for one list, which is
    the split the Library/Memory/Data-apps merge already named as the problem
    (spec 2026-08-12) and never got round to closing here.

    The one thing this page had that the list did not is the "what could I
    add" question, which is now the Library's "Not in stack yet" filter —
    the `?scope=available` this sends arrives with that toggle applied.

    302, not 308, so a reversal is not cached permanently — same reasoning as
    the /corporate-memory, /apps and /stack retirements. The route stays
    registered so bookmarks and old links do not 404, and every detail route
    under it (``/catalog/p/{slug}``, ``/catalog/t/{id}``, ``/catalog/r/{slug}``,
    ``/catalog/semantics``) is untouched: this folds the browse SHELL only.

    With ``named_browse_destinations`` on, the browse the Library used to
    absorb is now Data packages' own page, so this 302s there instead
    (design doc §3.7) — the recipe rows this route also carried moved with
    it (Data packages holds ``data_package`` and ``recipe`` both).
    """
    if get_named_browse_destinations_enabled():
        return RedirectResponse(url="/data-packages", status_code=302)
    target = "/library?view=data" if get_plugins_destination_enabled() else "/library?scope=available"
    return RedirectResponse(url=target, status_code=302)


@router.get("/stack", response_class=HTMLResponse)
async def my_stack_page(user: dict = Depends(get_current_user)):
    """My Stack is retired — folded into the Library (#1088).

    Direction (a) from the issue thread: "the Library absorbs the Stack. No
    migration of functionality is required — it is already there." /library
    already renders every kind My Stack did (data packages, memory domains,
    marketplace plugins, uploads) off the same ``StackResolver.browse()``
    call, with per-row ``stack_state`` membership controls, and its "In
    stack only" toggle (the ``?stack=in_stack`` preset this redirect targets)
    answers the exact question this page existed to answer.

    302, not 308, so a later reversal is not cached permanently — same
    reasoning as the /corporate-memory and /apps retirements (#1278). Route
    kept registered (not removed) so old links, bookmarks and the onboarding
    tour's stored history don't 404.
    """
    return RedirectResponse(url="/library?stack=in_stack", status_code=302)


@router.get("/library/facets/{facet}")
def library_facet_search(
    facet: str,
    q: str = "",
    limit: int = 50,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    return facet_values(_facts_repo_if_available(), facet, q, limit, scope)


@router.get("/artefacts", include_in_schema=False)
async def artefacts_redirect():
    """``/artefacts`` was renamed to ``/library``.

    Kept as a temporary (307, not 308) redirect so existing links, bookmarks
    and the onboarding tour keep working without pinning the old path in
    browser caches.
    """
    return RedirectResponse(url="/library", status_code=307)


@router.get("/agents/templates", include_in_schema=False)
@router.get("/agents/templates/{template_id}", include_in_schema=False)
def agent_templates_address(request: Request, template_id: str = "") -> RedirectResponse:
    query = [
        ("view", "templates"),
        *((("tpl", template_id),) if template_id else ()),
        *((k, v) for k, v in request.query_params.multi_items() if k not in ("view", "tpl", "open")),
    ]
    return RedirectResponse(f"/agents?{urlencode(query)}", status_code=307)


@router.get("/agents/{agent_id}", include_in_schema=False)
async def agent_address(agent_id: str, request: Request) -> RedirectResponse:
    query = [("open", agent_id), *((k, v) for k, v in request.query_params.multi_items() if k != "open")]
    return RedirectResponse(f"/agents?{urlencode(query)}", status_code=307)


@router.get("/catalog/semantics", response_class=HTMLResponse)
async def catalog_semantics(request: Request, user: dict = Depends(get_current_user)):
    """Retired page — a 308 onto the model list's "All metrics" tab (#1707 N5).

    Agnes shipped two pages over one semantic layer: this flat
    ``metric_definitions`` / ``glossary_terms`` projection, and
    ``/semantic-layer``'s stored documents. The split was never a distinction
    a reader could make BEFORE arriving — "metrics" lived here, "the model
    those metrics came from" lived there, and each page's way to the other
    was one line of prose. The projection is now two tabs of the model list
    (``?tab=all_metrics`` / ``?tab=all_glossary``), rendered from the same two
    tables this page read.

    A 308 rather than a deletion, and a 308 rather than a 302: the method and
    body must not be rewritten, and every bookmark, chat citation, skill
    reference and #1850 back link keeps landing. The redirect PRESERVES the
    query string, which is what makes the old deep links survive — they carry
    the filter term as ``?q=<name>`` and the tab as a ``#metrics`` fragment,
    and a fragment never reaches the server. So the tab is supplied here (the
    metrics one, which is where every `q`-carrying link meant to go) and the
    caller's own ``tab`` wins when they named one. The stale fragment rides
    along untouched — the browser re-appends it — and the destination page
    reads it only to correct ``#glossary`` onto the glossary tab.

    Still behind ``get_current_user``: the destination is authenticated, and
    an anonymous 308 into it would only move the login bounce one hop later.
    """
    params: list[tuple[str, str]] = (
        [("tab", request.query_params["tab"])] if request.query_params.get("tab") else [("legacy", "1")]
    )
    params += [(k, v) for k, v in request.query_params.multi_items() if k != "tab"]
    return RedirectResponse(url="/semantic-layer?" + urlencode(params), status_code=307)


@router.get("/corporate-memory", response_class=HTMLResponse)
async def corporate_memory(request: Request, user: dict = Depends(get_current_user)):
    """Retired per-domain Memory browse: 302 to `/memory` when named browse
    destinations are on, else to the Library's Memory section."""
    if get_knowledge_enabled():
        from app.web.spa import knowledge_tab_target

        return RedirectResponse(url=knowledge_tab_target("memory", request.query_params), status_code=302)
    if get_named_browse_destinations_enabled():
        return RedirectResponse(url="/memory", status_code=302)
    return RedirectResponse(url="/library?section=memory_domain", status_code=302)


@router.get("/admin/corporate-memory")
async def corporate_memory_admin(request: Request):
    query = request.url.query
    return RedirectResponse(url="/admin/improvement/items" + (f"?{query}" if query else ""), status_code=308)


@router.get("/activity-center")
async def activity_center_redirect():
    """Legacy URL — redirect to /admin/activity."""
    return RedirectResponse(url="/admin/activity", status_code=308)


@router.post("/auth/logout", response_class=HTMLResponse)
def logout_submit(
    request: Request,
    csrf_token: str = Form(""),
    user: dict | None = Depends(get_optional_user),
):
    """End the session — clear the cookie AND revoke it server-side.

    Issue #1675 (clear the browser's ``access_token`` cookie) and #1676
    (revoke the token so a copy captured before logout — a synced browser
    profile, host malware, a shared machine — stops working too, not only
    the browser that clicked Logout) land together: a client-side-only fix
    leaves every other copy of the token valid for the rest of its 30-day
    ``exp``.

    Requires the double-submit ``web_csrf`` token minted by the GET
    confirmation above (F2) — a state-changing action reachable from a menu
    item on every page must not fire on ambient cookie auth alone, the same
    reasoning the F2 security review applied to :func:`slack_bind_confirm`.
    """
    if not web_csrf_ok(request, csrf_token):
        raise HTTPException(status_code=403, detail="csrf_check_failed")

    if user is not None:
        try:
            from src.repositories import users_repo

            users_repo().revoke_sessions(user["id"])
        except Exception:
            logger.exception("session revocation failed on logout for user %s", user.get("id"))

    from app.auth.public_url import cookie_secure
    from app.instance_config import session_cookie_domain

    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(
        key="access_token",
        path="/",
        domain=session_cookie_domain(),
        secure=cookie_secure(request),
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/admin/view-as")
async def view_as_enter(
    request: Request,
    user_id: str = Form(""),
    csrf_token: str = Form(""),
    next: str = Form(""),
    return_to: str = Form(""),
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
):
    """Begin a read-only view-as session for ``user_id``.

    POST-only and CSRF-gated (``web_csrf`` double-submit, the
    :func:`slack_bind_confirm` shape): a mode change reachable from a menu
    item must not fire on ambient cookie auth alone — security playbook §10,
    which this repo learned from a GET that bound an attacker's Slack identity
    to a victim's account.

    ``Depends(require_admin)`` is the gate. It also makes the mode
    non-nestable for free: while a view-as is active the caller is not an
    admin (``app.auth.access.is_user_admin`` answers False for the narrowed
    subject), so re-entering requires exiting first — and the read-only guard
    refuses this very POST anyway.
    """
    if not web_csrf_ok(request, csrf_token):
        raise HTTPException(status_code=403, detail="csrf_check_failed")
    ticket = _begin_view_as(request, user, user_id, return_to)

    from app.auth.view_as import safe_internal_path

    response = RedirectResponse(url=safe_internal_path(next, "/"), status_code=303)
    _attach_view_as_cookie(response, request, ticket)
    return response


class ViewAsStartRequest(BaseModel):
    user_id: str
    next: str = ""
    return_to: str = ""


class ViewAsStartResponse(BaseModel):
    redirect: str


@router.post("/api/admin/view-as", response_model=ViewAsStartResponse)
async def view_as_enter_json(
    request: Request,
    payload: ViewAsStartRequest,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
):
    """Begin a read-only view-as session for ``user_id`` from the React admin pages.

    The JSON twin of ``POST /admin/view-as``: the same gate, the same
    ``view_as.start`` audit row and the same ticket cookie, with the web CSRF
    token taken from the ``X-CSRF-Token`` header. Returns the page to open;
    the browser navigates there itself.
    """
    if not web_csrf_ok(request, request.headers.get("x-csrf-token", "")):
        raise HTTPException(status_code=403, detail="csrf_check_failed")
    ticket = _begin_view_as(request, user, payload.user_id, payload.return_to)

    from app.auth.view_as import safe_internal_path

    response = JSONResponse({"redirect": safe_internal_path(payload.next, "/")})
    _attach_view_as_cookie(response, request, ticket)
    return response


def _begin_view_as(request: Request, user: dict, user_id: str, return_to: str) -> str:
    from app.auth.dependencies import non_interactive_credential_kind

    credential = non_interactive_credential_kind(request)
    if credential is not None:
        raise HTTPException(status_code=403, detail="view_as_requires_interactive_session")

    from app.auth.view_as import binding_is_possible

    if not binding_is_possible(request.cookies.get("access_token")):
        raise HTTPException(status_code=403, detail="view_as_requires_interactive_session")

    target_id = (user_id or "").strip()
    if not target_id:
        raise HTTPException(status_code=400, detail="user_id is required")
    if target_id == str(user["id"]):
        raise HTTPException(status_code=400, detail="view_as_self")

    target = users_repo().get_by_id(target_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    guard_protected_account(str(target["id"]), user)
    from app.auth.scoring_identity import is_scoring_runner

    if is_scoring_runner(target.get("email")):
        raise HTTPException(status_code=403, detail="view_as_refused_system_identity")
    if not bool(target.get("active", True)):
        raise HTTPException(status_code=400, detail="view_as_inactive_user")

    from app.auth.view_as import sign_ticket
    from src.audit_helpers import log_safe

    ticket = sign_ticket(
        viewer_user_id=str(user["id"]),
        viewer_email=str(user.get("email") or ""),
        target_user_id=str(target["id"]),
        target_email=str(target.get("email") or ""),
        return_to=return_to,
    )

    log_safe(
        user_id=str(user["id"]),
        action="view_as.start",
        resource=f"user:{target['id']}",
        params={"target_user_id": str(target["id"])},
        result="success",
    )
    from app.artifacts.reader_auth import note_view_as_change

    note_view_as_change(str(user["id"]))
    return ticket


def _attach_view_as_cookie(response: Response, request: Request, ticket: str) -> None:
    from app.auth.public_url import cookie_secure
    from app.auth.view_as import VIEW_AS_COOKIE

    response.set_cookie(
        VIEW_AS_COOKIE,
        ticket,
        httponly=True,
        secure=cookie_secure(request),
        samesite="strict",
        path="/",
    )
    refresh_web_csrf_cookie(response, request, get_or_mint_web_csrf(request))


@router.post("/admin/view-as/exit")
async def view_as_exit(
    request: Request,
    csrf_token: str = Form(""),
):
    """End a read-only view-as session — clear the ticket cookie, nothing else.

    The one path ``ViewAsReadOnlyMiddleware`` lets through as a non-GET while
    the mode is active, so it is deliberately the smallest handler in the
    file: it reads no target, writes no state, and touches exactly one cookie.

    It mounts **no auth dependency**, and that is the point rather than an
    oversight. ``get_current_user`` resolves to the TARGET while the mode is
    on, so ``require_admin`` would 403 the very person trying to leave and
    ``get_optional_user`` would hand back an identity that is not the actor's.
    The caller is instead identified by the HttpOnly, server-signed ticket
    itself, and the action is gated by the same ``web_csrf`` double-submit
    token as every other state-changing web POST — a cross-site page can read
    neither.
    """
    from app.auth.public_url import cookie_secure
    from app.auth.view_as import (
        VIEW_AS_COOKIE,
        return_path,
        session_matches_viewer,
        verify_ticket,
    )
    from src.audit_helpers import log_safe

    if not web_csrf_ok(request, csrf_token):
        raise HTTPException(status_code=403, detail="csrf_check_failed")

    ticket = verify_ticket(request.cookies.get(VIEW_AS_COOKIE))
    if ticket is not None and session_matches_viewer(request.cookies.get("access_token"), ticket):
        log_safe(
            user_id=ticket.viewer_user_id,
            action="view_as.end",
            resource=f"user:{ticket.target_user_id}",
            params={"target_user_id": ticket.target_user_id},
            result="success",
        )
    if ticket is not None:
        from app.artifacts.reader_auth import note_view_as_change

        note_view_as_change(ticket.viewer_user_id)

    destination = return_path(ticket)
    response = RedirectResponse(url=destination, status_code=303)
    response.delete_cookie(
        VIEW_AS_COOKIE,
        path="/",
        secure=cookie_secure(request),
        httponly=True,
        samesite="strict",
    )
    return response


@router.get("/install", response_class=HTMLResponse)
async def install_redirect(request: Request):
    """Backwards-compat redirect: /install → /setup (302).

    Using 302 (temporary) rather than 301 (permanent) so browsers/proxies
    don't cache indefinitely — if the path ever changes again, cached 301s
    require manual cache clearing to recover.
    """
    return RedirectResponse(url="/setup", status_code=302)


@router.get("/admin/linked-apps/new")
async def admin_linked_apps_builder(
    request: Request,
    user: dict = Depends(require_admin),
) -> RedirectResponse:
    """The old "new linked app" path. There is no separate create step any
    more — publishing apps is picking a connected server and reading its list
    — so this lands on the page that does it."""
    return RedirectResponse("/admin/linked-apps", status_code=302)


@router.get("/admin/usage")
async def admin_usage_redirect(_user: dict = Depends(require_admin)):
    """Legacy URL — 308 to /admin/telemetry. The page was renamed in the
    platform-telemetry epic to match what's actually shown (tool/skill
    invocations from session JSONLs). Old bookmarks land on the right
    place without breaking."""
    return RedirectResponse(url="/admin/telemetry", status_code=308)


@router.get("/admin/groups", response_class=HTMLResponse)
async def admin_groups_redirect(request: Request, user: dict = Depends(require_admin)):
    """The group LIST is the Access workspace's left column.

    This URL was a full-width table of ``user_groups`` — name, description,
    origin, member and grant counts, created, edit/delete. Every one of
    those is on ``/admin/access`` now: the counts and the origin ride the
    selector rows, the description and the created date are the pane's
    header, and edit/delete are the header's two buttons. What the table
    could not do is the thing the page is for — change what a group can
    use — so the section had two tabs that were both a list of groups.

    ``#table:<id>`` (the /admin/tables deep link) is a fragment, so it never
    reaches the server; the workspace rewrites it to its own ``?resource=``
    spelling client-side. Kept as a 308 rather than deleted: this URL is
    linked from a dozen places, is in the admin keyboard shortcuts, and is
    what an operator's muscle memory types.
    """
    return RedirectResponse(url="/admin/access", status_code=308)


@router.get("/admin/groups/{group_id}", response_class=HTMLResponse)
def admin_group_detail_redirect(
    group_id: str,
    request: Request,
    user: dict = Depends(require_admin),
):
    """A single group is the Access workspace with that group selected.

    The detail page carried a header plus Members and Access tabs. Those
    two tabs are the workspace's two panes, side by side rather than behind
    a switch, and the header is the pane's header — so this page was the
    same three editors reached by a second route, over one pair of tables
    (``user_group_members``, ``resource_grants``). The full roster it owned,
    including each member's origin, is the pane's "Show all N" disclosure.

    ``?group=`` is the shape the workspace already accepted, so the
    selection survives the hop. The 404 on an unknown id stays here: it is
    cheaper and more honest than redirecting to a page that would silently
    open on a different group.
    """
    if not user_groups_repo().get(group_id):
        raise HTTPException(status_code=404, detail="Group not found")
    return RedirectResponse(url=f"/admin/access?group={quote(group_id, safe='')}", status_code=308)


@router.get("/admin/grants", response_class=HTMLResponse)
async def admin_grants_redirect(request: Request, user: dict = Depends(require_admin)):
    """Backward-compat redirect for the page's oldest URL.

    Carries ``?group=`` through, which the Access page reads to preselect a
    group. Keeps the admin gate the destination has, so a non-admin gets 403
    here rather than a 308 naming an internal URL.
    """
    gid = request.query_params.get("group", "").strip()
    target = f"/admin/access?group={quote(gid, safe='')}" if gid else "/admin/access"
    return RedirectResponse(url=target, status_code=308)


@router.get("/admin/initial-workspace", response_class=HTMLResponse)
async def admin_initial_workspace_page(
    request: Request,
    user: dict = Depends(require_admin),
):
    """Merged into /admin/prompts as its "Template repository" tab.

    The repo and the prompts that bind to it were one job split across two
    pages: this page's provenance table sent you to /admin/prompts to change a
    binding, and that page could not offer git mode at all until this one had
    registered a repo. 308 keeps every bookmark and in-page link alive — same
    treatment /admin/agent-prompt and /admin/workspace-prompt got when #622
    folded them into the same page.

    KEEPS ``require_admin`` even though it only redirects — the two sibling
    redirects below carry no gate, and a merge is the wrong moment to copy
    that: this route answered 403 to a non-admin yesterday, and a refactor
    that quietly turns a 403 into a 308 has changed who the endpoint answers,
    not where it points. The target is admin-gated too, so the gate here is
    belt-and-braces rather than the only check.
    """
    return RedirectResponse(url="/admin/prompts?tab=repo", status_code=308)


@router.get("/admin/scheduler-runs")
async def admin_scheduler_runs_redirect(_user: dict = Depends(require_admin)):
    """Scheduler runs is now a filter on the unified Activity page, not a
    standalone view — see the unification done in the platform-telemetry
    epic. Keep the URL as a 308 so existing bookmarks land on the right
    pre-filtered view.
    """
    return RedirectResponse(url="/admin/activity?source=scheduler", status_code=308)


@router.get("/admin/agent-prompt", response_class=HTMLResponse)
async def admin_agent_prompt_page(request: Request):
    """Superseded by /admin/prompts (#622). 308 keeps bookmarks alive."""
    return RedirectResponse(url="/admin/prompts", status_code=308)


@router.get("/admin/workspace-prompt", response_class=HTMLResponse)
async def admin_workspace_prompt_page(request: Request):
    """Superseded by /admin/prompts (#622). 308 keeps bookmarks alive."""
    return RedirectResponse(url="/admin/prompts", status_code=308)


def _redirect_keeping_query(request: Request, target: str) -> RedirectResponse:
    query = request.url.query
    return RedirectResponse(url=f"{target}?{query}" if query else target, status_code=302)


@router.get("/settings", response_class=HTMLResponse, include_in_schema=False)
async def settings_root_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/profile")


@router.get("/me/profile", response_class=HTMLResponse, include_in_schema=False)
async def me_profile_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/profile")


@router.get("/me/connections", response_class=HTMLResponse, include_in_schema=False)
async def me_connections_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/connections")


@router.get("/me/memories", response_class=HTMLResponse, include_in_schema=False)
async def me_memories_redirect(request: Request):
    return _redirect_keeping_query(request, "/settings/memory")


@router.post("/me/profile/refetch-groups", name="me_profile_refetch_groups")
def me_profile_refetch_groups(
    request: Request,
    _: None = Depends(require_debug_auth_enabled),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Re-issue ``fetch_user_groups`` for the current user and return a
    dry-run diff against the cached ``user_group_members`` snapshot,
    writing nothing. Gated behind AGNES_DEBUG_AUTH — a dry-run admin
    debug action, not user-facing content.

    Requires the ``X-CSRF-Token`` header to match the ``web_csrf`` cookie
    issued by the profile page (F2 double-submit; the cookie fallback in the
    auth layer means even JSON POSTs are not automatically CSRF-exempt)."""
    if not web_csrf_ok(request, request.headers.get("x-csrf-token", "")):
        raise HTTPException(status_code=403, detail="csrf_check_failed")
    from app.auth.group_sync import fetch_group_answer

    fetched = fetch_group_answer(user["email"]).groups
    soft_failed = fetched is None
    fetched_list = list(fetched) if fetched else []

    from app.auth.group_sources import google_config

    prefix = google_config.active().group_prefix
    if prefix:
        relevant = [g.lower() for g in fetched_list if g.lower().startswith(prefix)]
    else:
        relevant = [g.lower() for g in fetched_list]

    current_rows = user_group_members_repo().list_google_sync_groups_for_user(user["id"])
    has_ext = any(r.get("external_id") for r in current_rows)
    current_external_ids = {r["external_id"].lower() for r in current_rows if r.get("external_id")}
    current_names = [r["name"] for r in current_rows]

    fetched_set = set(relevant)
    would_add = [] if soft_failed else sorted(fetched_set - current_external_ids)
    would_remove = sorted(current_external_ids - fetched_set) if has_ext and not soft_failed else []

    return {
        "soft_failed": soft_failed,
        "prefix": prefix or None,
        "fetched": fetched_list,
        "fetched_relevant": relevant,
        "current_names": current_names,
        "current_external_ids": sorted(current_external_ids),
        "would_add": would_add,
        "would_remove": would_remove,
        "applied": False,
    }


@router.get("/profile/sessions", response_class=HTMLResponse)
async def profile_sessions_redirect(request: Request):
    """Legacy redirect — ``/profile/sessions`` → ``/me/activity?tab=sessions``."""
    return RedirectResponse(url="/me/activity?tab=sessions", status_code=301)


@router.get("/profile/sessions/{filename}")
def profile_session_download(
    filename: str,
    user: dict = Depends(get_current_user),
):
    """Download one of the caller's own sessions as JSONL.

    An uploaded session is served from `${DATA_DIR}/user_sessions/<current_user.id>/`.
    A session received over telemetry has no file; with the
    `telemetry_session_download` switch on it is rebuilt from its stored events,
    but only when the caller owns it. The filename is a single path
    component ending in `.jsonl`; only a name without a leading `.` or a `..`
    is looked up on disk. Anything else, including another person's
    session, answers 404, never 403, so the existence of other people's
    sessions does not leak.
    """
    import pathlib

    from app.switches import switch_value
    from src.session_telemetry.stored import owned_stored_session, stored_session_turns

    if "/" in filename or "\\" in filename or not filename.endswith(".jsonl"):
        raise HTTPException(status_code=404, detail="Not found")

    user_id = str(user["id"])
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if not filename.startswith(".") and ".." not in filename:
        data_dir = pathlib.Path(os.environ.get("DATA_DIR", "/data")).resolve()
        user_dir = (data_dir / "user_sessions" / user_id).resolve()
        target = (user_dir / filename).resolve()
        try:
            target.relative_to(user_dir)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Not found") from exc
        if target.is_file():
            if _viewed_as_with_sensitivity(user):
                from services.session_pipeline.lib import parse_jsonl

                return _viewed_session(user, parse_jsonl(target), filename, headers)
            return FileResponse(path=str(target), filename=filename, media_type="application/x-ndjson", headers=headers)

    session = None
    if switch_value("telemetry_session_download"):
        session = owned_stored_session((f"telemetry/{filename}", f"{user_id}/{filename}"), user_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Not found")
    if _viewed_as_with_sensitivity(user):
        return _viewed_session(user, stored_session_turns(session), filename, headers)
    payload = "".join(json.dumps(turn, ensure_ascii=False) + "\n" for turn in stored_session_turns(session))
    return Response(content=payload.encode("utf-8"), media_type="application/x-ndjson", headers=headers)


def _viewed_as_with_sensitivity(user: dict) -> bool:
    from app.auth.session_sensitivity import sensitivity_on
    from src.source_access.principal import is_view_as

    return sensitivity_on() and is_view_as(user)


def _viewed_session(user: dict, turns: list[dict], filename: str, headers: dict) -> Response:
    from app.auth.session_sensitivity import visible_turns

    vis, shown = visible_turns(user, turns, owner_id=str(user["id"]), via="profile_session", name=filename)
    if vis.kind == "none":
        raise HTTPException(status_code=404, detail="Not found")
    payload = "".join(json.dumps(turn, ensure_ascii=False) + "\n" for turn in shown)
    return Response(content=payload.encode("utf-8"), media_type="application/x-ndjson", headers=headers)


@router.get("/_debug/throw/http/{code:int}", response_class=HTMLResponse, include_in_schema=False)
async def _debug_throw_http(request: Request, code: int):
    """Dev helper — raise an HTTPException with the given status code.

    Only mounted when DEBUG=1 (gated below). Lets you eyeball the error
    page chrome + debug-toolbar panels for any HTTP status code:
      /_debug/throw/http/404  → 404 page
      /_debug/throw/http/418  → 418 page (custom title falls back to "Error")
      /_debug/throw/http/500  → 500 page rendered via the StarletteHTTPException
                                handler (NOT the unhandled-exception handler —
                                use /_debug/throw/exc for that)
    """
    if not _is_debug():
        raise HTTPException(status_code=404, detail="Not found")
    raise HTTPException(status_code=code, detail=f"Forced {code} via /_debug/throw/http/{code}")


@router.get("/_debug/throw/exc", response_class=HTMLResponse, include_in_schema=False)
async def _debug_throw_exc(request: Request):
    """Dev helper — raise an unhandled exception to exercise the 500 path."""
    if not _is_debug():
        raise HTTPException(status_code=404, detail="Not found")
    payload = {"a": 1}
    return payload["nope"]


@router.get("/ask", include_in_schema=False)
async def ask_landing(user: dict = Depends(get_current_user)):
    """Retired surface (#896). ``/ask`` was a visual-only landing hero whose
    composer just forwarded to ``/chat`` — a cosmetic doorstep in front of the
    real chat, and a dead-end for users without a chat grant. The rail IA now
    lands users on the working chat (``/chat``) or the Library, so ``/ask``
    has no job. Kept as a 302 to ``/`` (not deleted) so any bookmarked/linked
    ``/ask`` resolves through the canonical home route instead of 404ing.
    Its context-line idea outlived it in ``/chat``'s empty state for a while and
    is retired there too — a count of the caller's Stack was a number with no
    action attached.
    """
    return RedirectResponse(url="/", status_code=302)


@router.get("/artifacts/handoff", response_class=HTMLResponse)
def artifacts_handoff(
    request: Request,
    share: str = "",
    n: str = "",
    user: dict | None = Depends(get_optional_user),
):
    """Step 2 of the reader-host handoff: mint a one-time code for ``share``.

    The artifacts host cannot see the main origin's session — deliberately,
    because it also runs author-controlled HTML (see
    ``app/artifacts/reader_auth.py``). So an ``instance``-visibility
    artifact bounces the reader here, where the session DOES exist:

    1. the host set a host-only nonce cookie and sent ``n = sha256(nonce)``;
    2. this route requires an ordinary session, re-checks that this user may
       actually read that artifact, and parks
       ``{user_id, share_id, nonce_hash, host}`` in the coordination backend
       under a key DERIVED from a fresh code, for 60 seconds;
    3. it redirects to ``https://<artifacts host>/_handoff?c=<code>``,
       which redeems the code (delete-on-read), checks the nonce and the host,
       and mints the viewer cookie.

    What each piece buys: the 60-second TTL and delete-on-read make a leaked
    code worthless almost immediately and unusable twice; the nonce binds
    redemption to the browser that started the flow, so a code lifted from a
    log or a ``Referer`` cannot be spent elsewhere; the access re-check here
    means the host never has to be told what a user may read.

    A caller who may NOT read the artifact gets ``404``, not ``403`` — the
    same existence non-leak as the rest of the artifacts API. Neither the
    code nor the nonce is ever logged, on any branch.
    """
    import json as _json
    from html import escape as html_escape

    from app.artifacts.reader_auth import HANDOFF_CODE_TTL_SECONDS, reader_level
    from app.coordination.factory import coordination
    from app.instance_config import artifacts_config, artifacts_origin
    from src.artifacts.secrets import handoff_key, new_handoff_code

    config = artifacts_config()
    host = (config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise HTTPException(status_code=404, detail={"error": "artifacts_disabled"})
    if not share or not n:
        raise HTTPException(status_code=400, detail={"error": "handoff_invalid"})

    if user is None:
        nxt = quote(f"/artifacts/handoff?share={quote(share, safe='')}&n={quote(n, safe='')}", safe="")
        return RedirectResponse(url=f"/login?next={nxt}", status_code=302)

    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get_by_share_id(share)
    if artifact is None or artifact.get("status") == "trashed":
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    from app.auth import view_as as _view_as

    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
    if (
        request.query_params.get("b") != "1"
        and sec_fetch_site in ("cross-site", "same-site")
        and _view_as.active_ticket() is None
        and is_user_admin(str(user["id"]))
    ):
        again = f"/artifacts/handoff?share={quote(share, safe='')}&n={quote(n, safe='')}&b=1"
        bounce = HTMLResponse(
            '<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
            f'<meta http-equiv="refresh" content="0;url={html_escape(again, quote=True)}">'
            f'<p><a href="{html_escape(again, quote=True)}">Continue</a></p>',
        )
        bounce.headers["cache-control"] = "no-store"
        return bounce

    if reader_level(user, artifact) is None:
        from src.artifacts import access_requests as _access_requests

        if _access_requests.request_eligible(artifact, user):
            return RedirectResponse(url=f"/artifacts-access?share={quote(share, safe='')}", status_code=302)
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})

    ticket_payload = {
        "user_id": str(user["id"]),
        "share_id": str(artifact["share_id"]),
        "nonce_hash": n,
        "host": host,
    }
    ticket = _view_as.active_ticket()
    if ticket is not None and ticket.target_user_id == str(user["id"]):
        expires_at = _view_as.ticket_expires_at(request.cookies.get(_view_as.VIEW_AS_COOKIE))
        if expires_at is None:
            raise HTTPException(status_code=403, detail={"error": "view_as_expired"})
        ticket_payload["view_as"] = {"viewer_user_id": ticket.viewer_user_id, "expires_at": int(expires_at)}

    from app.artifacts.reader_auth import origin_binding

    binding = origin_binding(request, str(user["id"]))
    if binding is None:
        raise HTTPException(status_code=403, detail={"error": "handoff_needs_session"})
    ticket_payload["binding"] = binding

    code = new_handoff_code()
    coordination().kv_set(
        handoff_key(code),
        _json.dumps(ticket_payload),
        ttl_s=HANDOFF_CODE_TTL_SECONDS,
    )
    return RedirectResponse(url=f"{artifacts_origin(host)}/_handoff?c={quote(code, safe='')}", status_code=302)


@router.get("/artifacts/open", include_in_schema=False)
def artifacts_open(
    request: Request,
    share: str = "",
    page: str = "",
    page_version: str = "",
    version: str = "",
    comments: str = "",
    user: dict | None = Depends(get_optional_user),
):
    from app.artifacts import viewer_links
    from app.instance_config import artifacts_config
    from src.repositories import artifacts_repo

    config = artifacts_config()
    host = (config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host or not viewer_links.valid_id(share):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    tags = viewer_links.tags_from(request.query_params)
    place = viewer_links.place_from(
        page=page,
        page_version=page_version,
        version=version,
        comments=comments,
        tags=tags,
        space=viewer_links.space_from(request.query_params),
        screen=viewer_links.screen_from(request.query_params),
        lang=viewer_links.lang_from(request.query_params),
    )
    artifact = artifacts_repo().get_by_share_id(share) if user is not None else None
    target = readable_link.open_target(user, artifact, host, share, place)
    response = RedirectResponse(url=target, status_code=302)
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "no-referrer"
    return response


@router.get(readable_link.CARD_PATH, include_in_schema=False)
def artifact_link_card():
    from app.instance_config import artifacts_config

    config = artifacts_config()
    if not config.get("enabled") or not (config.get("host") or "").strip():
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    return readable_link.card_image()


@router.get("/a/{words:path}", include_in_schema=False)
async def artifact_readable_link(request: Request, words: str, user: Any = Depends(get_optional_user)):
    from starlette.concurrency import run_in_threadpool

    from app.artifacts import link_throttle, viewer_links
    from app.instance_config import artifacts_config

    config = artifacts_config()
    host = (config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        return readable_link.not_found()
    if not await link_throttle.admit(request, user):
        return readable_link.throttled()
    return await run_in_threadpool(
        _readable_link_outcome, words, user, host, viewer_links.lang_from(request.query_params)
    )


def _readable_link_outcome(words: str, user: Any, host: str, lang: str | None = None):
    from app.artifacts import viewer_links
    from app.artifacts.access import human_id
    from app.auth.public_url import shareable_origin
    from app.instance_config import artifacts_origin
    from src.artifacts.link_words import normalize
    from src.audit_helpers import log_safe
    from src.repositories import artifacts_repo

    canonical = normalize(words)
    artifact = artifacts_repo().get_by_link_words(canonical) if canonical else None
    origin = shareable_origin()
    if user is not None:
        log_safe(
            user_id=human_id(user),
            action="artifact.read",
            resource=str(artifact["id"]) if artifact is not None else "artifact_link",
            params={"via": "readable_link", "found": artifact is not None and artifact.get("status") != "trashed"},
        )
    if artifact is None or artifact.get("status") == "trashed" or not origin:
        return readable_link.not_found()
    share = str(artifact["share_id"])
    place = viewer_links.place_from(lang=lang)
    if user is not None:
        return readable_link.redirect(readable_link.open_target(user, artifact, host, share, place))
    return readable_link.preview_page(
        artifact,
        readable_url=f"{origin}/a/{canonical}",
        origin=origin,
        reader_target=viewer_links.reader_url(artifacts_origin(host), share, place),
    )


@router.get("/artifacts-preview")
@router.get("/artifacts-filters")
async def artifacts_index_alias(request: Request):
    query = request.url.query
    return RedirectResponse(url=f"/artifacts?{query}" if query else "/artifacts", status_code=308)


def _systems_tab_url(view: str, request: Request) -> str:
    kept = [(k, v) for k, v in request.query_params.multi_items() if k != "view"]
    return "/artifacts?" + urlencode([("view", view), *kept])


@router.get("/artifacts/design-systems", response_class=HTMLResponse)
async def artifacts_design_systems_alias(request: Request):
    return RedirectResponse(url=_systems_tab_url("design-systems", request), status_code=308)


@router.get("/artifacts/content-systems", response_class=HTMLResponse)
async def artifacts_content_systems_alias(request: Request):
    return RedirectResponse(url=_systems_tab_url("content-systems", request), status_code=308)


@router.get("/{full_path:path}", response_class=HTMLResponse, include_in_schema=False)
async def _catch_all_404(request: Request, full_path: str):
    """Catch-all 404 for unmatched routes.

    Provides a matched route so fastapi-debug-toolbar can inject its panels —
    the toolbar bails out of injection when ``matched_route(request)`` is None
    (the case on truly unrouted paths). The actual rendering is delegated to
    ``app.main._html_auth_redirect_handler`` via the raised ``HTTPException``,
    which routes API paths to JSON and HTML paths to the SPA
    error page.
    """
    raise HTTPException(status_code=404, detail="Page not found")
