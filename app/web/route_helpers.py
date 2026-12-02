from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from urllib.parse import quote, urlencode

from fastapi import Request
from fastapi.responses import RedirectResponse
from markupsafe import Markup

from app.instance_config import (
    feature_enabled,
    get_artifacts_apps_merged_enabled,
    get_knowledge_enabled,
    get_named_browse_destinations_enabled,
    get_plugins_destination_enabled,
)
from app.library_page import _LIBRARY_TRUST_DEFAULT
from app.web.browse_destinations import section_owner
from app.web.nav_availability import artifacts_nav_enabled
from src.metric_urls import metric_link
from src.repositories import metric_repo, semantic_model_repo

logger = logging.getLogger(__name__)


SVG_ID_RE = re.compile(r"""\bid\s*=\s*(["'])([^"']+)\1""")


def svg_scope(svg: str | None, scope: str) -> Markup:
    if not svg:
        return Markup("")
    referenced = set(re.findall(r"""url\(\s*["']?#([^"')\s]+)""", svg))
    referenced |= set(re.findall(r"""\bhref\s*=\s*["']#([^"']+)["']""", svg))
    ids = {m.group(2) for m in SVG_ID_RE.finditer(svg)} & referenced
    if not ids:
        return Markup(svg)
    suffix = f"--{scope}"
    alt = "|".join(re.escape(i) for i in sorted(ids, key=len, reverse=True))
    out = re.sub(
        rf"""(\bid\s*=\s*["'])({alt})(["'])""",
        lambda m: f"{m.group(1)}{m.group(2)}{suffix}{m.group(3)}",
        svg,
    )
    out = re.sub(
        rf"""(url\(\s*["']?#)({alt})(["']?\s*\))""", lambda m: f"{m.group(1)}{m.group(2)}{suffix}{m.group(3)}", out
    )
    out = re.sub(
        rf"""(\bhref\s*=\s*["']#)({alt})(["'])""",
        lambda m: f"{m.group(1)}{m.group(2)}{suffix}{m.group(3)}",
        out,
    )
    return Markup(out)


def support_tracker_categorizes() -> bool:
    try:
        from app import support_config

        if support_config.configured() or support_config.pull_can_run():
            return True
    except Exception:
        pass
    try:
        from src.repositories import issue_reports_repo

        return bool(issue_reports_repo().any_external_category())
    except Exception:
        return False


def support_mirror_gap() -> list[tuple[str, str]]:
    try:
        from app import support_config
        from src.repositories import issue_reports_repo

        gap = support_config.outbound_gap()
        return gap if gap and issue_reports_repo().has_unmirrored(cutover_at=support_config.cutover_at()) else []
    except Exception:
        return []


def show_unverified_trust() -> bool:
    try:
        return feature_enabled(
            "library",
            "show_unverified_trust",
            env_var="AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
            default=_LIBRARY_TRUST_DEFAULT,
        )
    except Exception:
        return _LIBRARY_TRUST_DEFAULT


RAIL_DETAIL_BACK: dict[str, tuple[str, str]] = {
    "data_package": ("/library?section=data_package", "All data packages"),
    "memory_domain": ("/library?section=memory_domain", "All memory"),
    "recipe": ("/library?section=recipe", "All recipes"),
    "data_app": ("/apps", "All apps"),
    "plugin": ("/plugins?view=plugins", "All plugins"),
    "skill": ("/plugins?view=skills", "All skills"),
    "agent": ("/agents", "All agents"),
    "files": ("/library?section=files", "Library"),
    "mcp_source": ("/plugins?view=connections", "All connections"),
    "semantics": ("/library#lib-defs", "Library"),
}


RAIL_DETAIL_BACK_LIBRARY: dict[str, tuple[str, str]] = {
    "plugin": ("/library?section=plugin", "All plugins"),
    "skill": ("/library?section=skill", "All skills"),
    "mcp_source": ("/library?section=mcp_source", "All connections"),
}


KNOWLEDGE_DETAIL_BACK: dict[str, tuple[str, str]] = {
    "semantics": ("/knowledge/definitions", "Semantic layer"),
    "decision": ("/knowledge/decisions", "All decisions"),
    "memory_domain": ("/knowledge/memory", "Company memory"),
    "collection": ("/library?view=files", "Documents"),
    "files": ("/library?view=files", "Documents"),
}


