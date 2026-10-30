from __future__ import annotations

from urllib.parse import quote, urlencode

from app.artifacts.access import human_id


def content_system_viewer(user: dict) -> str:
    from src.artifacts.service import ArtifactsService

    return ArtifactsService.content_system_viewer(user) or human_id(user)


def content_system_link(ref: str | None, user: dict) -> tuple[str, str | None] | None:
    if not ref:
        return None
    from src.content_systems import resolve

    try:
        found = resolve.resolve(ref, content_system_viewer(user))
    except resolve.ContentSystemError:
        return ref, None
    number = found.ref.rpartition("@")[2]
    return f"{found.title} v{number}", f"/artifacts/content-systems/{quote(found.ref, safe='/@')}"


def design_system_link(ref: str | None, state: str | None) -> tuple[str, str | None] | None:
    if not ref:
        return None
    from src.repositories import design_systems_repo

    ds_id, _, number = ref.partition("@")
    if state == "unresolved" or not number.isdigit():
        return ref, None
    repo = design_systems_repo()
    row = repo.get(ds_id)
    if not row or repo.get_version(row["id"], int(number)) is None:
        return ref, None
    key = row.get("slug") or row["id"]
    return f"{row.get('name') or key} v{number}", "/artifacts?" + urlencode({"view": "systems", "sel": f"design:{key}"})
