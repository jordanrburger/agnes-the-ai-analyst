from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from src.content_systems import starters

SHOWCASE_SLUG = "showcase"
_PINNED_REF_RE = re.compile(r"`(agnes/[a-z0-9-]+@\d+)`")
_TITLE_RE = re.compile(r"<(?:h1|title)[^>]*>(.*?)</(?:h1|title)>", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class ShippedExample:
    slug: str
    title: str
    html: str
    markdown_source: str | None
    content_system: str | None

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            {
                "title": self.title,
                "html": self.html,
                "markdown_source": self.markdown_source,
                "content_system": self.content_system,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _markdown_title(markdown: str) -> str | None:
    return next((line[2:].strip() for line in markdown.splitlines() if line.startswith("# ")), None)


def _html_title(html: str) -> str | None:
    found = _TITLE_RE.search(html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", found.group(1))).strip() if found else None


def _type_example(slug: str) -> ShippedExample | None:
    markdown = starters.example_markdown(slug)
    html = starters.example_html(slug)
    if markdown is None or html is None:
        return None
    pinned = _PINNED_REF_RE.search(markdown)
    title = _markdown_title(markdown)
    if pinned is None or title is None:
        return None
    return ShippedExample(slug=slug, title=title, html=html, markdown_source=markdown, content_system=pinned.group(1))


def shipped_examples() -> list[ShippedExample]:
    examples = [
        example for entry in starters.manifest()["starters"] if (example := _type_example(entry["slug"])) is not None
    ]
    showcase_html = starters.showcase_html()
    examples.append(
        ShippedExample(
            slug=SHOWCASE_SLUG,
            title=_html_title(showcase_html) or "Writing styles showcase",
            html=showcase_html,
            markdown_source=None,
            content_system=None,
        )
    )
    return examples
