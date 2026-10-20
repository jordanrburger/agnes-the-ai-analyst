from __future__ import annotations

import re
from datetime import date
from typing import Any

MAX_ITEMS = 8
MAX_SKIPPED_TITLES = 3
SHARE_SUMMARY_CHARS = 160
MENTION_EXCERPT_CHARS = 140
NEUTRAL_KIND = "update"
KIND_WORDS = {
    "comment": "comment",
    "mention": "mention",
    "share": "shared",
    "version": "new version",
    "status": "status",
}

_SPECIAL = re.compile(r"([\\`*_\[\]()!#<>|~&])")
_LEADING_MARKER = re.compile(r"^(\s*)([-+]|\d+(?=[.)]))")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def escape_text(value: Any, limit: int | None = None) -> str:
    text = " ".join(str(value or "").split())
    if limit is not None and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return _LEADING_MARKER.sub(r"\1\\\2", _SPECIAL.sub(r"\\\1", text))


def _safe_url(url: str) -> str:
    return url.replace(" ", "%20").replace("(", "%28").replace(")", "%29").replace("<", "%3C").replace(">", "%3E")


def title_link(title: Any, url: str | None) -> str:
    label = escape_text(title) or "Untitled"
    return f"**[{label}]({_safe_url(url)})**" if url else f"**{label}**"


def plain_link(title: Any, url: str | None) -> str:
    label = escape_text(title) or "Untitled"
    return f"[{label}]({_safe_url(url)})" if url else label


def kind_word(kind: Any) -> str:
    return KIND_WORDS.get(str(kind or ""), NEUTRAL_KIND)


def _count_updates(count: int) -> str:
    return f"{count} update" + ("" if count == 1 else "s")


def _date_label(value: Any) -> str:
    if isinstance(value, str):
        value = date.fromisoformat(value)
    return f"{value:%a} {value.day} {value:%b}"


def _skipped_line(skipped: list[dict[str, Any]], with_items: bool) -> str:
    named = [
        f"{plain_link(entry['artifact_title'], entry.get('artifact_url'))} ({kind_word(entry.get('kind'))})"
        for entry in skipped[:MAX_SKIPPED_TITLES]
    ]
    rest = len(skipped) - len(named)
    if rest:
        named.append(f"and {rest} more")
    lead = "I left out" if with_items else "No updates needed your attention. I left out"
    line = f"{lead} {len(skipped)} smaller update{'' if len(skipped) == 1 else 's'}: {', '.join(named)}."
    return f'{line} Ask me "what did you skip?" to go through them.'


def _unavailable_line(count: int, only: bool) -> str:
    verb = "is" if count == 1 else "are"
    origin = " from yesterday" if only else ""
    return f"{_count_updates(count)}{origin} {verb} no longer available."


def digest_message(view: dict[str, Any], kinds: dict[str, str]) -> str | None:
    items = [item for item in view["items"] if item.get("artifact_title") is not None]
    skipped = [entry for entry in view["skipped"] if entry.get("artifact_title") is not None]
    unavailable = (
        int(view["unavailable_count"]) + (len(view["items"]) - len(items)) + (len(view["skipped"]) - len(skipped))
    )
    if not items and not skipped and not unavailable:
        return None
    blocks = [f"**Your artifacts · {_date_label(view['local_date'])}**"]
    if items:
        shown = items[:MAX_ITEMS]
        lines = []
        for item in shown:
            kind = kind_word(kinds.get(str(item.get("event_id") or "")))
            summary = escape_text(item.get("summary"))
            tail = f" — {summary}" if summary else ""
            lines.append(f"- {title_link(item['artifact_title'], item.get('artifact_url'))} · {kind}{tail}")
        blocks.append(f"{_count_updates(len(items))} worth a look:")
        blocks.append("\n".join(lines))
        if len(items) > len(shown):
            blocks.append(f"and {len(items) - len(shown)} more — ask me to show them.")
    if skipped:
        blocks.append(_skipped_line(skipped, bool(items)))
    if unavailable:
        blocks.append(_unavailable_line(unavailable, not items and not skipped))
    return "\n\n".join(blocks)


def first_sentence(value: Any, limit: int = SHARE_SUMMARY_CHARS) -> str:
    text = " ".join(str(value or "").split())
    return _SENTENCE_END.split(text, maxsplit=1)[0][:limit] if text else ""


def share_message(sharer: str, title: Any, url: str | None, role: str, summary: Any) -> str:
    line = f"**{escape_text(sharer) or 'Someone'}** shared {title_link(title, url)} with you"
    if role:
        line += f" · {escape_text(role[:1].upper() + role[1:])}"
    line += "."
    brief = escape_text(first_sentence(summary), SHARE_SUMMARY_CHARS)
    return f"{line} {brief}" if brief else line


def mention_message(sender: str, title: Any, url: str | None, excerpt: Any) -> str:
    line = f"**{escape_text(sender) or 'Someone'}** mentioned you in {title_link(title, url)}"
    quote = escape_text(excerpt, MENTION_EXCERPT_CHARS)
    return f"{line}: “{quote}”" if quote else f"{line}."


def wake_message(text: Any, title: Any, url: str | None) -> str:
    body = escape_text(text)
    if title is None:
        return body
    return f"{body} — {title_link(title, url)}"
