from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.instance_config import with_brand
from src.brain_pages.naming import is_general_page
from src.brain_pages.render import IN_SHORT_SECTION
from src.corporate_memory.allocation import tokens_for

logger = logging.getLogger(__name__)

INDEX_HEADING = "# Brain pages"
INDEX_LEAD = (
    "Company memory is written up as Brain pages. Below is every page you may read: its title, its link and its "
    '"In short" lines. These lines summarise approved company knowledge; follow decisions and agreed metric '
    "definitions where they differ. When a question touches a page's subject, open the whole page with the "
    "`brain_page` tool (by its id or title) before you answer, and cite the page link when you use it. "
    "`knowledge_search` still finds single memory items."
)
INDEX_SHORT_NOTE = "More pages are not listed here for lack of room: {n}. Open any page by its title with `brain_page`."
PAGE_NOTE_LEAD = (
    "[{brand} note, not written by the user. The Brain page that best matches this question, loaded once for this "
    "conversation. It is approved company knowledge; decisions and agreed metric definitions win where they differ. "
    "Cite its link when you use it.]"
)
MAX_SHORT_CHARS = 600
MIN_MATCH_LEXICAL = 0.05


@dataclass(frozen=True)
class Page:
    artifact_id: str
    title: str
    url: str | None
    version: int
    in_short: tuple[str, ...]
    sentences: tuple[tuple[int, str], ...] = ()
    items: dict[str, int] = field(default_factory=dict)
    in_short_items: tuple[str, ...] = ()
    filtered: bool = False
    general: bool = False

    def refs(self) -> list[tuple[str, int]]:
        return [(item_id, revision) for item_id, revision in self.items.items() if revision]

    def in_short_refs(self) -> list[tuple[str, int]]:
        return [(i, self.items[i]) for i in self.in_short_items if self.items.get(i)]

    def summary(self) -> str:
        return " ".join(self.in_short)

    def match_text(self) -> str:
        body = " ".join(text for _section, text in self.sentences)
        return f"{self.summary()} {body}"[:4000]


