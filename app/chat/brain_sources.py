from __future__ import annotations

import html
import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.chat.artifact_sources import _cli_text, _result_json
from app.chat.tool_approvals import AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER

logger = logging.getLogger(__name__)

MAX_PAGES = 3
RECENT = timedelta(days=30)
MIN_TITLE_CHARS = 4
_SERVERS = frozenset({AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER})
_ID_LIKE = re.compile(r"(?<![\w-])[\w-]{24}(?![\w-])")
_READER_LINK = re.compile(r"/p/([\w-]{8,64})")
_HEADING = re.compile(r"^# (.+)$", re.MULTILINE)
_MD_ESCAPE = re.compile(r"\\([^\w\s])")


def brain_sources_on() -> bool:
    from src.brain_pages.sync import enabled
    from src.corporate_memory.delivery import autopilot_on, delivery_enabled

    return delivery_enabled() and autopilot_on() and enabled()


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Opened:
    key: str
    title: str

    def is_page(self, page: Any) -> bool:
        return self.key == page.artifact_id or bool(page.url and page.url.endswith(f"/p/{self.key}"))


def _is_brain_page_tool(tool: str) -> bool:
    parts = tool.split("__", 2)
    return len(parts) == 3 and parts[0] == "mcp" and parts[1] in _SERVERS and parts[2] == "brain_page"


def opened_pages(parts: Any) -> list[Opened]:
    if not isinstance(parts, list):
        return []
    found: list[Opened] = []
    for part in parts:
        if not isinstance(part, dict) or part.get("type") != "tool":
            continue
        if part.get("state") != "output-available" or part.get("is_error"):
            continue
        tool = part.get("tool")
        raw = part.get("args")
        args: dict[str, Any] = raw if isinstance(raw, dict) else {}
        if tool == "Bash":
            command = args.get("command")
            if isinstance(command, str) and "memory" in command and "page" in command:
                found += _opened_by_cli(_cli_text(part.get("result")))
        elif isinstance(tool, str) and _is_brain_page_tool(tool):
            page = _result_json(part.get("result")).get("page")
            if isinstance(page, dict) and isinstance(page.get("id"), str):
                found.append(Opened(page["id"], str(page.get("title") or "")))
    return found


def _unescaped(title: str) -> str:
    return html.unescape(_MD_ESCAPE.sub(r"\1", title)).strip()


def _opened_by_cli(text: str) -> list[Opened]:
    body = _result_json(text).get("page")
    if isinstance(body, dict) and isinstance(body.get("id"), str):
        return [Opened(body["id"], str(body.get("title") or ""))]
    keys = list(dict.fromkeys(_READER_LINK.findall(text)))
    titles = [_unescaped(t) for t in _HEADING.findall(text)]
    return [Opened(key, titles[index] if index < len(titles) else "") for index, key in enumerate(keys)]


def _cited_items(sources: dict[str, Any]) -> list[str]:
    return [
        str(claim.get("ref"))
        for claim in sources.get("claims") or []
        if claim.get("kind") == "memory" and claim.get("verified") and claim.get("ref")
    ]


def _title_at(title: str, content: str) -> int:
    words = " ".join(title.split())
    if len(words) < MIN_TITLE_CHARS:
        return -1
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(word) for word in words.split(" ")) + r"(?!\w)"
    match = re.search(pattern, content, re.IGNORECASE)
    return match.start() if match else -1


def might_cite(sources: dict[str, Any], content: str, opened: Iterable[Opened]) -> bool:
    return (
        "/p/" in content
        or _ID_LIKE.search(content) is not None
        or bool(_cited_items(sources))
        or any(_title_at(o.title, content) >= 0 for o in opened)
    )


def _link_at(page: Any, content: str) -> int:
    found = [content.find(page.artifact_id)]
    if page.url and "/p/" in page.url:
        found.append(content.find(page.url[page.url.find("/p/") :]))
    hits = [at for at in found if at >= 0]
    return min(hits) if hits else -1


