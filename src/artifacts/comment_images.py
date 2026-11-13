from __future__ import annotations

import bisect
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


_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_TICKS = re.compile(r"`+")
_BLANK = re.compile(r"\n[ \t]*(?=\n)")


def _inside(ranges: list[tuple[int, int]], at: int) -> bool:
    return any(start <= at < end for start, end in ranges)


def code_ranges(text: str) -> list[tuple[int, int]]:
    fences: list[tuple[int, int]] = []
    fence: str | None = None
    opened = 0
    offset = 0
    for line in text.splitlines(keepends=True):
        found = _FENCE.match(line)
        if fence is None:
            if found:
                fence, opened = found.group(1), offset
        elif (
            found
            and found.group(1)[0] == fence[0]
            and len(found.group(1)) >= len(fence)
            and not line[found.end() :].strip()
        ):
            fences.append((opened, offset + len(line)))
            fence = None
        offset += len(line)
    if fence is not None:
        fences.append((opened, len(text)))
    barriers = sorted([m.start() for m in _BLANK.finditer(text)] + [edge for fenced in fences for edge in fenced])
    runs = []
    for m in _TICKS.finditer(text):
        if _inside(fences, m.start()):
            continue
        slashes = 0
        while m.start() - slashes > 0 and text[m.start() - slashes - 1] == "\\":
            slashes += 1
        opens = m.end() - m.start() - (slashes % 2)
        runs.append((m.start(), m.end(), opens, bisect.bisect_right(barriers, m.start())))
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(runs):
        start, end, opens, paragraph = runs[index]
        closing = next(
            (
                later
                for later in range(index + 1, len(runs))
                if runs[later][3] == paragraph and runs[later][1] - runs[later][0] == opens
            ),
            None,
        )
        if opens == 0 or closing is None:
            index += 1
            continue
        spans.append((end - opens, runs[closing][1]))
        index = closing + 1
    return fences + spans


def _images(text: str) -> list[re.Match[str]]:
    code = code_ranges(text)
    return [match for match in _IMAGE.finditer(text) if not _inside(code, match.start())]


def lease_holder(user_id: str) -> str:
    return f"comment:{user_id}"


def hashes(body: str | None) -> list[str]:
    found = dict.fromkeys(match.group(2) for match in _images(body or ""))
    return list(found)[:MAX_IMAGES_PER_COMMENT]


def plain(body: str | None) -> str:
    text = body or ""
    out: list[str] = []
    last = 0
    for match in _images(text):
        alt = " ".join(match.group(1).split())
        out.append(text[last : match.start()])
        out.append(f"[image: {alt}]" if alt else "[image]")
        last = match.end()
    out.append(text[last:])
    return "".join(out)


def max_bytes() -> int:
    from app.instance_config import artifacts_limits

    limits = artifacts_limits()
    return min(int(limits["max_comment_image_bytes"]), int(limits["max_asset_bytes"]))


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
