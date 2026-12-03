from __future__ import annotations

from typing import Any

from client import Api

ADMIN = "admin"


def _as_person(user_id: str) -> dict[str, Any]:
    return {"id": user_id, "agent_id": None}


def _service() -> Any:
    from src.artifacts.service import service

    return service()


def _new_thread(api: Api, artifact_id: str, spec: dict[str, Any], people: dict[str, Any], admin_id: str) -> str:
    mentions = [admin_id] if spec.get("mention_admin") else None
    if spec["author"] == ADMIN:
        body = {"title": spec["title"], "body": spec["body"], **({"mentions": mentions} if mentions else {})}
        return str(api.post(f"/api/artifacts/{artifact_id}/comments", body)["id"])
    thread = _service().create_comment(
        actor=_as_person(people[spec["author"]]["id"]),
        artifact_id=artifact_id,
        body=spec["body"],
        selector=None,
        version_number=None,
        title=spec["title"],
        mentions=mentions,
        page_id=None,
    )
    return str(thread["id"])


def _reply(api: Api, artifact_id: str, thread_id: str, reply: dict[str, Any], people: dict[str, Any]) -> None:
    if reply["author"] == ADMIN:
        api.post(f"/api/artifacts/{artifact_id}/comments/{thread_id}/replies", {"body": reply["body"]})
        return
    _service().reply(
        actor=_as_person(people[reply["author"]]["id"]),
        artifact_id=artifact_id,
        thread_id=thread_id,
        body=reply["body"],
        mentions=None,
    )


def _status(api: Api, artifact_id: str, thread_id: str, wanted: str, current: str) -> None:
    if wanted == current:
        return
    body: dict[str, Any] = {"status": wanted}
    if wanted == "addressed":
        versions = api.get(f"/api/artifacts/{artifact_id}/versions")["data"]
        body["addressed_in_version"] = max(v["number"] for v in versions)
    api.patch(f"/api/artifacts/{artifact_id}/comments/{thread_id}", body)


def seed(api: Api, world: dict[str, Any], artifact_ids: dict[str, str], people: dict[str, Any], admin_id: str) -> int:
    made = 0
    for spec in world["artifacts"]:
        artifact_id = artifact_ids[spec["key"]]
        threads = {t["title"]: t for t in api.get(f"/api/artifacts/{artifact_id}/comments?all_pages=true")["data"]}
        for comment in spec["comments"]:
            row = threads.get(comment["title"])
            thread_id = row["id"] if row else _new_thread(api, artifact_id, comment, people, admin_id)
            made += 0 if row else 1
            present = len((row or {}).get("replies") or [])
            for reply in comment.get("replies", [])[present:]:
                _reply(api, artifact_id, thread_id, reply, people)
            _status(api, artifact_id, thread_id, comment["status"], (row or {}).get("status", "open"))
    return made