def detail_back(kind: str, href: str, label: str, marketplace_tab: str | None = None) -> dict[str, str]:
    if kind == "data_app" and artifacts_nav_enabled() and get_artifacts_apps_merged_enabled():
        return {"href": "/artifacts?kind=App", "label": "Artifacts"}
    if kind in KNOWLEDGE_DETAIL_BACK and get_knowledge_enabled():
        back_href, back_label = KNOWLEDGE_DETAIL_BACK[kind]
        return {"href": back_href, "label": back_label}
    rail = RAIL_DETAIL_BACK.get(kind) if get_plugins_destination_enabled() else RAIL_DETAIL_BACK_LIBRARY.get(kind)
    rail = rail or RAIL_DETAIL_BACK.get(kind)
    if not rail:
        return {"href": "/library", "label": "Library"}
    if get_named_browse_destinations_enabled():
        if kind == "semantics":
            return {"href": "/data-packages", "label": "Data packages"}
        dest = section_owner(kind)
        if dest is not None:
            if marketplace_tab and marketplace_tab in dest.tabs:
                tab_label = dest.tab_labels.get(marketplace_tab, marketplace_tab).lower()
                return {
                    "href": f"{dest.href}?tab={marketplace_tab}",
                    "label": rail[1].replace("All ", f"All {tab_label} ", 1),
                }
            return {"href": dest.href, "label": rail[1]}
    return {"href": rail[0], "label": rail[1]}


def instance_initialized() -> bool:
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_EMAILS

    repo = users_repo()
    seeded = sum(1 for email in SYSTEM_IDENTITY_EMAILS if repo.get_by_email(email))
    return repo.count_all() > seeded


def macos_app_connect_url(request: Request) -> str | None:
    from urllib.parse import quote, urlsplit

    from app.instance_config import get_public_url

    parts = urlsplit((get_public_url() or str(request.base_url)).strip())
    scheme = parts.scheme.lower()
    host = parts.hostname
    if scheme not in ("http", "https") or not host:
        return None
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        return None
    if scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    origin = f"{scheme}://[{host}]" if ":" in host else f"{scheme}://{host}"
    if port and port != (443 if scheme == "https" else 80):
        origin += f":{port}"
    return "agnes://connect?server=" + quote(origin, safe="")


def agent_template_redirect(request: Request) -> RedirectResponse | None:
    qp = request.query_params
    if qp.get("section") == "agent":
        return RedirectResponse(url="/agents", status_code=302)
    new_id = (qp.get("new") or "").strip()
    if not new_id:
        return None
    from app.agent_templates import BUILTIN_PREFIX

    if new_id.startswith(BUILTIN_PREFIX):
        return RedirectResponse(url="/agents", status_code=302)
    try:
        from src.repositories import store_entities_repo

        entity = store_entities_repo().get(new_id)
    except Exception:
        logger.debug("could not resolve /library?new=%s to a store entity", new_id, exc_info=True)
        return None
    if entity and (entity.get("type") or "") == "agent":
        return RedirectResponse(url="/agents", status_code=302)
    return None


def library_redirect_when_named(request: Request) -> RedirectResponse | None:
    qp = request.query_params
    section = qp.get("section")
    if section == "data_package":
        return RedirectResponse(url="/data-packages", status_code=302)
    if section == "recipe":
        return RedirectResponse(url="/data-packages?section=recipe", status_code=302)
    if section == "memory_domain":
        return RedirectResponse(url="/memory", status_code=302)
    if section in ("skill", "plugin"):
        return RedirectResponse(url=f"/marketplace?section={section}", status_code=302)
    if (qp.get("scope") or "") == "available":
        return RedirectResponse(url="/marketplace", status_code=302)
    new_id = (qp.get("new") or "").strip()
    if new_id:
        try:
            from src.repositories import store_entities_repo

            entity = store_entities_repo().get(new_id)
        except Exception:
            logger.debug("could not resolve /library?new=%s to a store entity", new_id, exc_info=True)
            entity = None
        dest = section_owner((entity or {}).get("type") or "") if entity else None
        if dest is not None:
            from urllib.parse import urlencode

            return RedirectResponse(url=f"{dest.href}?{urlencode({'new': new_id})}", status_code=302)
    return None


def registry_href_for_metric(row: dict, metric_name: str, user: dict, conn) -> str | None:
    try:
        from app.api.metrics import _first_inaccessible_table
        from app.web.semantic_layer_view import projected_metric_ids
        from src.rbac import get_accessible_tables

        expected = sorted(mid for mid, name in projected_metric_ids(row).items() if name == metric_name)
        rows = [r for r in (metric_repo().get(mid) for mid in expected) if r]
        if not rows:
            return None
        accessible_ids = get_accessible_tables(user, conn)
        allowed = None if accessible_ids is None else set(accessible_ids)
        visible = [r for r in rows if _first_inaccessible_table(r, allowed) is None]
        if not visible:
            return None
        return metric_link(str(visible[0]["id"]), str(visible[0].get("name") or metric_name))
    except Exception as e:
        logger.warning("/semantic-layer: registry back-link resolution failed: %s", e)
        return None


def readable_model_for_link(slug: str, model_id: str, user: dict, conn) -> dict | None:
    from app.api.semantic_models import _can_read_model
    from src.semantic.effective import effective_row

    wanted = (model_id or "").strip()
    if not wanted:
        row = readable_model_by_slug(slug, user, conn)
    else:
        row = semantic_model_repo().get(wanted)
        if row is None or str(row.get("slug") or "") != slug or not _can_read_model(user, row, conn):
            row = None
    return effective_row(row) if row is not None else None


