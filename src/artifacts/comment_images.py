from __future__ import annotations

import re
from collections.abc import Callable

from sqlalchemy.engine import Connection

from src.artifacts.asset_refs import assets_repo
from src.artifacts.errors import ArtifactError

THREAD = "comment_thread"
REPLY = "comment_reply"
UPLOAD_CONTENT_TYPE = "application/octet-stream"
MAX_IMAGES_PER_COMMENT = 50

_IMAGE = re.compile(r"!\[([^\]\n]{0,300})\]\(\s*<?agnes-asset:([0-9a-f]{64})>?(?:\s+\"[^\"\n]*\")?\s*\)")


def lease_holder(user_id: str) -> str:
    return f"comment:{user_id}"


def hashes(body: str | None) -> list[str]:
    found = dict.fromkeys(match.group(2) for match in _IMAGE.finditer(body or ""))
    return list(found)[:MAX_IMAGES_PER_COMMENT]


def plain(body: str | None) -> str:
    def label(match: re.Match[str]) -> str:
        alt = " ".join(match.group(1).split())
        return f"[image: {alt}]" if alt else "[image]"

    return _IMAGE.sub(label, body or "")


def max_bytes() -> int:
    from app.instance_config import artifacts_limits

    return int(artifacts_limits()["max_comment_image_bytes"])


def require_upload_content_type(raw: str | None) -> None:
    declared = (raw or "").split(";", 1)[0].strip().lower()
    if declared != UPLOAD_CONTENT_TYPE:
        raise ArtifactError(
            "unsupported_media_type",
            415,
            f"send the image as {UPLOAD_CONTENT_TYPE}",
            hint="the server decides the image type from its bytes",
        )


def require_image(media_class: str) -> None:
    if media_class != "image":
        raise ArtifactError(
            "not_an_image",
            415,
            "only PNG, JPEG, GIF and WebP images can be attached to a comment",
        )


def too_large(limit: int) -> ArtifactError:
    return ArtifactError(
        "image_too_large",
        413,
        f"the image is over the {limit} byte limit for comment images",
        hint="attach a smaller image, or ask an admin to raise artifacts.limits.max_comment_image_bytes",
    )


def link_hook(
    artifact_id: str, author_id: str | None, body: str, holder_kind: str
) -> Callable[[Connection, str], None] | None:
    from src.artifacts.assets import switch_on

    wanted = hashes(body)
    if not wanted or not author_id or not switch_on():
        return None
    repo = assets_repo()
    if repo is None:
        return None

    def hook(conn: Connection, holder_id: str) -> None:
        repo.link_comment(conn, artifact_id, holder_kind, holder_id, wanted, lease_holder=lease_holder(author_id))

    return hook


def release_hook(artifact_id: str, thread_id: str) -> Callable[[Connection], None] | None:
    repo = assets_repo()
    if repo is None:
        return None

    def hook(conn: Connection) -> None:
        repo.release_comment_thread(conn, artifact_id, thread_id)

    return hook
