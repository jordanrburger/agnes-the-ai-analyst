from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unicodedata import category, normalize

from src.artifacts.errors import ArtifactError, InvalidContent


def validate_memberships(memberships: list[dict]) -> None:
    if len(memberships) > 1000:
        raise ArtifactError("space_index_too_large", 409, "This space exceeds the supported index size")


def project_index(
    space: dict,
    artifact: dict,
    memberships: list[dict],
    resolve_member: Callable[[str], dict[str, Any] | None],
    member_url: Callable[[dict], str | None],
    *,
    limit: int = 50,
    offset: int = 0,
    q: str = "",
) -> dict:
    if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
        raise InvalidContent("Use a limit between 1 and 100 and an offset between 0 and 100000")
    validate_memberships(memberships)
    if not isinstance(q, str) or len(q) > 200:
        raise InvalidContent("Use a filter of at most 200 characters")
    terms = _fold(q).split()
    grouped: dict[str | None, list[dict]] = {}
    partial = False
    for row in memberships:
        member = resolve_member(row["member_artifact_id"])
        if member is None:
            partial = True
            continue
        label = row.get("group_label") or None
        text = _fold(" ".join((str(member["title"]), str(member.get("summary") or ""), str(label or ""))))
        if not all(term in text for term in terms):
            continue
        grouped.setdefault(label, []).append(
            {
                "id": member["id"],
                "title": str(member["title"])[:500],
                "url": member_url(member),
                "summary": str(member.get("summary") or "")[:2000] or None,
                "cover_url": member.get("cover_url"),
                "cover_source": member.get("cover_source"),
                "updated_at": member.get("updated_at"),
                "group_label": label,
            }
        )
    ordered = [item for label, items in grouped.items() if label is not None for item in items]
    ordered.extend(grouped.get(None, []))
    page: dict[str | None, list[dict]] = {}
    for item in ordered[offset : offset + limit]:
        page.setdefault(item["group_label"], []).append(item)
    return {
        "artifact_id": artifact["id"],
        "title": str(artifact["title"])[:500],
        "home_mode": space["home_mode"],
        "index_layout": space["index_layout"],
        "navigation_enabled": space.get("navigation_enabled", True),
        "revision": space["revision"],
        "groups": [{"label": label, "items": items} for label, items in page.items()],
        "partial": partial,
        "next_offset": offset + limit if len(ordered) > offset + limit else None,
    }


def _fold(value: str) -> str:
    return "".join(char for char in normalize("NFD", value.casefold()) if category(char) != "Mn")


def _text(value: str) -> str:
    text = " ".join(value.split())
    for char in "\\`*_{}[]<>()!#|":
        text = text.replace(char, "\\" + char)
    return text


def index_markdown(projection: dict) -> str:
    parts = [f"# {_text(projection['title'])}", f"Space index · curation revision {projection['revision']}"]
    for group in projection["groups"]:
        if group["label"] is not None:
            parts.append(f"## {_text(group['label'])}")
        else:
            parts.append("## Other documents")
        for item in group["items"]:
            title = _text(item["title"])
            url = item.get("url")
            parts.append(f"- [{title}](<{url}>)" if url else f"- {title}")
            if item.get("summary"):
                parts.append(f"  {_text(item['summary'])}")
    if projection["partial"]:
        parts.append("Some connected artifacts are unavailable.")
    if projection["next_offset"] is not None:
        parts.append(f"Continue at offset {projection['next_offset']}.")
    return "\n\n".join(parts) + "\n"
