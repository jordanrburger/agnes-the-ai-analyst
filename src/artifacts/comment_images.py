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

_IMAGE = re.compile(
    r"!\[([^\]\n]{0,300})\]\(\s*<?agnes-asset:([0-9a-f]{64})>?"
    r"(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"
)


_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_TICKS = re.compile(r"`+")
_BLANK = re.compile(r"\n[ \t]*(?=\n)")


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
    spans: list[tuple[int, int]] = []
    cursor = 0
    for region_start, region_end in [*fences, (len(text), len(text))]:
        segment: list[tuple[int, int]] = []
        segment_end = -1
        for tick in _TICKS.finditer(text, cursor, region_start):
            run = tick.span()
            if run[0] >= segment_end:
                _pair_ticks(text, segment, spans)
                segment = []
                blank = _BLANK.search(text, run[0], region_start)
                segment_end = blank.start() if blank else region_start
            segment.append(run)
        _pair_ticks(text, segment, spans)
        cursor = region_end
    return sorted(fences + spans)


def _pair_ticks(text: str, runs: list[tuple[int, int]], spans: list[tuple[int, int]]) -> None:
    count = len(runs)
    following = [-1] * count
    latest: dict[int, int] = {}
    for position in range(count - 1, -1, -1):
        start, end = runs[position]
        following[position] = latest.get(end - start, -1)
        latest[end - start] = position
    by_length: dict[int, list[int]] | None = None
    index = 0
    while index < count:
        start, end = runs[index]
        width = end - start
        closing = following[index]
        if start and text[start - 1] == "\\":
            slashes = 1
            while start - slashes > 0 and text[start - slashes - 1] == "\\":
                slashes += 1
            if slashes % 2:
                width -= 1
                if by_length is None:
                    by_length = {}
                    for position, (run_start, run_end) in enumerate(runs):
                        by_length.setdefault(run_end - run_start, []).append(position)
                candidates = by_length.get(width, [])
                found = bisect.bisect_right(candidates, index)
                closing = candidates[found] if found < len(candidates) else -1
        if width == 0 or closing == -1:
            index += 1
            continue
        spans.append((end - width, runs[closing][1]))
        index = closing + 1


def _covered(ranges: list[tuple[int, int]], starts: list[int], at: int) -> bool:
    found = bisect.bisect_right(starts, at) - 1
    return found >= 0 and at < ranges[found][1]


def _images(text: str) -> list[re.Match[str]]:
    if "agnes-asset:" not in text:
        return []
    code = code_ranges(text)
    starts = [start for start, _end in code]
    return [
        match
        for match in _IMAGE.finditer(text)
        if not _covered(code, starts, match.start()) and not _escaped(text, match.start())
    ]


def _escaped(text: str, at: int) -> bool:
    slashes = 0
    while at - slashes > 0 and text[at - slashes - 1] == "\\":
        slashes += 1
    return slashes % 2 == 1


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
