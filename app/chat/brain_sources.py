from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from app.chat.tool_approvals import AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER

logger = logging.getLogger(__name__)

MAX_PAGES = 3
RECENT = timedelta(days=30)
MIN_TITLE_CHARS = 4
_SERVERS = frozenset({AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER})


def brain_sources_on() -> bool:
    from src.brain_pages.sync import enabled
    from src.corporate_memory.delivery import autopilot_on, delivery_enabled

    return delivery_enabled() and autopilot_on() and enabled()


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _cli_page_ref(command: str) -> str | None:
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    for index in range(len(words) - 1):
        if words[index] == "memory" and words[index + 1] == "page":
            rest = [w for w in words[index + 2 :] if not w.startswith("-")]
            return rest[0] if rest else None
    return None


def opened_refs(tool_calls: Iterable[Any] | None) -> list[str]:
    refs: list[str] = []
    for call in tool_calls or []:
        if not isinstance(call, dict) or call.get("interrupted"):
            continue
        tool = call.get("tool")
        raw = call.get("args")
        args: dict[str, Any] = raw if isinstance(raw, dict) else {}
        if not isinstance(tool, str):
            continue
        if tool == "Bash":
            command = args.get("command")
            ref = _cli_page_ref(command) if isinstance(command, str) and "memory" in command else None
        else:
            parts = tool.split("__", 2)
            named = len(parts) == 3 and parts[0] == "mcp" and parts[1] in _SERVERS and parts[2] == "brain_page"
            ref = args.get("ref") if named else None
        if isinstance(ref, str) and ref.strip():
            refs.append(ref.strip())
    return refs


def _cited_items(sources: dict[str, Any]) -> list[str]:
    return [
        str(claim.get("ref"))
        for claim in sources.get("claims") or []
        if claim.get("kind") == "memory" and claim.get("verified") and claim.get("ref")
    ]


def might_cite(sources: dict[str, Any], content: str, tool_calls: Iterable[Any] | None) -> bool:
    return "/p/" in content or bool(_cited_items(sources)) or bool(opened_refs(tool_calls))


def _link_at(page: Any, content: str) -> int:
    found = [content.find(page.artifact_id)]
    if page.url:
        tail = page.url[page.url.find("/p/") :] if "/p/" in page.url else page.url
        found.append(content.find(tail))
    hits = [at for at in found if at >= 0]
    return min(hits) if hits else -1


def _title_at(page: Any, content: str) -> int:
    title = " ".join(page.title.split())
    if len(title) < MIN_TITLE_CHARS:
        return -1
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(word) for word in title.split(" ")) + r"(?!\w)"
    match = re.search(pattern, content, re.IGNORECASE)
    return match.start() if match else -1


def cited_pages(
    pages: Sequence[Any], content: str, opened: Iterable[str], cited_items: Iterable[str]
) -> list[tuple[Any, list[str]]]:
    from src.brain_pages.delivery import find_page

    opened_ids = {found.artifact_id for ref in opened if (found := find_page(pages, ref)) is not None}
    items = list(dict.fromkeys(cited_items))
    ranked: list[tuple[int, int, Any, list[str]]] = []
    for page in pages:
        on_page = [item for item in items if item in page.items]
        at = _link_at(page, content)
        if at < 0 and page.artifact_id in opened_ids:
            at = _title_at(page, content)
        if at >= 0:
            ranked.append((0, at, page, on_page))
        elif on_page:
            ranked.append((1, min(items.index(i) for i in on_page), page, on_page))
    ranked.sort(key=lambda row: (row[0], row[1], row[2].title.lower(), row[2].artifact_id))
    return [(page, on_page) for _tier, _at, page, on_page in ranked[:MAX_PAGES]]


def _teacher_name(people: Sequence[str], names: dict[str, dict]) -> str | None:
    for person in people:
        name = str((names.get(person) or {}).get("name") or "").strip()
        if name:
            return name
    return None


def source_lines(
    cited: Sequence[tuple[Any, list[str]]], *, as_of: Any = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo, users_repo

    if not cited:
        return []
    wanted = {item for page, on_page in cited for item in (on_page or list(page.items))}
    taught = memory_items_repo().last_taught(sorted(wanted), reader=MemoryReader.organisation(), as_of=_aware(as_of))
    names = users_repo().get_info_by_ids(sorted({p for _at, people in taught.values() for p in people}))
    now = now or datetime.now(UTC)
    lines: list[dict[str, Any]] = []
    for page, on_page in cited:
        known = [taught[i] for i in (on_page or list(page.items)) if i in taught]
        newest = max(known, key=lambda row: _aware(row[0]) or datetime.min.replace(tzinfo=UTC), default=None)
        changed_at = _aware(newest[0]) if newest else None
        teacher = _teacher_name(newest[1], names) if newest else None
        recent = changed_at is not None and teacher is not None and now - changed_at <= RECENT
        lines.append(
            {
                "page_id": page.artifact_id,
                "title": page.title,
                "url": page.url,
                "taught_by": teacher if recent else None,
                "changed_at": changed_at.isoformat() if recent and changed_at else None,
            }
        )
    return lines


class BrainSourceResolver:
    def __init__(self, reader: Any) -> None:
        self._reader = reader
        self._on: bool | None = None
        self._pages: list[Any] | None = None

    def on(self) -> bool:
        if self._on is None:
            try:
                self._on = self._reader is not None and brain_sources_on()
            except Exception:
                logger.warning("brain sources: switch check failed", exc_info=True)
                self._on = False
        return self._on

    def pages(self) -> list[Any]:
        if self._pages is None:
            from src.brain_pages.delivery import readable_pages

            self._pages = readable_pages(self._reader)
        return self._pages


def attach_brain_sources(
    sources: dict[str, Any],
    content: str | None,
    tool_calls: Iterable[Any] | None,
    resolver: BrainSourceResolver,
    *,
    as_of: Any = None,
    chat_id: Any = None,
) -> None:
    text = content or ""
    calls = list(tool_calls or [])
    try:
        if not resolver.on() or not might_cite(sources, text, calls):
            return
        pages = resolver.pages()
        if not pages:
            return
        cited = cited_pages(pages, text, opened_refs(calls), _cited_items(sources))
        lines = source_lines(cited, as_of=as_of)
    except Exception:
        logger.warning("brain sources: derivation failed for session %s; no Brain line", chat_id, exc_info=True)
        return
    if lines:
        sources["brain"] = lines