def _plain(text: Any) -> str:
    return " ".join(str(text or "").split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _dismissed_away(sentence: dict, dismissed: frozenset[str]) -> bool:
    return any(str(i) in dismissed for i in sentence.get("item_ids") or [])


def _page_from(
    artifact: dict, topic: dict, record: dict | None, url: str | None, dismissed: frozenset[str] = frozenset()
) -> Page:
    record = record or {}
    sentences = record.get("sentences") or {}
    ordered = [
        sentences[sid]
        for sid in record.get("order") or []
        if isinstance(sentences.get(sid), dict) and not _dismissed_away(sentences[sid], dismissed)
    ]
    in_short = [s for s in ordered if s.get("section") == IN_SHORT_SECTION]
    body = tuple((int(s.get("section") or 0), _plain(s.get("text"))) for s in ordered if s not in in_short)
    short_items = tuple(dict.fromkeys(str(i) for s in in_short for i in s.get("item_ids") or []))
    cited = {str(i) for s in sentences.values() if isinstance(s, dict) for i in s.get("item_ids") or []}
    kept = {str(i) for s in ordered for i in s.get("item_ids") or []}
    items = {
        str(k): int(v or 0)
        for k, v in (record.get("items") or {}).items()
        if str(k) not in dismissed and (str(k) in kept or str(k) not in cited)
    }
    return Page(
        artifact_id=str(artifact["id"]),
        general=is_general_page(topic),
        title=_plain(artifact.get("title")) or _plain(topic.get("title")) or "Untitled page",
        url=url,
        version=int(artifact.get("head_version") or 0),
        in_short=tuple(_plain(s.get("text")) for s in in_short if _plain(s.get("text"))),
        sentences=body,
        items=items,
        in_short_items=short_items,
        filtered=any(
            isinstance(sentences.get(sid), dict) and _dismissed_away(sentences[sid], dismissed)
            for sid in record.get("order") or []
        ),
    )


def _replaced_in_run() -> frozenset[str]:
    from src.brain_testing.context import current_test_run
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    if current_test_run() is None:
        return frozenset()
    return memory_items_repo().shadowed_ids(reader=MemoryReader.organisation())


def _dismissed_for(subject: Any) -> frozenset[str]:
    from src.corporate_memory.delivery import audience_for, autopilot_on

    replaced = _replaced_in_run()
    if not autopilot_on():
        return replaced
    return audience_for(subject).dismissed | replaced


def readable_pages(subject: Any) -> list[Page]:
    from app.instance_config import artifacts_config
    from src.artifacts.service import reader_urls_for
    from src.brain_pages.access import readable_brain_ids
    from src.repositories import artifacts_repo, brain_pages_repo

    readable = readable_brain_ids(subject)
    if not readable:
        return []
    dismissed = _dismissed_for(subject)
    repo = brain_pages_repo()
    config = artifacts_config()
    pages: list[Page] = []
    for topic in repo.topics():
        artifact_id = str(topic.get("artifact_id") or "")
        if not artifact_id or artifact_id not in readable or topic.get("closed_at") or topic.get("moved_to_topic_id"):
            continue
        artifact = artifacts_repo().get(artifact_id)
        if artifact is None or artifact.get("status") == "trashed":
            continue
        record = repo.page_record(artifact_id, int(artifact.get("head_version") or 0))
        page = _page_from(artifact, topic, record, reader_urls_for(artifact, config).get("url"), dismissed)
        if dismissed and (record or {}).get("items") and not page.items:
            continue
        if page.in_short or page.sentences:
            pages.append(page)
    return sorted(pages, key=lambda p: (p.title.lower(), p.artifact_id))


def index_entry(page: Page, *, with_summary: bool = True) -> str:
    head = f"- **{page.title}** (page id `{page.artifact_id}`)" + (f": {page.url}" if page.url else "")
    if not with_summary or not page.in_short:
        return head
    return f"{head}\n  In short: {_clip(page.summary(), MAX_SHORT_CHARS)}"


@dataclass(frozen=True)
class PageIndex:
    text: str
    pages: list[Page]
    summarised: list[Page]
    unlisted: int
    tokens: int
    covered: dict[str, int] = field(default_factory=dict)

    def refs(self) -> list[tuple[str, int]]:
        found: dict[str, int] = {}
        for page in self.summarised:
            found.update(dict(page.in_short_refs()))
        return list(found.items())

    def payload(self) -> dict:
        return {
            "pages": [
                {"id": p.artifact_id, "title": p.title, "url": p.url, "in_short": list(p.in_short)} for p in self.pages
            ],
            "unlisted": self.unlisted,
            "token_estimate": self.tokens,
            "text": self.text,
        }


def build_index(pages: Sequence[Page], budget_tokens: int | None) -> PageIndex | None:
    if not pages:
        return None
    head = f"{INDEX_HEADING}\n\n{INDEX_LEAD}\n\n"
    used = tokens_for(head)
    lines: list[str] = []
    listed: list[Page] = []
    summarised: list[Page] = []
    remaining = list(pages)
    for index, page in enumerate(remaining):
        full = index_entry(page) + "\n"
        short = index_entry(page, with_summary=False) + "\n"
        reserve = sum(tokens_for(index_entry(p, with_summary=False) + "\n") for p in remaining[index + 1 :])
        if budget_tokens is None or used + tokens_for(full) + reserve <= budget_tokens:
            lines.append(full)
            used += tokens_for(full)
            listed.append(page)
            if page.in_short:
                summarised.append(page)
        elif used + tokens_for(short) <= budget_tokens:
            lines.append(short)
            used += tokens_for(short)
            listed.append(page)
    unlisted = len(pages) - len(listed)
    tail = f"\n{INDEX_SHORT_NOTE.format(n=unlisted)}\n" if unlisted else ""
    text = head + "".join(lines) + tail
    while unlisted and budget_tokens is not None and lines and tokens_for(text) > budget_tokens:
        lines.pop()
        dropped = listed.pop()
        summarised = [p for p in summarised if p is not dropped]
        unlisted += 1
        tail = f"\n{INDEX_SHORT_NOTE.format(n=unlisted)}\n"
        text = head + "".join(lines) + tail
    covered: dict[str, int] = {}
    for page in listed:
        if page.general:
            continue
        for item_id, revision in page.items.items():
            covered[item_id] = max(covered.get(item_id, 0), revision)
    return PageIndex(
        text=text, pages=listed, summarised=summarised, unlisted=unlisted, tokens=tokens_for(text), covered=covered
    )


def page_index(subject: Any, budget_tokens: int | None) -> PageIndex | None:
    from src.brain_pages.sync import enabled

    if subject is None or not enabled():
        return None
    try:
        return build_index(readable_pages(subject), budget_tokens)
    except Exception:
        logger.exception("brain pages: the page index could not be built; the session starts without it")
        return None


def page_text(page: Page) -> str:
    from src.artifacts.service import service

    if page.filtered:
        return _rebuilt(page)
    try:
        found = service().read_source(page.artifact_id, page.version or None)
    except Exception:
        logger.warning("brain pages: source of %s unreadable; rebuilt from its sentences", page.artifact_id)
        found = None
    if found is not None and found[0].startswith("text/markdown") and found[1].strip():
        return found[1].strip()
    return _rebuilt(page)


def _rebuilt(page: Page) -> str:
    parts = [f"# {page.title}"]
    if page.in_short:
        parts.append("**In short:** " + page.summary())
    sections: dict[int, list[str]] = {}
    for section, text in page.sentences:
        sections.setdefault(section, []).append(text)
    parts += [" ".join(texts) for _section, texts in sorted(sections.items())]
    return "\n\n".join(parts)


def render_page(page: Page) -> str:
    link = f"\nLink: {page.url}" if page.url else ""
    return f"Brain page `{page.artifact_id}`: {page.title}{link}\n\n{page_text(page)}\n"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def find_page(pages: Sequence[Page], ref: str) -> Page | None:
    wanted = _norm(ref)
    if not wanted:
        return None
    for page in pages:
        if page.artifact_id == ref.strip() or _norm(page.title) == wanted:
            return page
    partial = [p for p in pages if wanted in _norm(p.title)]
    return partial[0] if len(partial) == 1 else None


def best_page(pages: Sequence[Page], question: str) -> Page | None:
    from src.corporate_memory.retrieval import Candidate, CandidateIndex, default_embedder, lexical_score

    question = _plain(question)
    if not pages or not question:
        return None
    candidates = [Candidate("page", p.artifact_id, p.title, p.match_text()) for p in pages]
    try:
        ranked = CandidateIndex(candidates, embed=default_embedder()).rank(question, k=1)
    except Exception:
        logger.warning("brain pages: page match by embedding failed; matching by words", exc_info=True)
        ranked = []
    if ranked:
        return next(p for p in pages if p.artifact_id == ranked[0][0].id)
    scored = sorted(((lexical_score(question, c.text), c.id) for c in candidates), reverse=True)
    if scored and scored[0][0] >= MIN_MATCH_LEXICAL:
        return next(p for p in pages if p.artifact_id == scored[0][1])
    return None


def matched_page_note(page: Page) -> str:
    return f"{with_brand(PAGE_NOTE_LEAD)}\n\n{render_page(page)}\n[End of the Brain page note.]\n\n"
