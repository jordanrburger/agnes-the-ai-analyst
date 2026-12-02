from __future__ import annotations

from typing import Any

from app.artifacts import access as pub_access
from src.artifacts.errors import ArtifactError, InvalidContent, NotFound
from src.artifacts.lifecycle import status_enabled, visible_status
from src.artifacts.refs import ArtifactRefError, parse_artifact_ref


def _readable(user: Any, artifact: dict | None) -> bool:
    return (
        artifact is not None
        and artifact.get("status") != "trashed"
        and pub_access.effective_level(user, artifact) is not None
    )


def readable(user: Any, artifact: dict | None) -> bool:
    return _readable(user, artifact)


def visible_links(repo: Any, user: Any, artifact_id: str) -> dict:
    rows = repo.link_rows(artifact_id)
    out: dict[str, list[dict]] = {"related": [], "references": [], "referenced_by": []}
    status_on = status_enabled()
    for bucket, entries in rows.items():
        for row in entries:
            other = repo.get(row["other_id"])
            if _readable(user, other):
                out[bucket].append(
                    {
                        "id": other["id"],
                        "title": other["title"],
                        "status": visible_status(other["status"], enabled=status_on),
                        "kind": row["kind"],
                        "source_version": row["source_version"],
                        "created_at": row["created_at"],
                        "source_id": row["source_id"],
                        "target_id": row["target_id"],
                    }
                )
    return out


def public_links(links: dict) -> dict:
    return {
        bucket: [{k: v for k, v in item.items() if k not in ("source_id", "target_id")} for item in items]
        for bucket, items in links.items()
    }


MAX_CONTEXT_DECISIONS = 25


def context_graph(repo: Any, user: Any, artifact: dict, decisions: list[dict] | None = None) -> dict:
    links = visible_links(repo, user, artifact["id"])
    status_on = status_enabled()
    nodes: dict[str, dict] = {
        artifact["id"]: {
            "id": artifact["id"],
            "type": "artifact",
            "title": artifact["title"],
            "status": visible_status(artifact["status"], enabled=status_on),
            "is_center": True,
        }
    }
    edges: list[dict] = []
    for bucket in ("related", "references", "referenced_by"):
        for item in links[bucket]:
            nodes.setdefault(
                item["id"],
                {
                    "id": item["id"],
                    "type": "artifact",
                    "title": item["title"],
                    "status": visible_status(item["status"], enabled=status_on),
                    "is_center": False,
                },
            )
            edges.append({"source": item["source_id"], "target": item["target_id"], "kind": item["kind"]})
    kept = {row["id"] for row in (decisions or [])[:MAX_CONTEXT_DECISIONS]}
    for row in (decisions or [])[:MAX_CONTEXT_DECISIONS]:
        nodes[row["id"]] = {
            "id": row["id"],
            "type": "decision",
            "title": row["title"],
            "outcome": row["outcome"],
            "superseded": bool(row.get("superseded_by_id")),
            "is_center": False,
        }
        edges.append({"source": artifact["id"], "target": row["id"], "kind": "decision"})
        if row.get("supersedes_id") in kept:
            edges.append({"source": row["id"], "target": row["supersedes_id"], "kind": "supersedes"})
    return {"nodes": list(nodes.values()), "edges": edges}


def resolve_target(repo: Any, user: Any, ref: str) -> dict:
    try:
        kind, token = parse_artifact_ref(ref)
    except ArtifactRefError as exc:
        raise InvalidContent(str(exc)) from exc
    if kind == "words":
        target = repo.get_by_link_words(token)
    elif kind == "share":
        target = repo.get_by_share_id(token)
    else:
        target = repo.get(token) or repo.get_by_share_id(token)
    if not _readable(user, target):
        raise NotFound("no such artifact")
    return target  # type: ignore[return-value]


def add_related(repo: Any, user: Any, source: dict, ref: str, created_by: str | None) -> dict:
    target = resolve_target(repo, user, ref)
    if target["id"] == source["id"]:
        raise InvalidContent("an artifact cannot be related to itself")
    created = repo.add_related_link(source["id"], target["id"], created_by)
    return {
        "id": target["id"],
        "title": target["title"],
        "status": visible_status(target["status"]),
        "created": created,
    }


def remove_related(repo: Any, source: dict, target_id: str) -> None:
    if repo.get(target_id) is None:
        raise ArtifactError("link_not_found", 404, "these artifacts are not linked as related")
    if not repo.remove_related_links(source["id"], target_id):
        raise ArtifactError("link_not_found", 404, "these artifacts are not linked as related")
