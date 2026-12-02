from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.artifacts import access as pub_access
from app.artifacts import links_view
from src.artifacts.comment_images import plain
from src.artifacts.errors import ArtifactError
from src.artifacts.lifecycle import visible_status
from src.artifacts.revision_links import backlink_counts
from src.artifacts.sections import NO_SOURCE, OK, TOO_MANY

SWITCH = "artifact_knowledge_spaces"

DEFAULT_MAX_CHARS = 30_000
MIN_MAX_CHARS = 5_000
MAX_MAX_CHARS = 200_000

MAX_VERSIONS = 15
MAX_RECENT_COMMENTS = 20
STATEMENT_CHARS = 500
COMMENT_BODY_CHARS = 500
QUOTE_CHARS = 300
NOTE_CHARS = 300
_OMITTED_RESERVE = 3_500

TITLE_JSON_CHARS = 600
SUMMARY_JSON_CHARS = 1_500
UNAVAILABLE = "unavailable"
MAP_UNAVAILABLE = "map_unavailable"
log = logging.getLogger(__name__)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _size(value: Any) -> int:
    return len(json.dumps(value, default=str, ensure_ascii=False))


def _clip(text: Any, limit: int) -> tuple[str | None, bool]:
    if text is None:
        return None, False
    value = str(text)
    if len(value) <= limit:
        return value, False
    return value[:limit], True


def _clip_json(text: Any, budget: int) -> tuple[str | None, bool]:
    if text is None:
        return None, False
    value = str(text)
    cut = False
    while value and _size(value) > budget:
        value = value[: max(0, int(len(value) * 0.8))]
        cut = True
    return value, cut


def _artifact_block(svc: Any, pub: dict, latest: int | None) -> tuple[dict, list[str]]:
    summary = svc.head_summary(pub)
    title, title_cut = _clip_json(pub.get("title"), TITLE_JSON_CHARS)
    head_summary, summary_cut = _clip_json(summary.get("head_summary"), SUMMARY_JSON_CHARS)
    cuts = [name for name, cut in (("artifact.title", title_cut), ("artifact.head_summary", summary_cut)) if cut]
    block = {
        "id": pub["id"],
        "share_id": pub.get("share_id"),
        "title": title,
        "status": visible_status(pub.get("status")),
        "visibility": pub.get("visibility"),
        "head_mode": pub.get("head_mode"),
        "head_version": pub.get("head_version"),
        "latest_version": latest,
        "head_summary": head_summary,
        "head_keywords": summary.get("head_keywords") or [],
        "design_system_ref": pub.get("design_system_ref"),
        "content_system_ref": pub.get("content_system_ref"),
        "writing_style_ref": pub.get("writing_style_ref"),
        "data_mode": pub.get("data_mode") or "none",
        "updated_at": pub.get("updated_at"),
        "url": svc.reader_urls(pub).get("url"),
    }
    return block, cuts


def headings_of(rows: list[dict], addressable: bool) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        level = int(row["level"])
        if level == 0 or not (row.get("plain") or "").strip():
            continue
        item: dict[str, Any] = {"level": level, "text": row.get("plain") or "", "offset": int(row["start"])}
        if addressable:
            item["id"] = row["id"]
            item["parent_id"] = row.get("parent_id")
        out.append(item)
    return out


def _section_map(svc: Any, pub: dict, number: int) -> dict | None:
    from src.artifacts.pages import home_page_id
    from src.artifacts.section_edit import ensure_map, lookup_maps

    page_id = home_page_id(str(pub["id"]))
    found = lookup_maps([(page_id, number)]).get((page_id, number))
    if found is not None:
        return found
    row = svc.repo.get_version(pub["id"], number)
    if row is None or row.get("state") != "live":
        return None
    return ensure_map(svc, pub["id"], page_id, True, number, row)


def _addressable(svc: Any, actor: Any, pub: dict) -> bool:
    from src.artifacts.pages import PageRef, home_page_id
    from src.artifacts.section_access import may_address_sections

    return may_address_sections(svc, actor, pub, PageRef("home", home_page_id(str(pub["id"])), None))