def cited_pages(
    pages: Sequence[Any], content: str, opened: Iterable[Opened], cited_items: Iterable[str]
) -> list[tuple[Any, list[str]]]:
    opened = list(opened)
    items = list(dict.fromkeys(cited_items))
    ranked: list[tuple[int, int, Any, list[str]]] = []
    for page in pages:
        on_page = [item for item in items if item in page.items]
        at = _link_at(page, content)
        if at < 0 and any(o.is_page(page) for o in opened):
            at = _title_at(page.title, content)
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


def _may_see(reader: Any, item_id: str, taught: dict[str, Any]) -> bool:
    from src.brain_pages.load import org_reader
    from src.brain_pages.panel import revision_admitted
    from src.repositories import memory_items_repo

    item = memory_items_repo().get(item_id, reader=org_reader())
    return item is not None and revision_admitted(reader, item, taught)


def source_lines(
    cited: Sequence[tuple[Any, list[str]]],
    reader: Any,
    *,
    as_of: Any = None,
    now: datetime | None = None,
    may_see: Callable[[Any, str, dict[str, Any]], bool] = _may_see,
) -> list[dict[str, Any]]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo, users_repo

    if not cited:
        return []
    shown: dict[str, int] = {}
    for page, on_page in cited:
        for item in on_page or list(page.items):
            shown[item] = max(shown.get(item, 0), int(page.items.get(item) or 0))
    taught = memory_items_repo().last_taught(
        sorted(shown), reader=MemoryReader.organisation(), as_of=_aware(as_of), upto=shown
    )
    names = users_repo().get_info_by_ids(sorted({p for row in taught.values() for p in row["people"]}))
    now = now or datetime.now(UTC)
    lines: list[dict[str, Any]] = []
    for page, on_page in cited:
        known = [(item, taught[item]) for item in (on_page or list(page.items)) if item in taught]
        newest = max(
            known, key=lambda row: _aware(row[1]["changed_at"]) or datetime.min.replace(tzinfo=UTC), default=None
        )
        changed_at = _aware(newest[1]["changed_at"]) if newest else None
        teacher = _teacher_name(newest[1]["people"], names) if newest else None
        recent = changed_at is not None and teacher is not None and now - changed_at <= RECENT
        if recent and newest is not None and not may_see(reader, newest[0], newest[1]):
            recent = False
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
    def __init__(self, reader: Any | Callable[[], Any]) -> None:
        self._reader = reader
        self._resolved = not callable(reader)
        self._on: bool | None = None
        self._pages: list[Any] | None = None
        self.opened: list[Opened] = []

    def on(self) -> bool:
        if self._on is None:
            try:
                self._on = brain_sources_on()
            except Exception:
                logger.warning("brain sources: switch check failed", exc_info=True)
                self._on = False
        return self._on

    def note(self, message: Any) -> None:
        from app.chat.context_clear import is_context_cleared

        if is_context_cleared(message):
            self.opened = []
        elif getattr(message, "role", None) == "assistant":
            self.note_parts(getattr(message, "parts", None))

    def note_parts(self, parts: Any) -> None:
        for found in opened_pages(parts):
            if found not in self.opened:
                self.opened.append(found)

    def reader(self) -> Any:
        if not self._resolved:
            self._reader = self._reader()
            self._resolved = True
        return self._reader

    def pages(self) -> list[Any]:
        if self._pages is None:
            from src.brain_pages.delivery import readable_pages

            reader = self.reader()
            self._pages = readable_pages(reader) if reader is not None else []
        return self._pages


def attach_brain_sources(
    sources: dict[str, Any],
    content: str | None,
    parts: Any,
    resolver: BrainSourceResolver,
    *,
    as_of: Any = None,
    chat_id: Any = None,
) -> None:
    text = content or ""
    try:
        if not resolver.on():
            return
        resolver.note_parts(parts)
        if not might_cite(sources, text, resolver.opened):
            return
        pages = resolver.pages()
        if not pages:
            return
        cited = cited_pages(pages, text, resolver.opened, _cited_items(sources))
        lines = source_lines(cited, resolver.reader(), as_of=as_of)
    except Exception:
        logger.warning("brain sources: derivation failed for session %s; no Brain line", chat_id, exc_info=True)
        return
    if lines:
        sources["brain"] = lines