def readable_model_by_slug(slug: str, user: dict, conn) -> dict | None:
    from app.api.semantic_models import _can_read_model

    candidates = [
        r for r in semantic_model_repo().list_all() if r.get("slug") == slug and _can_read_model(user, r, conn)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    return candidates[0]


RESOURCE_VIEW_FACET_WORDS = {
    "reach": {"everyone": "Everyone", "group": "Groups", "nobody": "Nobody"},
    "tier": {"required": "Automatic", "available": "Optional"},
    "origin": {"admin": "Granted here", "owner": "Shared by an owner", "managed": "Managed elsewhere"},
}


def resource_view_target(params: Mapping[str, str]) -> str | None:
    by = params.get("by")
    resource = params.get("resource") or ""
    if by not in ("resource", "bundle") and not resource.startswith("table:"):
        return None
    carried: dict[str, str] = {}
    for key in ("q", "resource", "kind"):
        if params.get(key):
            carried[key] = params[key]
    for key, words in RESOURCE_VIEW_FACET_WORDS.items():
        values = [words[v] for v in (params.get(key) or "").split(",") if v in words]
        if values:
            carried[key] = ",".join(values)
    query = urlencode(carried)
    return "/admin/access/resources" + (f"?{query}" if query else "")


def access_view_target(request: Request, _user: dict | None = None) -> str | None:
    params = request.query_params
    target = resource_view_target(params)
    if target:
        return target
    if params.get("lens") == "simulate" or params.get("by") == "person" or params.get("user"):
        user_id = params.get("user")
        return f"/admin/access/people?person={quote(user_id, safe='')}" if user_id else "/admin/access/people"
    if params.get("group") and not params.get("open"):
        carried = [("open", params["group"]), *((k, v) for k, v in params.multi_items() if k != "group")]
        return f"/admin/access?{urlencode(carried)}"
    return None


def bound_artifact_chat_supported() -> bool:
    from src.repositories import use_pg

    return use_pg()


def artifact_askable(request: Request, user: dict, pub: dict) -> bool:
    from app.api.chat import user_may_start_chat
    from app.instance_config import artifact_chat_enabled

    return bool(artifact_chat_enabled() and pub.get("chat_enabled") and user_may_start_chat(request.app, user))


def ask_param(question: str | None) -> str:
    return f"&ask={quote(question, safe='')}" if question else ""


def agent_conversation_redirect(request: Request, user: dict) -> str | None:
    from app.middleware.frame_embedding import embedded_page

    if embedded_page(request.scope) is not None:
        return None
    params = request.query_params
    if params.get("artifact"):
        return None
    from src.repositories import agents_repo

    try:
        agent_ref = params.get("agent")
        if agent_ref:
            row = agents_repo().get_runnable_by_slug(user["id"], agent_ref)
            if row and not row.get("is_default"):
                return f"/agents?open={quote(str(row['id']), safe='')}" + ask_param(params.get("q"))
            return None
        session_id = params.get("session")
        if not session_id:
            return None
        from app.api.chat import _conversation_sessions, _live_conversation

        repo = request.app.state.chat_repo
        session = repo.get_session(session_id)
        if session is None or session.user_email != user["email"] or not session.agent_id:
            return None
        row = agents_repo().get_by_id(session.agent_id)
        if not row or row.get("is_default"):
            return None
        from app.chat.agent_conversations import is_topic, topics_enabled

        if is_topic(session) and topics_enabled() and agents_repo().get_runnable_by_slug(user["id"], str(row["id"])):
            return f"/agents?open={quote(str(row['id']), safe='')}&session={quote(session.id, safe='')}" + ask_param(
                params.get("q")
            )
        rows = _conversation_sessions(repo, user, str(row["id"]))
        if not any(s.id == session.id for s in rows):
            return None
        target = f"/agents?open={quote(str(row['id']), safe='')}"
        live = _live_conversation(rows)
        if live is None or live.id != session.id:
            target += f"&session={quote(session.id, safe='')}"
        return target + ask_param(params.get("q"))
    except Exception:
        logger.warning("chat: could not decide whether this link opens an agent conversation", exc_info=True)
        return None


def upgrade_discuss_to_bound(request: Request, user: dict) -> str | None:
    params = request.query_params
    ref = params.get("artifact")
    if not ref or "ask" in params or "session" in params or "action_preview" in params:
        return None
    try:
        from app.artifacts.access import agent_read_level, at_least, resolve_agent_artifact
        from app.instance_config import artifacts_config

        if not artifacts_config().get("enabled") or not bound_artifact_chat_supported():
            return None
        pub = resolve_agent_artifact(ref)
        if pub is None or not at_least(agent_read_level(user, pub, ref), "read"):
            return None
        if not artifact_askable(request, user, pub):
            return None
    except Exception:
        logger.warning("chat: could not decide whether /chat?artifact=%s is askable", ref, exc_info=True)
        return None
    return "/chat?" + urlencode([*params.multi_items(), ("ask", "1")])
