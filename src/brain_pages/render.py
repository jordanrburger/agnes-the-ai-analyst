from __future__ import annotations

import hashlib
import re
import string
from dataclasses import dataclass
from functools import cache
from typing import Any

from src.brain_pages.entities import Entity
from src.brain_pages.write import Draft, Sentence

MARKDOWN_SPECIAL = re.compile(r"([\\`*_<>&#|!~${}])")
MARKDOWN_BRACKETS = {"[": "&#91;", "]": "&#93;"}
MARKDOWN_BULLET = re.compile(r"^([-+])")
MARKDOWN_NUMBER = re.compile(r"^(\d+)([.)])")
IN_SHORT_SECTION = -1


def sentence_id(topic_id: str, text: str, occurrence: int) -> str:
    digest = hashlib.sha256(f"{topic_id}\x1f{text}\x1f{occurrence}".encode()).hexdigest()
    return "bs_" + digest[:16]


@dataclass
class RenderedPage:
    markdown: str
    record: dict


def _plain(text: str) -> str:
    return " ".join(str(text or "").split())


@cache
def _linkifier() -> Any:
    from src.artifacts.builder import make_markdown

    return make_markdown().linkify


def _pieces(text: str) -> list[tuple[int, str]]:
    pieces: list[tuple[int, str]] = []
    start = 0
    for found in re.finditer(r"[\\`*_<>&#|!~${}\[\]]", text):
        pieces.append((start, text[start : found.start()]))
        start = found.end()
    pieces.append((start, text[start:]))
    return [(0, text), *pieces]


def _link_chars(text: str) -> set[int]:
    linkify = _linkifier()
    marked: set[int] = set()
    if linkify is None:
        return marked
    for offset, piece in _pieces(text):
        for link in (linkify.match(piece) if piece and linkify.test(piece) else None) or []:
            marked.update(range(offset + link.index, offset + link.last_index))
    return marked


def _md_char(ch: str, in_link: bool) -> str:
    if ch in MARKDOWN_BRACKETS:
        return MARKDOWN_BRACKETS[ch]
    if MARKDOWN_SPECIAL.fullmatch(ch) or (in_link and ch in string.punctuation):
        return "\\" + ch
    return ch


def _md_escape(text: str) -> str:
    marked = _link_chars(text)
    return "".join(_md_char(ch, i in marked) for i, ch in enumerate(text))


def _md_block(text: str) -> str:
    text = MARKDOWN_BULLET.sub(r"\\\1", text)
    return MARKDOWN_NUMBER.sub(r"\1\\\2", text)


def _md_url(url: str) -> str:
    return url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _link_spans(text: str, sentence: Sentence, entities: dict[str, Entity]) -> list[tuple[int, int, Entity]]:
    spans: list[tuple[int, int, Entity]] = []
    seen: set[str] = set()
    for key in sentence.links:
        entity = entities.get(key)
        if entity is None or key in seen or not entity.name:
            continue
        seen.add(key)
        start = text.find(entity.name)
        if start < 0:
            continue
        end = start + len(entity.name)
        if any(start < b and a < end for a, b, _ in spans):
            continue
        spans.append((start, end, entity))
    return sorted(spans, key=lambda span: span[0])


def _sentence_markdown(text: str, sentence: Sentence, entities: dict[str, Entity]) -> str:
    out: list[str] = []
    cursor = 0
    for start, end, entity in _link_spans(text, sentence, entities):
        out.append(_md_escape(text[cursor:start]))
        out.append(f"[{_md_escape(text[start:end])}]({_md_url(entity.url)})")
        cursor = end
    out.append(_md_escape(text[cursor:]))
    return "".join(out)


def render_page(
    draft: Draft,
    *,
    topic_id: str,
    entities: dict[str, Entity],
) -> RenderedPage:
    order: list[str] = []
    recorded: dict[str, dict] = {}
    counts: dict[str, int] = {}

    def render_all(sentences: list[Sentence], section: int) -> list[str]:
        out: list[str] = []
        for sentence in sentences:
            text = _plain(sentence.text)
            if not text:
                continue
            occurrence = counts.get(text, 0)
            counts[text] = occurrence + 1
            sid = sentence_id(topic_id, text, occurrence)
            order.append(sid)
            recorded[sid] = {"text": text, "item_ids": list(sentence.item_ids), "section": section}
            out.append(_sentence_markdown(text, sentence, entities))
        return out

    md = [f"# {_md_escape(_plain(draft.title))}"]
    rendered = render_all(draft.in_short, IN_SHORT_SECTION)
    if rendered:
        md.append("**In short:** " + " ".join(rendered))
    for index, section in enumerate(draft.sections):
        heading = _plain(section.heading)
        if heading:
            md.append(f"## {_md_escape(heading)}")
        for paragraph in section.paragraphs:
            rendered = render_all(paragraph, index)
            if rendered:
                md.append(_md_block(" ".join(rendered)))
    return RenderedPage(markdown="\n\n".join(md) + "\n", record={"order": order, "sentences": recorded})


def space_intro_markdown(title: str) -> str:
    return f"# {_md_escape(_plain(title))}\n"