def _unavailable(frame: dict, reason: str) -> tuple[dict, list[dict]]:
    return {**frame, "status": UNAVAILABLE, "_omit": (reason, 0)}, []


def _outline_block(svc: Any, pub: dict, actor: Any) -> tuple[dict, list[dict]]:
    from sqlalchemy.exc import SQLAlchemyError

    from src.artifacts.agent_access import agent_text
    from src.repository_errors import RequiresPostgresBackend

    number = pub.get("head_version")
    if number is None:
        return {"version": None, "revision": None, "representation": None, "total_chars": 0, "status": NO_SOURCE}, []
    frame: dict[str, Any] = {"version": number, "revision": number}
    try:
        text, representation = agent_text(svc, pub["id"], int(number))
    except ArtifactError as exc:
        return {**frame, "representation": None, "total_chars": 0, "status": UNAVAILABLE, "error": exc.code}, []
    frame.update(representation=representation, total_chars=len(text))
    try:
        found = _section_map(svc, pub, int(number))
    except ArtifactError as exc:
        return {**frame, "status": UNAVAILABLE, "error": exc.code}, []
    except (RequiresPostgresBackend, SQLAlchemyError):
        log.warning("artifacts: no section map for v%s of %s", number, pub["id"], exc_info=True)
        return _unavailable(frame, MAP_UNAVAILABLE)
    if found is None:
        return _unavailable(frame, MAP_UNAVAILABLE)
    if found["status"] == TOO_MANY:
        return {**frame, "status": TOO_MANY, "_omit": (TOO_MANY, int(found["section_count"]))}, []
    if found["status"] != OK:
        return {**frame, "status": found["status"]}, []
    if representation != "author_markdown":
        return _unavailable(frame, "not_markdown")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != found.get("source_sha256"):
        return _unavailable(frame, "source_mismatch")
    return {**frame, "status": OK}, headings_of(list(found["sections"]), _addressable(svc, actor, pub))


def _decision_item(row: dict) -> dict:
    statement, cut = _clip(row.get("statement"), STATEMENT_CHARS)
    return {
        "id": row.get("id"),
        "title": row.get("title"),
        "outcome": row.get("outcome"),
        "statement": statement,
        "statement_truncated": cut,
        "decided_by_name": row.get("decided_by_name"),
        "decided_at": row.get("decided_at"),
        "page_id": row.get("page_id"),
        "version_number": row.get("version_number"),
    }


def _comment_item(svc: Any, pub: dict, row: dict) -> dict:
    selector = row.get("selector")
    selector = selector if isinstance(selector, dict) else {}
    quote, _ = _clip(selector.get("exact"), QUOTE_CHARS)
    body, cut = _clip(None if row.get("body") is None else plain(row.get("body")), COMMENT_BODY_CHARS)
    return {
        "id": row.get("id"),
        "status": row.get("status"),
        "kind": row.get("kind"),
        "origin": row.get("origin"),
        "author_name": row.get("author_name"),
        "page_id": row.get("page_id"),
        "version_number": row.get("version_number"),
        "addressed_in_version": row.get("addressed_in_version"),
        "quote": quote,
        "title": row.get("title"),
        "body": body,
        "body_truncated": cut,
        "reply_count": len(row.get("replies") or []),
        "created_at": row.get("created_at"),
        "url": svc.comment_url(pub, row["id"], page_id=row.get("page_id")) if row.get("id") else None,
    }


def _version_item(row: dict) -> dict:
    note, _ = _clip(row.get("note"), NOTE_CHARS)
    return {
        "number": row.get("number"),
        "title": row.get("title"),
        "note": note,
        "author_user_id": row.get("author_user_id"),
        "author_agent_id": row.get("author_agent_id"),
        "base_version": row.get("base_version"),
        "finalized_at": row.get("finalized_at"),
    }


