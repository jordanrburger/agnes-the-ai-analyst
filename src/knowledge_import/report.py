from __future__ import annotations

from collections import defaultdict
from typing import Any

VISIBILITY = "visible_to_connected_account"
LARGE_FILE_BYTES = 200 * 1024 * 1024
MAX_SPACES = 2000
MAX_GROUP_NAMES = 20
MAX_REVIEW_GROUPS = 50
PARTLY_COVERED = {"containers": "only_with_pages_under_them"}
PERVASIVE_FORBIDDEN_RATIO = 5

STAGE_LABELS: dict[str, str] = {
    "spaces_current": "Spaces",
    "spaces_archived": "Archived spaces",
    "space_permissions": "Space permissions",
    "groups": "Group names",
    "pages_current": "Pages",
    "pages_archived": "Archived pages",
    "containers": "Folders, whiteboards, databases and embeds with pages under them",
    "attachments_current": "Attachments",
    "attachments_archived": "Archived attachments",
    "attachment_versions": "Attachment version counts",
}

NOTES = (
    "Everything here is visible to the connected account. Content it cannot see is not listed.",
    "Page restrictions are read in the permissions step, for the spaces you select.",
    "Older versions of an attachment are counted, not sized.",
    "Comment counts come with the import itself, not with this inventory.",
    (
        "Folders, whiteboards, databases and embeds are listed only when pages sit under them; "
        "one with no pages under it is not listed."
    ),
    "Authors are anonymised.",
)

_AGE_LABELS = {
    "d90": "Edited in the last 90 days",
    "y1": "Edited 90 days to 1 year ago",
    "y3": "Edited 1 to 3 years ago",
    "older": "Edited more than 3 years ago",
    "unknown": "No edit date",
}


def _stage_states(progress: dict[str, Any], stages: tuple[str, ...], running: bool) -> dict[str, dict[str, Any]]:
    done = set(progress.get("done") or [])
    not_covered = progress.get("not_covered") or {}
    forbidden = progress.get("forbidden") or {}
    truncated = progress.get("truncated") or {}
    current = progress.get("stage")
    out: dict[str, dict[str, Any]] = {}
    for name in stages:
        if name in not_covered:
            state = "not_covered"
        elif name in done:
            state = "done"
        elif running and name == current:
            state = "running"
        else:
            state = "pending"
        entry: dict[str, Any] = {"label": STAGE_LABELS.get(name, name), "state": state}
        if name in not_covered:
            entry["reason"] = not_covered[name]
        if forbidden.get(name):
            entry["forbidden"] = int(forbidden[name])
        if truncated.get(name):
            entry["truncated"] = int(truncated[name])
        if state == "done" and name in PARTLY_COVERED:
            entry["state"] = "partial"
            entry["reason"] = PARTLY_COVERED[name]
        out[name] = entry
    return out


