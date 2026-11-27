from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import quote

if TYPE_CHECKING:
    from src.brain_pages.audience import Audience

logger = logging.getLogger(__name__)

MAX_ENTITIES = 20
MIN_TERM_CHARS = 3
ARTIFACT_SCAN = 1000
TRASHED = "trashed"
ARTIFACT = "artifact"
EVERYONE = "everyone"

Known = tuple[str, str, str, str]
Readers = dict[str, frozenset[str]]


@dataclass(frozen=True)
class Entity:
    key: str
    name: str
    kind: str
    url: str


def _origin() -> str | None:
    from app.auth.public_url import shareable_origin

    origin = shareable_origin()
    return origin.rstrip("/") if origin else None


def app_url(path: str) -> str | None:
    origin = _origin()
    return f"{origin}{path}" if origin else None


def _segment(value: object) -> str:
    return quote(str(value), safe="")


def _tables() -> Iterable[Known]:
    from src.repositories import table_registry_repo

    for row in table_registry_repo().list_all():
        path = f"/catalog/t/{_segment(row['id'])}"
        for term in (row.get("id"), row.get("name")):
            yield str(term or ""), "table", f"t:{row['id']}", path


def _data_sources() -> Iterable[Known]:
    from src.repositories import source_connections_repo

    for row in source_connections_repo().list():
        path = f"/connections/{_segment(row['id'])}"
        for term in (row.get("name"), row.get("id")):
            yield str(term or ""), "data_source", f"c:{row['id']}", path


def _skills() -> Iterable[Known]:
    from src.repositories import marketplace_plugins_repo

    for row in marketplace_plugins_repo().list_all():
        path = f"/marketplace/curated/{_segment(row['marketplace_id'])}/{_segment(row['name'])}"
        yield str(row.get("name") or ""), "skill", f"s:{row['marketplace_id']}/{row['name']}", path


def _artifacts() -> Iterable[Known]:
    from app.auth.system_users import is_brain_artifact
    from src.repositories import artifacts_repo

    for row in artifacts_repo().list_all(limit=ARTIFACT_SCAN):
        if row.get("status") == TRASHED or is_brain_artifact(row):
            continue
        path = f"/artifacts/{_segment(row['id'])}"
        for term in (row.get("title"), row.get("id")):
            yield str(term or ""), ARTIFACT, f"a:{row['id']}", path


def artifact_readers() -> Readers:
    from app.artifacts.access import everyone_column_active
    from app.services.library_sharing import share_group_ids_by_resource
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import artifacts_repo

    try:
        shares = share_group_ids_by_resource("artifact")
        out: Readers = {}
        for row in artifacts_repo().list_all(limit=ARTIFACT_SCAN):
            groups = {EVERYONE if g == EVERYONE_TARGET_ID else str(g) for g in shares.get(str(row["id"]), set())}
            if everyone_column_active(row):
                groups.add(EVERYONE)
            out[f"a:{row['id']}"] = frozenset(groups)
        return out
    except Exception:
        logger.warning("brain-pages: artifact sharing lookup failed; no artifact is linked", exc_info=True)
        return {}


def readable_at(groups: frozenset[str] | None, reach: Audience | None) -> bool:
    if not groups:
        return False
    if EVERYONE in groups:
        return True
    if reach is None or reach.everyone or not reach.group_ids:
        return False
    return set(reach.group_ids) <= groups


SOURCES: tuple[Callable[[], Iterable[Known]], ...] = (_tables, _data_sources, _skills, _artifacts)


def _known() -> list[Known]:
    out: list[Known] = []
    for source in SOURCES:
        try:
            out.extend(row for row in source() if len(" ".join(row[0].split())) >= MIN_TERM_CHARS)
        except Exception:
            logger.warning("brain-pages: entity lookup %s failed", source.__name__, exc_info=True)
    return out


def _pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?<!\w[.\-]){re.escape(term)}(?!\w)(?![.\-]\w)", re.IGNORECASE)


def _resolved(known: list[Known]) -> dict[str, tuple[str, str, str]]:
    targets: dict[str, set[tuple[str, str, str]]] = {}
    for term, kind, ref, path in known:
        clean = " ".join(term.split())
        targets.setdefault(clean.lower(), set()).add((kind, ref, path))
    return {term: next(iter(found)) for term, found in targets.items() if len(found) == 1}


def _matches(statement: str, terms: dict[str, tuple[str, str, str]]) -> list[tuple[int, str, tuple[str, str, str]]]:
    lowered = statement.lower()
    spans: list[tuple[int, int, tuple[str, str, str]]] = []
    for term in sorted((t for t in terms if t in lowered), key=lambda t: (-len(t), t)):
        for match in _pattern(term).finditer(statement):
            start, end = match.span()
            if any(start < taken_end and taken_start < end for taken_start, taken_end, _ in spans):
                continue
            spans.append((start, end, terms[term]))
    return [(start, statement[start:end], target) for start, end, target in sorted(spans, key=lambda s: s[0])]


Terms = dict[str, tuple[str, str, str]]


def catalog() -> Terms:
    return _resolved(_known()) if _origin() else {}


def find_entities(
    statements: list[str],
    *,
    terms: Terms | None = None,
    reach: Audience | None = None,
    readers: Readers | None = None,
) -> list[Entity]:
    texts = [" ".join(str(s or "").split()) for s in statements]
    if not any(texts):
        return []
    origin = _origin()
    if not origin:
        return []
    terms = _resolved(_known()) if terms is None else terms
    found: list[Entity] = []
    seen: set[str] = set()
    for text in texts:
        for _start, name, (kind, ref, path) in _matches(text, terms):
            if ref in seen:
                continue
            if kind == ARTIFACT:
                readers = artifact_readers() if readers is None else readers
                if not readable_at(readers.get(ref), reach):
                    continue
            seen.add(ref)
            found.append(Entity(f"e{len(found) + 1}", name, kind, f"{origin}{path}"))
            if len(found) >= MAX_ENTITIES:
                return found
    return found