def _live_data_block(pub: dict, level: str, user: Any) -> dict | None:
    from src.artifacts.audience import require_audience
    from src.artifacts.live_data import live_data_service

    mode = pub.get("data_mode") or "none"
    if mode == "none":
        return None
    try:
        require_audience(pub, reader=user)
    except ArtifactError as exc:
        return {"mode": mode, "error": exc.code, "queries": []}
    live = live_data_service()
    manifest = live.manifest_for(pub)
    sql_by_name: dict[str, Any] = {}
    if pub_access.at_least(level, "manage"):
        sql_by_name = {q.name: q.sql or None for q in live.manifest(pub).queries}
    queries = []
    for entry in manifest.get("queries") or []:
        item = {
            "name": entry.get("name"),
            "description": entry.get("description"),
            "refreshed_at": entry.get("refreshed_at"),
            "stale_seconds": entry.get("stale_seconds"),
            "row_count": entry.get("row_count"),
            "last_error": entry.get("last_error"),
        }
        if entry.get("name") in sql_by_name:
            item["sql"] = sql_by_name[entry["name"]]
        queries.append(item)
    return {"mode": mode, "queries": queries}


def _calls(aid: str) -> dict[str, tuple[str, str]]:
    ref = json.dumps(aid)
    return {
        "pages": (f"artifact_page_list(artifact_id={ref})", f"agnes artifact page list {aid}"),
        "space": (f"artifact_space_members(artifact_id={ref})", f"agnes artifact space members {aid}"),
        "artifact": (f"artifact_get(artifact_id={ref})", f"agnes artifact show {aid} --json"),
        "outline": (
            f"artifact_read(artifact_id={ref}, offset=<heading offset>)",
            f"agnes artifact read {aid} --offset N",
        ),
        "decisions": (f"artifact_decisions(artifact_id={ref})", f"agnes artifact decision list {aid}"),
        "comments.open": (
            f'artifact_comments(artifact_id={ref}, status="open", all_pages=True)',
            f"agnes artifact comments {aid} --status open --all-pages",
        ),
        "comments.recent": (
            f"artifact_comments(artifact_id={ref}, all_pages=True)",
            f"agnes artifact comments {aid} --all-pages",
        ),
        "comment.body": (
            f"artifact_comment_get(artifact_id={ref}, thread_id=<id>)",
            f"agnes artifact comments {aid} --thread ID",
        ),
        "links": (f"artifact_links(artifact_id={ref})", f"agnes artifact connections {aid}"),
        "versions": (f"artifact_versions(artifact_id={ref})", f"agnes artifact versions {aid}"),
        "live_data": (f"artifact_data(artifact_id={ref})", f"agnes artifact data {aid}"),
    }


def space_context(svc: Any, user: Any, pub: dict, actor: dict) -> dict:
    from src.artifacts.spaces import reader_enabled
    from src.artifacts.spaces import service as spaces_service
    from src.artifacts.pages import ArtifactPagesService

    aid = pub["id"]
    pages = ArtifactPagesService(svc).list(actor=actor, artifact_id=aid)
    counts, backlinks_complete = backlink_counts(aid)
    page_items = []
    for page in pages:
        if page.get("head_version") is None:
            continue
        page_id = page["id"]
        page_items.append(
            {
                "id": page_id,
                "canonical_id": page["canonical_id"],
                "kind": page["kind"],
                "title": page["title"],
                "head_version": page["head_version"],
                "reader_url": page.get("reader_url"),
                "source_type": page.get("source_type", "markdown"),
                "backlink_count": counts.get(page["canonical_id"], 0),
                "summary": page.get("summary"),
                "keywords": page.get("keywords") or [],
                "mcp": f"artifact_page_read(artifact_id={json.dumps(aid)}, page_id={json.dumps(page_id)})",
                "cli": f"agnes artifact page read {aid} {page_id}",
            }
        )
    spaces = spaces_service()
    is_space = spaces.repo.get(aid) is not None
    members, partial, _locked = (
        spaces.list_members(user=user, artifact_id=aid) if is_space and not reader_enabled() else ([], False, 0)
    )
    reader_context = {}
    if is_space and reader_enabled():
        projection = spaces.knowledge_index(user=user, artifact_id=aid)
        members = [item for group in projection["groups"] for item in group["items"]]
        partial = projection["partial"]
        reader_context = {
            "home_mode": projection["home_mode"],
            "index_layout": projection["index_layout"],
            "navigation_enabled": projection["navigation_enabled"],
            "revision": projection["revision"],
            "index_error": projection.get("index_error"),
            "next_offset": projection["next_offset"],
            "index_mcp": f'artifact_space_index(artifact_id={json.dumps(aid)}, representation="markdown", offset=0)',
            "index_cli": f"agnes artifact space index {aid} --markdown --offset 0",
        }
    return {
        "pages": page_items,
        "backlinks_complete": backlinks_complete,
        "space": {
            **reader_context,
            "is_space": is_space,
            "partial": partial,
            "members": [
                {
                    "id": member["id"],
                    "title": member["title"],
                    **({"url": member.get("url"), "group_label": member.get("group_label")} if reader_context else {}),
                    "mcp": f"artifact_knowledge(artifact_id={json.dumps(member['id'])})",
                    "cli": f"agnes artifact knowledge {member['id']}",
                }
                for member in members
            ],
        },
    }


