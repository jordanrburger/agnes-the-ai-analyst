from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.artifacts import access as pub_access
from app.artifacts import links_view
from src.artifacts.comment_images import plain
from src.artifacts.errors import ArtifactError
from src.artifacts.revision_links import backlink_counts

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

_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_NOT_PARAGRAPH = re.compile(r"^ {0,3}(?:[-*+][ \t]|\d{1,9}[.)][ \t]|>|\||([-*_])(?:[ \t]*\1){2,}[ \t]*$|[ \t]*$)")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
TITLE_JSON_CHARS = 600
SUMMARY_JSON_CHARS = 1_500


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


def outline(text: str) -> list[dict]:
    headings: list[dict] = []
    fence: tuple[str, int] | None = None
    lines = text.splitlines(keepends=True)
    start = 0
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() in ("---", "..."):
                start = index + 1
                break
    offset = sum(len(line) for line in lines[:start])
    paragraph: tuple[list[str], int] | None = None
    for line in lines[start:]:
        stripped = line.rstrip("\r\n")
        fenced = _FENCE.match(stripped)
        if fenced:
            run = fenced.group(1)
            if fence is None:
                if not (run[0] == "`" and "`" in fenced.group(2)):
                    fence = (run[0], len(run))
            elif run[0] == fence[0] and len(run) >= fence[1] and not fenced.group(2).strip():
                fence = None
            paragraph = None
        elif fence is None:
            underline = _SETEXT.match(stripped)
            match = _HEADING.match(stripped)
            if underline and paragraph is not None:
                level = 1 if underline.group(1)[0] == "=" else 2
                headings.append({"level": level, "text": " ".join(paragraph[0]), "offset": paragraph[1]})
                paragraph = None
            elif match:
                if (match.group(2) or "").strip():
                    headings.append({"level": len(match.group(1)), "text": match.group(2).strip(), "offset": offset})
                paragraph = None
            elif _NOT_PARAGRAPH.match(stripped) or stripped.startswith(("    ", "\t")):
                paragraph = None
            elif paragraph is None:
                paragraph = ([stripped.strip()], offset)
            else:
                paragraph[0].append(stripped.strip())
        offset += len(line)
    return headings


def _artifact_block(svc: Any, pub: dict, latest: int | None) -> tuple[dict, list[str]]:
    summary = svc.head_summary(pub)
    title, title_cut = _clip_json(pub.get("title"), TITLE_JSON_CHARS)
    head_summary, summary_cut = _clip_json(summary.get("head_summary"), SUMMARY_JSON_CHARS)
    cuts = [name for name, cut in (("artifact.title", title_cut), ("artifact.head_summary", summary_cut)) if cut]
    block = {
        "id": pub["id"],
        "share_id": pub.get("share_id"),
        "title": title,
        "status": pub.get("status"),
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


def _outline_block(svc: Any, pub: dict) -> tuple[dict, list[dict]]:
    from src.artifacts.agent_access import agent_text

    number = pub.get("head_version")
    if number is None:
        return {"version": None, "representation": None, "total_chars": 0}, []
    try:
        text, representation = agent_text(svc, pub["id"], int(number))
    except ArtifactError as exc:
        return {"version": number, "representation": None, "total_chars": 0, "error": exc.code}, []
    return {"version": number, "representation": representation, "total_chars": len(text)}, outline(text)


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


def _live_data_block(pub: dict, level: str) -> dict | None:
    from src.artifacts.audience import require_audience
    from src.artifacts.live_data import live_data_service

    mode = pub.get("data_mode") or "none"
    if mode == "none":
        return None
    try:
        require_audience(pub)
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
    outline_meta, headings = _outline_block(svc, pub)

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
    live = _live_data_block(pub, level)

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
