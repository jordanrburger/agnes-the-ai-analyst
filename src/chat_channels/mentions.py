from __future__ import annotations

import re
from collections.abc import Iterable

MAX_RECIPIENTS = 50

HANDLE_END = r"(?![\w@\uff20+-]|\.\w|'\w)"

_TOKEN = re.compile(r"(?<![\w@.])@((?:[\w.+-]|(?<=\w)'(?=\w)){1,64}(?:@[\w-]{1,63}(?:\.[\w-]{1,63})+)?)" + HANDLE_END)


def agent_mentioned(text: str, slug: str | None) -> bool:
    if not slug:
        return False
    return re.search(rf"(?<![\w@.]){re.escape('@' + slug)}{HANDLE_END}", text, re.IGNORECASE) is not None


def _local_part(email: str) -> str:
    return email.split("@", 1)[0].lower()


def handles(members: Iterable[dict], *, reserved: str | None = None) -> dict[str, str]:
    rows = [(m["user_id"], str(m["email"]).lower()) for m in members if m.get("email")]
    counts: dict[str, int] = {}
    for _uid, email in rows:
        counts[_local_part(email)] = counts.get(_local_part(email), 0) + 1
    taken = (reserved or "").lower()
    out: dict[str, str] = {}
    for uid, email in rows:
        local = _local_part(email)
        out[uid] = email if counts[local] > 1 or local == taken else local
    return out


def resolve_person_mentions(
    text: str,
    members: Iterable[dict],
    *,
    author_user_id: str,
    agent_slug: str | None = None,
) -> list[str]:
    by_handle = {handle: uid for uid, handle in handles(members, reserved=agent_slug).items()}
    found: list[str] = []
    for match in _TOKEN.finditer(text):
        token = match.group(1).rstrip(".").lower()
        uid = by_handle.get(token)
        if uid is not None and uid != author_user_id and uid not in found:
            found.append(uid)
            if len(found) >= MAX_RECIPIENTS:
                break
    return found