def _spaces(agg: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in agg["per_space"]:
        key = row["space_id"]
        kind = row["kind"]
        if kind == "page":
            counts[key]["archived_pages" if row["status"] == "archived" else "pages"] += int(row["n"])
        else:
            counts[key][kind + "s"] += int(row["n"])
    attachments = {row["space_id"]: row for row in agg["space_attachments"]}
    access: dict[str, dict[str, Any]] = defaultdict(lambda: {"users": set(), "groups": {}, "other": set()})
    for row in agg["principals"]:
        entry = access[row["space_id"]]
        if row["type"] == "user":
            entry["users"].add(row["pid"])
        elif row["type"] == "group":
            entry["groups"][row["pid"]] = row["name"]
        else:
            entry["other"].add(row["pid"])
    rows = []
    for space in agg["spaces"]:
        sid = space["id"]
        c = counts.get(sid, {})
        a = attachments.get(sid)
        acc = access.get(sid)
        names = sorted({n for n in (acc["groups"].values() if acc else []) if n})
        rows.append(
            {
                "id": sid,
                "key": space["key"],
                "name": space["name"],
                "type": space["type"],
                "status": space["status"],
                "pages": c.get("pages", 0),
                "archived_pages": c.get("archived_pages", 0),
                "folders": c.get("folders", 0),
                "whiteboards": c.get("whiteboards", 0),
                "databases": c.get("databases", 0),
                "embeds": c.get("embeds", 0),
                "attachments": int(a["n"]) if a else 0,
                "attachment_bytes": int(a["bytes"]) if a else 0,
                "read_access": {
                    "users": len(acc["users"]) if acc else 0,
                    "groups": len(acc["groups"]) if acc else 0,
                    "other": len(acc["other"]) if acc else 0,
                    "group_names": names[:MAX_GROUP_NAMES],
                    "group_names_omitted": max(0, len(names) - MAX_GROUP_NAMES),
                },
                "permissions_denied": bool(space.get("denied")),
            }
        )
    rows.sort(key=lambda r: (-(r["pages"] + r["archived_pages"]), r["id"]))
    return rows[:MAX_SPACES], max(0, len(rows) - MAX_SPACES)


def _review_groups(agg: dict[str, Any], patterns: list[str]) -> list[dict[str, Any]]:
    if not patterns:
        return []
    spaces_by_group: dict[str, set[str]] = defaultdict(set)
    for row in agg["principals"]:
        if row["type"] == "group":
            spaces_by_group[row["pid"]].add(row["space_id"])
    flagged: list[dict[str, Any]] = []
    for group in agg["groups"]:
        name = group["name"] or ""
        lowered = name.lower()
        matched = [p for p in patterns if p in lowered]
        if matched:
            flagged.append({"name": name, "spaces": len(spaces_by_group.get(group["id"], ())), "matched": matched[:5]})
    flagged.sort(key=lambda g: (-int(g["spaces"]), str(g["name"])))
    return flagged


def build_report(
    agg: dict[str, Any],
    progress: dict[str, Any],
    *,
    stages: tuple[str, ...],
    patterns: list[str],
    outcome: str | None,
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kinds = {row["kind"]: row for row in agg["kinds"]}

    def count(kind: str) -> int:
        return int(kinds[kind]["n"]) if kind in kinds else 0

    states = _stage_states(progress, stages, running=outcome is None)
    forbidden = {k: int(v) for k, v in (progress.get("forbidden") or {}).items() if v and k in stages}
    forbidden_total = sum(forbidden.values())
    not_covered = {k: v for k, v in states.items() if v["state"] == "not_covered"}
    pages = agg["pages"]
    page_count = count("page")
    spaces, spaces_omitted = _spaces(agg)
    known_spaces = {sp["id"] for sp in agg["spaces"]}
    parents = count("space") + page_count
    reasons = []
    if not_covered:
        reasons.append("stage_not_covered")
    if forbidden_total:
        reasons.append("forbidden_objects")
    truncated = {k: int(v) for k, v in (progress.get("truncated") or {}).items() if v and k in stages}
    if truncated:
        reasons.append("truncated")
    if progress.get("capped"):
        reasons.append("item_cap")
    if outcome in ("cancelled", "failed"):
        reasons.append(outcome)
    complete = None if outcome is None else not reasons
    attachment_bytes = int(kinds["attachment"]["bytes"]) if "attachment" in kinds else 0
    top = agg["top_authors"]
    snap = snapshot or {}
    return {
        "version": 1,
        "visibility": VISIBILITY,
        "complete": complete,
        "incomplete_reasons": reasons,
        "pervasive_forbidden": bool(forbidden_total and forbidden_total * PERVASIVE_FORBIDDEN_RATIO >= max(parents, 1)),
        "stages": states,
        "forbidden": forbidden,
        "truncated": truncated,
        "partly_covered": {k: v["reason"] for k, v in states.items() if v["state"] == "partial"},
        "totals": {
            "spaces": count("space"),
            "pages": page_count,
            "folders": count("folder"),
            "whiteboards": count("whiteboard"),
            "databases": count("database"),
            "embeds": count("embed"),
            "attachments": count("attachment"),
            "attachment_bytes": attachment_bytes,
            "older_attachment_versions": agg["older_attachment_versions"],
            "attachment_versions_unobserved": agg["attachment_versions_unobserved"],
            "unresolved_containers": agg["unresolved_containers"],
        },
        "spaces": spaces,
        "spaces_omitted": spaces_omitted,
        "depth": {
            "max": max((int(r["depth"]) for r in agg["depth"]), default=0),
            "histogram": {str(r["depth"]): int(r["n"]) for r in agg["depth"]},
            "unresolved_pages": max(0, page_count - sum(int(r["n"]) for r in agg["depth"])),
        },
        "age": [
            {"bucket": r["bucket"], "label": _AGE_LABELS.get(r["bucket"], r["bucket"]), "pages": int(r["n"])}
            for r in agg["age"]
        ],
        "files": {
            "over_limit_bytes": LARGE_FILE_BYTES,
            "over_limit_count": agg["large_total"],
            "largest": [{"title": r["title"], "bytes": int(r["size_bytes"])} for r in agg["large"]],
        },
        "authors": {
            "distinct": agg["authors"],
            "top_five_share_percent": round(100 * sum(top) / page_count) if page_count else 0,
        },
        "review_groups": _review_groups(agg, patterns)[:MAX_REVIEW_GROUPS],
        "review_groups_omitted": max(0, len(_review_groups(agg, patterns)) - MAX_REVIEW_GROUPS),
        "reconciliation": {
            "pages_listed": page_count,
            "pages_without_listed_space": agg["pages_without_space"],
            "attachments_without_listed_page": agg["attachments_without_page"],
            "pages_denied": int(pages["denied"]),
            "pages_sum_over_spaces": sum(
                int(r["n"]) for r in agg["per_space"] if r["kind"] == "page" and r["space_id"] in known_spaces
            ),
            "unavailable": ["attachments_declared_by_pages"],
        },
        "requests": {
            "count": int(snap.get("requests", progress.get("requests", 0))),
            "rate_limit": snap.get("rate_limit", progress.get("rate_limit", {})),
        },
        "notes": list(NOTES),
    }