def build(
    svc: Any,
    user: Any,
    pub: dict,
    level: str,
    actor: dict,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    space: dict | None = None,
) -> dict:
    max_chars = max(MIN_MAX_CHARS, min(int(max_chars), MAX_MAX_CHARS))
    aid = pub["id"]
    calls = _calls(aid)
    omitted: list[dict] = []

    def omit(call: str, section: str, count: int, reason: str) -> None:
        mcp, cli = calls[call]
        omitted.append({"section": section, "count": count, "reason": reason, "mcp": mcp, "cli": cli})

    versions_all = svc.repo.list_versions(aid)
    latest = versions_all[0]["number"] if versions_all else None
    outline_meta, headings = _outline_block(svc, pub, actor)
    outline_note = outline_meta.pop("_omit", None)

    decision_rows = svc.decisions.list_decisions(actor=actor, artifact_id=aid)["data"]
    current = [_decision_item(r) for r in decision_rows if not r.get("superseded")]
    superseded = len(decision_rows) - len(current)

    listed = svc.list_comments(actor=actor, artifact_id=aid, all_pages=True)
    threads = sorted(listed["data"], key=lambda r: str(r.get("created_at") or ""), reverse=True)
    open_threads = [_comment_item(svc, pub, r) for r in threads if r.get("status") == "open"]
    closed = [r for r in threads if r.get("status") != "open"]
    recent = [_comment_item(svc, pub, r) for r in closed[:MAX_RECENT_COMMENTS]]

    links = links_view.public_links(links_view.visible_links(svc.repo, user, aid))
    versions = [_version_item(r) for r in versions_all[:MAX_VERSIONS]]
    long_notes = {r.get("number") for r in versions_all if len(str(r.get("note") or "")) > NOTE_CHARS}
    long_quotes = {
        r.get("id")
        for r in threads
        if isinstance(r.get("selector"), dict) and len(str(r["selector"].get("exact") or "")) > QUOTE_CHARS
    }
    live = _live_data_block(pub, level, user)

    page_items = (space or {}).get("pages", [])
    backlinks_complete = (space or {}).get("backlinks_complete", True)
    space = (space or {}).get("space", {"is_space": False, "partial": False, "members": []})
    if space.get("index_mcp"):
        calls["space"] = (space["index_mcp"], space["index_cli"])
    artifact_block, artifact_cuts = _artifact_block(svc, pub, latest)
    bundle: dict[str, Any] = {
        "artifact": artifact_block,
        "pages": {"total": len(page_items), "backlinks_complete": backlinks_complete, "data": []},
        "space": {**space, "members": []},
        "outline": {**outline_meta, "headings": []},
        "decisions": {"current": [], "superseded_count": superseded},
        "comments": {"scope": listed.get("scope"), "counts": listed.get("counts"), "open": [], "recent": []},
        "links": {"related": [], "references": [], "referenced_by": []},
        "versions": {"total": len(versions_all), "data": []},
        "live_data": None if live is None else {**live, "queries": []},
        "omitted": [],
        "as_of": {"head_version": pub.get("head_version"), "generated_at": datetime.now(UTC).isoformat()},
        "max_chars": max_chars,
    }

    plan: list[tuple[str, str, list, str, str]] = [
        ("pages", "pages", page_items, "pages", "data"),
        ("space", "space.members", space["members"], "space", "members"),
        ("outline", "outline.headings", headings, "outline", "headings"),
        ("decisions", "decisions", current, "decisions", "current"),
        ("comments.open", "comments.open", open_threads, "comments", "open"),
        ("links", "links.related", links.get("related") or [], "links", "related"),
        ("links", "links.references", links.get("references") or [], "links", "references"),
        ("links", "links.referenced_by", links.get("referenced_by") or [], "links", "referenced_by"),
        ("versions", "versions", versions, "versions", "data"),
        ("comments.recent", "comments.recent", recent, "comments", "recent"),
    ]
    if live is not None:
        plan.append(("live_data", "live_data.queries", live["queries"], "live_data", "queries"))

    def fill(budget: int) -> None:
        omitted.clear()
        for _call, _section, _items, key, slot in plan:
            bundle[key][slot] = []
        used = _size({**bundle, "omitted": []})
        exhausted = False
        for call, section, items, key, slot in plan:
            kept: list = []
            for item in items:
                cost = _size(item) + 1
                if exhausted or used + cost > budget:
                    exhausted = True
                    break
                kept.append(item)
                used += cost
            bundle[key][slot] = kept
            if len(kept) < len(items):
                omit(call, section, len(items) - len(kept), "budget")
        if space.get("index_error"):
            omit("space", "space.members", 0, "cap")
        for section in artifact_cuts:
            omit("artifact", section, 1, "truncated")
        if superseded:
            omit("decisions", "decisions.superseded", superseded, "superseded")
        if len(closed) > MAX_RECENT_COMMENTS:
            omit("comments.recent", "comments.recent", len(closed) - MAX_RECENT_COMMENTS, "cap")
        if len(versions_all) > MAX_VERSIONS:
            omit("versions", "versions", len(versions_all) - MAX_VERSIONS, "cap")
        cut_statements = sum(1 for d in bundle["decisions"]["current"] if d["statement_truncated"])
        if cut_statements:
            omit("decisions", "decisions.statement", cut_statements, "truncated")
        kept_comments = bundle["comments"]["open"] + bundle["comments"]["recent"]
        cut_bodies = sum(1 for c in kept_comments if c["body_truncated"])
        if cut_bodies:
            omit("comment.body", "comments.body", cut_bodies, "truncated")
        cut_quotes = sum(1 for c in kept_comments if c.get("id") in long_quotes)
        if cut_quotes:
            omit("comment.body", "comments.quote", cut_quotes, "truncated")
        cut_notes = sum(1 for v in bundle["versions"]["data"] if v.get("number") in long_notes)
        if cut_notes:
            omit("versions", "versions.note", cut_notes, "truncated")
        if outline_meta.get("error"):
            omit("outline", "outline", 1, outline_meta["error"])
        if outline_note is not None:
            omit("outline", "outline.headings", outline_note[1], outline_note[0])
        bundle["omitted"] = list(omitted)

    budget = max_chars - _OMITTED_RESERVE
    fill(budget)
    while _size(bundle) > max_chars and budget > 0:
        budget -= _size(bundle) - max_chars
        fill(budget)
    if _size(bundle) > max_chars:
        for field, empty in (("head_keywords", []), ("head_summary", None)):
            if bundle["artifact"].get(field):
                bundle["artifact"][field] = empty
                artifact_cuts.append(f"artifact.{field}")
        fill(0)
    return bundle
