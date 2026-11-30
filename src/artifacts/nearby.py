from __future__ import annotations

import math
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import sqlalchemy as sa

from src.artifacts import nearby_common_terms, search_mirror
from src.artifacts.nearby_explanation import explanation
from src.artifacts.search_models import deadline_ms, embeddings_config, nearby_min_score
from src.artifacts.search_sections import HEADING_SEPARATOR, WINDOW_CHARS, section_body
from src.artifacts.sections import OK as OUTLINE_OK
from src.artifacts.sections import PARSER_VERSION
from src.artifacts.snippet_text import plain_markdown
from src.db_pg import bounded_statements, exceeded_statement_bound

NEARBY_MIN_SIMILARITY = 0.5
MAX_SOURCE_SECTIONS = 32
SHORT_SECTION_CHARS = 200
NEIGHBOURS_WANTED = 20
SCORE_TOLERANCE = 1e-6
ANN_FIRST = 100
ANN_WIDE = 400
POOL_SIZE = 60
WIDEN_BELOW_CANDIDATES = 20
MAX_PAIRS = 3
SECTIONS_PER_ARTIFACT = 2
SNIPPET_CHARS = 240
MAX_COMPUTATIONS = 2
WITNESS_TARGETS_PER_SOURCE = 4

ARTIFACT = "artifact"
PAGE = "page"
SECTION = "section"

OK = "ok"
NOT_CONFIGURED = "not_configured"
PENDING = "pending"
MODEL_CHANGED = "model_changed"
NOT_INDEXABLE = "not_indexable"
DEADLINE = "deadline"
UNAVAILABLE = "unavailable"

DEADLINE_REASON = "The comparison ran out of time; try again, or narrow it to a Page or a section."
PAGES_OFF_REASON = "Pages are not compared while artifact Pages are off."
OVERSIZED_REASON = "The section vectors exceed the memory ceiling of this instance."
NOTHING_CLOSE_REASON = "Nothing close enough to show."
TOO_LITTLE_TEXT_REASON = "Too little text to compare."

_SLOTS = threading.BoundedSemaphore(MAX_COMPUTATIONS)


class NearbyError(Exception):
    def __init__(self, code: str, status: int, message: str, candidates: Sequence[str] = ()):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.candidates = list(candidates)

    def detail(self) -> dict[str, Any]:
        out: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.candidates:
            out["candidates"] = self.candidates
        return out


class _Stop(Exception):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class Target:
    artifact_id: str
    page_id: str
    ordinal: int
    heading: str
    version_number: int
    page_version: int
    generation: int


@dataclass(frozen=True)
class Match:
    source: int
    target: Target
    sim: float


@dataclass(frozen=True)
class Scored:
    score: float
    matched: int
    pairs: tuple[Match, ...]
    contributors: tuple[Target, ...] = ()
    contributing: tuple[Match, ...] = ()


@dataclass(frozen=True)
class SourceSection:
    index: int
    page_id: str
    heading: str
    chars: int
    vector: tuple[float, ...]
    text: str = ""
    prefix: str = ""


@dataclass(frozen=True)
class Tuning:
    min_score: float | None = None
    max_sources: int = MAX_SOURCE_SECTIONS
    templates: bool = True


def spread_sources(picked: Sequence[tuple[Mapping[str, Any], int]], limit: int) -> list[tuple[Mapping[str, Any], int]]:
    if len(picked) <= limit:
        return list(picked)
    parts: dict[str, list[int]] = {}
    for position, (row, _chars) in enumerate(picked):
        parts.setdefault(row["page_id"], []).append(position)
    queues = [sorted(positions, key=lambda p: (-picked[p][1], p)) for positions in parts.values()]
    chosen: list[int] = []
    depth = 0
    while len(chosen) < limit:
        for queue in queues:
            if depth < len(queue) and len(chosen) < limit:
                chosen.append(queue[depth])
        depth += 1
    return [picked[p] for p in sorted(chosen)]


def weight(chars: int) -> float:
    return min(max(int(chars), 0), WINDOW_CHARS) / WINDOW_CHARS


def overlapping(one: Target, other: Target) -> bool:
    return (
        one == other
        or (one.artifact_id, one.page_id, one.heading) == (other.artifact_id, other.page_id, other.heading)
        and abs(one.ordinal - other.ordinal) == 1
    )


def _witness(ordered: Sequence[Match]) -> tuple[Match, Match] | None:
    kept: list[Match] = []
    per_source: dict[int, int] = defaultdict(int)
    for m in ordered:
        if per_source[m.source] < WITNESS_TARGETS_PER_SOURCE:
            per_source[m.source] += 1
            kept.append(m)
    if len(per_source) < 2:
        return None
    for at, first in enumerate(kept):
        for second in kept[at + 1 :]:
            if second.source != first.source and not overlapping(first.target, second.target):
                return first, second
    return None


def score(
    weights: Mapping[int, float],
    matches: Sequence[Match],
    target_sections: int,
    threshold: float = NEARBY_MIN_SIMILARITY,
) -> Scored | None:
    total = sum(weights.values())
    above = [m for m in matches if m.source in weights and m.sim >= threshold]
    if total <= 0 or not above:
        return None
    ordered = sorted(above, key=lambda m: (-m.sim, m.source, m.target.page_id, m.target.ordinal))
    best: dict[int, Match] = {}
    for m in ordered:
        best.setdefault(m.source, m)
    value = sum(weights[i] * best[i].sim for i in weights if i in best) / total
    witness: tuple[Match, ...] = ()
    if len(weights) >= 2 and target_sections >= 2:
        found = _witness(ordered)
        if found is None:
            return None
        witness = found
    used_sources: set[int] = set()
    used_targets: set[Target] = set()
    pairs: list[Match] = []
    for m in ordered:
        if m.source in used_sources or m.target in used_targets:
            continue
        used_sources.add(m.source)
        used_targets.add(m.target)
        pairs.append(m)
    contributing = tuple(dict.fromkeys((*best.values(), *witness, *pairs[:MAX_PAIRS])))
    contributors = {m.target for m in contributing}
    return Scored(
        score=value,
        matched=len(best),
        pairs=tuple(pairs),
        contributors=tuple(sorted(contributors, key=lambda t: (t.artifact_id, t.page_id, t.ordinal))),
        contributing=contributing,
    )


def section_id_for(outline: Mapping[str, Any] | None, heading_path: str) -> str | None:
    if not heading_path or outline is None:
        return None
    if outline.get("status") != OUTLINE_OK or outline.get("parser_version") != PARSER_VERSION:
        return None
    entries = list(outline.get("sections") or [])
    by_id = {entry["id"]: entry for entry in entries}

    def path(entry: Mapping[str, Any]) -> str:
        parts: list[str] = []
        seen: set[str] = set()
        current: Mapping[str, Any] | None = entry
        while current is not None and current["id"] not in seen:
            seen.add(current["id"])
            if int(current.get("level") or 0) >= 1:
                parts.append(str(current.get("plain") or current.get("heading") or "").strip())
            current = by_id.get(current.get("parent_id"))
        return HEADING_SEPARATOR.join(reversed(parts))

    found = [entry for entry in entries if int(entry.get("level") or 0) >= 1 and path(entry) == heading_path]
    return str(found[0]["id"]) if len(found) == 1 else None


def _prefix(title: str | None, page_id: str, page_title: str | None) -> str:
    page = (page_title or "").strip() if page_id else ""
    return HEADING_SEPARATOR.join(part for part in ((title or "").strip(), page) if part)


def _finite(value: Any) -> float | None:
    sim = float(value)
    return sim if math.isfinite(sim) and -1.0001 <= sim <= 1.0001 else None


def _remaining_ms(deadline: float) -> int:
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise _Stop(DEADLINE, DEADLINE_REASON)
    return remaining


def resolve_heading(paths: Sequence[str], heading: str) -> str:
    if heading in paths:
        return heading
    wanted = heading.strip()
    suffix = HEADING_SEPARATOR + wanted
    found = sorted({path for path in paths if wanted and path.endswith(suffix)})
    if len(found) == 1:
        return found[0]
    if found:
        raise NearbyError(
            "ambiguous_heading",
            409,
            "More than one indexed section ends with that heading; send its full heading path",
            found,
        )
    raise NearbyError("section_not_found", 404, "No indexed section has that heading path")


def select_sources(
    rows: Sequence[Mapping[str, Any]],
    *,
    level: str,
    title: str,
    heading: str | None,
    max_sources: int = MAX_SOURCE_SECTIONS,
    skip_templates: bool = True,
) -> list[SourceSection]:
    if level == SECTION:
        path = resolve_heading([r["heading_path"] for r in rows], heading or "")
        matching = [r for r in rows if r["heading_path"] == path]
        run = [matching[0]]
        for row in matching[1:]:
            if row["page_id"] != run[-1]["page_id"] or int(row["ordinal"]) != int(run[-1]["ordinal"]) + 1:
                break
            run.append(row)
        rows = run
    elif skip_templates:
        rows = [r for r in rows if not r.get("template")] or rows
    picked: list[tuple[Mapping[str, Any], int]] = []
    for row in rows:
        body = section_body(row["text"], row["heading_path"], _prefix(title, row["page_id"], row.get("page_title")))
        picked.append((row, len(body)))
    if level != SECTION:
        long = [p for p in picked if p[1] >= SHORT_SECTION_CHARS]
        if not long and any(p[1] > 0 for p in picked):
            raise _Stop(NOT_INDEXABLE, TOO_LITTLE_TEXT_REASON)
        picked = long
    return [
        SourceSection(
            index=index,
            page_id=row["page_id"],
            heading=row["heading_path"],
            chars=chars,
            vector=tuple(float(v) for v in row["embedding"]),
            text=section_body(row["text"], row["heading_path"], _prefix(title, row["page_id"], row.get("page_title"))),
            prefix=_prefix(title, row["page_id"], row.get("page_title")),
        )
        for index, (row, chars) in enumerate(spread_sources(picked, max(1, int(max_sources))))
    ]


@dataclass
class _Request:
    repo: Any
    sections: Any
    uid: str
    scope: dict[str, Any]
    artifact: dict[str, Any]
    page_id: str | None
    heading: str | None
    limit: int
    pages_on: bool
    level: str
    deadline: float
    tuning: Tuning = Tuning()
    fingerprint: str = ""
    dimensions: int = 0
    partial: bool = False
    source_state: dict[str, Any] | None = None

    def bounded(self) -> Any:
        return bounded_statements(_remaining_ms(self.deadline))

    def check(self) -> None:
        _remaining_ms(self.deadline)

    def common(self) -> dict[str, Any]:
        return {
            "source": self.artifact["id"],
            "fingerprint": self.fingerprint,
            "pages": self.pages_on,
            "templates": self.tuning.templates,
        }


def _pool(rows: Iterable[Mapping[str, Any]], page_level: bool) -> tuple[list[tuple[str, str]], dict[int, int], bool]:
    best: dict[tuple[str, str], float] = {}
    accepted: dict[int, int] = defaultdict(int)
    partial = False
    for row in rows:
        if not row["usable"]:
            partial = True
            continue
        sim = _finite(row["sim"])
        if sim is None:
            continue
        accepted[int(row["i"])] += 1
        key = (row["artifact_id"], row["page_id"] if page_level else "")
        best[key] = max(best.get(key, -math.inf), sim)
    ranked = sorted(best, key=lambda key: (-best[key], key))[:POOL_SIZE]
    return ranked, accepted, partial


def widened_sections(
    rows: list[dict[str, Any]], indexes: list[int], page_level: bool, listed: Mapping[int, int], asked: int
) -> list[int]:
    full = [i for i in indexes if listed.get(i, 0) >= asked]
    if not full:
        return []
    pool, accepted, _ = _pool(rows, page_level)
    if len(pool) < WIDEN_BELOW_CANDIDATES:
        return full
    return [i for i in full if accepted.get(i, 0) < NEIGHBOURS_WANTED]


def _ann(req: _Request, sources: list[SourceSection]) -> tuple[dict[tuple[str, str], list[Match]], dict]:
    from src.repositories.artifact_search_sections_pg import HNSW_MAX_DIMENSIONS, vector_literal

    if not 0 < req.dimensions <= HNSW_MAX_DIMENSIONS:
        raise _Stop(UNAVAILABLE, "The embedding dimensions exceed what the vector index supports.")
    with req.bounded():
        index_model = search_mirror.serving_model(req.fingerprint, req.dimensions)
        ready = bool(index_model) or req.repo.nearby_index_ready(req.dimensions)
    if not ready:
        raise _Stop(PENDING, "The vector index is not ready yet; try again later.")
    literals = {s.index: vector_literal(s.vector) for s in sources}
    page_level = req.level == PAGE

    def neighbours(indexes: Iterable[int], ann: int) -> tuple[list[dict[str, Any]], dict[int, int]]:
        with req.bounded():
            return req.repo.nearby_neighbours(
                req.uid,
                req.scope,
                dimensions=req.dimensions,
                queries=[(i, literals[i]) for i in indexes],
                ann=ann,
                index_model=index_model,
                **req.common(),
            )

    rows, listed = neighbours(literals, ANN_FIRST)
    thin = widened_sections(rows, list(literals), page_level, listed, ANN_FIRST)
    if thin:
        rows += neighbours(thin, ANN_WIDE)[0]
    pool, _, req.partial = _pool(rows, page_level)
    with req.bounded():
        exact = req.repo.nearby_exact(
            req.uid,
            req.scope,
            dimensions=req.dimensions,
            queries=list(literals.items()),
            pool=pool,
            page_level=page_level,
            threshold=NEARBY_MIN_SIMILARITY,
            index_model=index_model,
            **req.common(),
        )
    matches: dict[tuple[str, str], list[Match]] = defaultdict(list)
    totals: dict[tuple[str, str], int] = {}
    for row in exact:
        sim = _finite(row["sim"])
        if sim is None:
            continue
        key = (row["artifact_id"], row["page_id"] if page_level else "")
        totals[key] = int(row["total"])
        matches[key].append(Match(int(row["i"]), _target(row), sim))
    return matches, totals


def _target(row: Mapping[str, Any]) -> Target:
    return Target(
        artifact_id=row["artifact_id"],
        page_id=row["page_id"],
        ordinal=int(row["ordinal"]),
        heading=row["heading_path"] or "",
        version_number=int(row["version_number"]),
        page_version=int(row["page_version"] or 0),
        generation=int(row["generation"]),
    )


def _memory_found(snapshot: Any, queries: Sequence[int], near: Sequence[tuple[np.ndarray, np.ndarray]]) -> dict:
    found: dict[str, list[Any]] = {
        key: [] for key in ("v_i", "v_artifact", "v_page", "v_ordinal", "v_version", "v_generation", "v_sim")
    }
    for i, (rows, sims) in zip(queries, near, strict=True):
        found["v_i"].extend([int(i)] * len(rows))
        found["v_artifact"].extend(snapshot.ids[rows].tolist())
        found["v_page"].extend(snapshot.pages[rows].tolist())
        found["v_ordinal"].extend(snapshot.ordinals[rows].tolist())
        found["v_version"].extend(snapshot.versions[rows].tolist())
        found["v_generation"].extend(snapshot.section_generations[rows].tolist())
        found["v_sim"].extend(float(s) for s in sims)
    return found


def _memory(req: _Request, sources: list[SourceSection]) -> tuple[dict[tuple[str, str], list[Match]], dict]:
    from src.artifacts import section_vectors

    try:
        snapshot = section_vectors.current(req.sections, req.fingerprint, req.dimensions)
    except section_vectors.Timeout as exc:
        with req.bounded():
            stored = req.sections.count(req.fingerprint, req.dimensions)
        if stored > section_vectors.memory_max_sections():
            raise _Stop(UNAVAILABLE, OVERSIZED_REASON) from exc
        raise _Stop(PENDING, "The section vectors are still loading; try again in a moment.") from exc
    except section_vectors.TooLarge as exc:
        raise _Stop(UNAVAILABLE, OVERSIZED_REASON) from exc
    if not _SLOTS.acquire(timeout=_remaining_ms(req.deadline) / 1000):
        raise _Stop(DEADLINE, DEADLINE_REASON)
    try:
        return _memory_scored(req, sources, snapshot)
    finally:
        _SLOTS.release()


def _memory_scored(
    req: _Request, sources: list[SourceSection], snapshot: Any
) -> tuple[dict[tuple[str, str], list[Match]], dict]:
    from src.artifacts import section_vectors

    page_level = req.level == PAGE
    allowed = snapshot.ids != req.artifact["id"]
    if not req.pages_on:
        allowed &= snapshot.pages == ""
    if req.tuning.templates:
        allowed &= ~snapshot.template_mask()
    vectors = {s.index: s.vector for s in sources}

    order = list(vectors)
    nearest = dict(
        zip(
            order,
            section_vectors.nearest_rows(
                snapshot, [vectors[i] for i in order], max(ANN_FIRST, ANN_WIDE), allowed, req.check
            ),
            strict=True,
        )
    )

    def neighbours(indexes: list[int], k: int) -> list[dict[str, Any]]:
        near = [(nearest[i][0][:k], nearest[i][1][:k]) for i in indexes]
        with req.bounded():
            return req.repo.nearby_memory_neighbours(
                req.uid, req.scope, found=_memory_found(snapshot, indexes, near), **req.common()
            )

    rows = neighbours(order, ANN_FIRST)
    listed = {i: len(nearest[i][0][:ANN_FIRST]) for i in order}
    thin = widened_sections(rows, order, page_level, listed, ANN_FIRST)
    if thin:
        rows += neighbours(thin, ANN_WIDE)
    pool, _, req.partial = _pool(rows, page_level)
    wanted = set(pool)
    candidates = np.flatnonzero(np.isin(snapshot.ids, [a for a, _ in pool]) & allowed) if pool else np.empty(0, int)
    if page_level:
        candidates = np.asarray(
            [r for r in candidates.tolist() if (snapshot.ids[r], snapshot.pages[r]) in wanted], dtype=np.int64
        )
    found = {
        "v_artifact": snapshot.ids[candidates].tolist(),
        "v_page": snapshot.pages[candidates].tolist(),
        "v_ordinal": snapshot.ordinals[candidates].tolist(),
        "v_generation": snapshot.section_generations[candidates].tolist(),
    }
    with req.bounded():
        valid = req.repo.nearby_valid_rows(req.uid, req.scope, found=found, **req.common())
    position = {
        (a, p, int(o), int(g)): int(r)
        for a, p, o, g, r in zip(
            found["v_artifact"],
            found["v_page"],
            found["v_ordinal"],
            found["v_generation"],
            candidates.tolist(),
            strict=True,
        )
    }
    kept = [r for r in valid if (r["artifact_id"], r["page_id"], int(r["ordinal"]), int(r["generation"])) in position]
    rows_at = np.asarray(
        [position[(r["artifact_id"], r["page_id"], int(r["ordinal"]), int(r["generation"]))] for r in kept],
        dtype=np.int64,
    )
    sims = section_vectors.row_scores(snapshot, [vectors[i] for i in order], rows_at, req.check)
    matches: dict[tuple[str, str], list[Match]] = defaultdict(list)
    totals: dict[tuple[str, str], int] = defaultdict(int)
    for at, row in enumerate(kept):
        key = (row["artifact_id"], row["page_id"] if page_level else "")
        totals[key] += 1
        target = _target(row)
        for column, i in enumerate(order):
            sim = _finite(sims[at, column])
            if sim is not None and sim >= NEARBY_MIN_SIMILARITY:
                matches[key].append(Match(i, target, sim))
    return matches, totals


def _ranked(
    req: _Request,
    sources: list[SourceSection],
    matches: Mapping[tuple[str, str], list[Match]],
    totals: Mapping[tuple[str, str], int],
) -> list[tuple[str, str | None, Scored]]:
    if req.level == SECTION:
        best: dict[Target, Match] = {}
        for found in matches.values():
            for m in found:
                if m.sim >= NEARBY_MIN_SIMILARITY and (m.target not in best or m.sim > best[m.target].sim):
                    best[m.target] = m
        per_artifact: dict[str, int] = defaultdict(int)
        out: list[tuple[str, str | None, Scored]] = []
        for m in sorted(
            best.values(), key=lambda m: (-m.sim, m.target.artifact_id, m.target.page_id, m.target.ordinal)
        ):
            if per_artifact[m.target.artifact_id] >= SECTIONS_PER_ARTIFACT:
                continue
            per_artifact[m.target.artifact_id] += 1
            out.append((m.target.artifact_id, m.target.page_id or None, Scored(m.sim, 1, (m,), (m.target,), (m,))))
        return out
    weights = {s.index: weight(s.chars) for s in sources}
    scored = []
    for key, found in matches.items():
        result = score(weights, found, totals.get(key, 0))
        if result is not None:
            scored.append((key, result))
    scored.sort(key=lambda item: (-item[1].score, item[0]))
    return [
        (artifact_id, (page_id or None) if req.level == PAGE else None, result)
        for (artifact_id, page_id), result in scored
    ]


def window_section_id(outline: Mapping[str, Any] | None, section_id: str, section_sha256: str | None) -> str | None:
    if outline is None or outline.get("status") != OUTLINE_OK or outline.get("parser_version") != PARSER_VERSION:
        return None
    for entry in outline.get("sections") or []:
        if entry.get("id") == section_id and section_sha256 and entry.get("sha256") == section_sha256:
            return section_id
    return None


def _open(
    target: Target, outlines: Mapping[tuple[str, int], Mapping[str, Any]], row: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    if not target.page_id:
        return {"tool": "artifact_read", "artifact_id": target.artifact_id}
    outline = outlines.get((target.page_id, target.page_version))
    own = (row or {}).get("section_id")
    section = (
        window_section_id(outline, str(own), (row or {}).get("section_sha256"))
        if own
        else section_id_for(outline, target.heading)
    )
    if section is None:
        return {"tool": "artifact_page_read", "artifact_id": target.artifact_id, "page_id": target.page_id}
    return {
        "tool": "artifact_page_section_read",
        "artifact_id": target.artifact_id,
        "page_id": target.page_id,
        "section_id": section,
    }


def explain(
    result: Scored,
    by_source: Mapping[int, SourceSection],
    by_target: Mapping[tuple[str, str, int], Mapping[str, Any]],
    *,
    section_level: bool,
    common: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    source_texts: dict[int, str] = {}
    target_texts: dict[Target, str] = {}
    labels: list[str] = []
    for m in result.contributing or result.pairs:
        row = by_target[(m.target.artifact_id, m.target.page_id, m.target.ordinal)]
        source = by_source[m.source]
        prefix = _prefix(row["title"], row["page_id"], row["page_title"])
        target_texts[m.target] = section_body(row["text"], row["heading_path"], prefix)
        source_texts[m.source] = source.text
        labels += [prefix, row["heading_path"] or "", source.prefix, source.heading]
    best = result.pairs[0] if result.pairs else None
    source_titles: list[str] = []
    target_titles: list[str] = []
    if best is not None:
        source_prefix = by_source[best.source].prefix
        source_titles = [source_prefix, *source_prefix.split(HEADING_SEPARATOR)]
        best_row = by_target[(best.target.artifact_id, best.target.page_id, best.target.ordinal)]
        target_titles = [best_row["title"] or "", best_row["page_title"] or ""]
    return explanation(
        result.score,
        (by_source[best.source].heading, best.target.heading) if best is not None else None,
        list(source_texts.values()),
        list(target_texts.values()),
        labels,
        source_titles=source_titles,
        target_titles=target_titles,
        common=common,
        section_level=section_level,
    )


def _hydrated(
    req: _Request, sources: list[SourceSection], ranked: list[tuple[str, str | None, Scored]]
) -> list[dict[str, Any]]:
    from src.artifacts.section_edit import maps_and_repairs

    if not ranked:
        return []
    targets = sorted(
        {t for _, _, result in ranked for t in result.contributors},
        key=lambda t: (t.artifact_id, t.page_id, t.ordinal),
    )
    found = {
        "v_artifact": [t.artifact_id for t in targets],
        "v_page": [t.page_id for t in targets],
        "v_ordinal": [t.ordinal for t in targets],
        "v_version": [t.version_number for t in targets],
        "v_page_version": [t.page_version for t in targets],
        "v_generation": [t.generation for t in targets],
    }
    with req.bounded():
        rows, linked = req.repo.nearby_hydrate(req.uid, req.scope, found=found, **req.common())
    by_target = {(r["artifact_id"], r["page_id"], int(r["ordinal"])): r for r in rows}
    kept = [
        item for item in ranked if all((t.artifact_id, t.page_id, t.ordinal) in by_target for t in item[2].contributors)
    ][: req.limit]
    page_keys = sorted(
        {
            (m.target.page_id, m.target.page_version)
            for _, _, result in kept
            for m in result.pairs[:MAX_PAIRS]
            if m.target.page_id
        }
    )
    outlines: dict[tuple[str, int], Mapping[str, Any]] = {}
    if page_keys:
        with req.bounded():
            current_maps, repairs = maps_and_repairs(page_keys)
        outlines.update(current_maps)
        owners = {
            (m.target.page_id, m.target.page_version): m.target.artifact_id
            for _, _, result in kept
            for m in result.pairs[:MAX_PAIRS]
            if m.target.page_id
        }
        from src.artifacts import links

        with req.bounded():
            for artifact_id in sorted({owners[key] for key in repairs}):
                links.enqueue_index(artifact_id)
    by_source = {s.index: s for s in sources}
    common = nearby_common_terms.current(req.sections, req.fingerprint)
    out = []
    for artifact_id, page_id, result in kept:
        req.check()
        pairs = []
        title = ""
        page_title = None
        for m in result.pairs[:MAX_PAIRS]:
            row = by_target[(m.target.artifact_id, m.target.page_id, m.target.ordinal)]
            title = row["title"] or ""
            body = section_body(row["text"], row["heading_path"], _prefix(title, row["page_id"], row["page_title"]))
            if page_id is not None and row["page_id"] == page_id:
                page_title = row["page_title"]
            source = by_source[m.source]
            pairs.append(
                {
                    "source_heading": source.heading,
                    "source_page_id": source.page_id or None,
                    "heading": m.target.heading,
                    "page_id": m.target.page_id or None,
                    "snippet": plain_markdown(body)[:SNIPPET_CHARS],
                    "open": _open(m.target, outlines, row),
                }
            )
        out.append(
            {
                "artifact_id": artifact_id,
                "title": title,
                "page_id": page_id,
                "page_title": page_title,
                "score": round(float(result.score), 4),
                "matched": int(result.matched),
                "already_linked": artifact_id in linked,
                "pairs": pairs,
                "explanation": explain(result, by_source, by_target, section_level=req.level == SECTION, common=common),
            }
        )
    return out


def _run(req: _Request) -> list[dict[str, Any]]:
    config = embeddings_config()
    req.fingerprint = config.fingerprint if config is not None else ""
    req.dimensions = int(config.dimensions) if config is not None else 0
    state = req.source_state
    if state is None:
        with req.bounded():
            state = req.repo.nearby_source(
                req.artifact["id"],
                fingerprint=req.fingerprint,
                dimensions=req.dimensions,
                pages=req.pages_on,
                page_id=req.page_id,
            )
    if not state.get("page_known", True):
        raise NearbyError("page_not_found", 404, "The artifact has no live Page with that id")
    if config is None:
        raise _Stop(NOT_CONFIGURED, "No embedding model is configured on this instance.")
    if req.artifact.get("status") == "trashed":
        raise _Stop(NOT_INDEXABLE, "A trashed artifact is not indexed.")
    if not state.get("fresh"):
        if state.get("other_model"):
            raise _Stop(
                MODEL_CHANGED, "The artifact was indexed with another embedding model and waits to be indexed again."
            )
        raise _Stop(PENDING, "The artifact is not indexed in its current version yet; try again in a few minutes.")
    rows = state["rows"]
    if req.page_id is None and req.level == SECTION:
        rows = [r for r in rows if r["page_id"] == ""]
    sources = select_sources(
        rows,
        level=req.level,
        title=state.get("title") or "",
        heading=req.heading,
        max_sources=req.tuning.max_sources,
        skip_templates=req.tuning.templates,
    )
    if not sources:
        if req.level == PAGE:
            raise _Stop(
                NOT_INDEXABLE, "This Page has no indexed text; a Page without a Markdown source is not indexed."
            )
        raise _Stop(NOT_INDEXABLE, "The artifact has no indexed text to compare.")
    with req.bounded():
        in_database = req.sections.vector_enabled()
    matches, totals = _ann(req, sources) if in_database else _memory(req, sources)
    req.check()
    floor = req.tuning.min_score if req.tuning.min_score is not None else nearby_min_score()
    ranked = [item for item in _ranked(req, sources, matches, totals) if float(item[2].score) >= floor - SCORE_TOLERANCE]
    data = _hydrated(req, sources, ranked)
    req.check()
    return data


def find(
    repo: Any,
    sections: Any,
    *,
    uid: str,
    scope: dict[str, Any],
    artifact: dict[str, Any],
    page_id: str | None,
    heading: str | None,
    limit: int,
    pages_on: bool,
    tuning: Tuning | None = None,
    source_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if page_id is not None and not page_id.strip():
        raise NearbyError("invalid_page_id", 422, "Omit page_id to compare the home document")
    if page_id is not None and not pages_on:
        raise NearbyError("artifact_knowledge_spaces_disabled", 404, "Artifact Pages are off on this instance")
    level = SECTION if heading is not None else PAGE if page_id is not None else ARTIFACT
    from src.artifacts.pages import HOME_ALIAS, home_page_id

    is_home = page_id in (HOME_ALIAS, home_page_id(str(artifact["id"])))
    req = _Request(
        repo=repo,
        sections=sections,
        uid=uid,
        scope=scope,
        artifact=artifact,
        page_id="" if is_home else page_id,
        heading=heading,
        limit=max(1, int(limit)),
        pages_on=pages_on,
        level=level,
        deadline=time.monotonic() + deadline_ms() / 1000,
        tuning=tuning or Tuning(),
        source_state=source_state,
    )
    body: dict[str, Any] = {
        "level": level,
        "source": {"artifact_id": artifact["id"], "page_id": page_id, "heading": heading},
        "index": {"status": OK, "reason": None if pages_on else PAGES_OFF_REASON, "partial": False},
        "data": [],
        "has_more": False,
        "next_cursor": None,
    }
    try:
        body["data"] = _run(req)
        body["index"]["partial"] = req.partial
        if not body["data"]:
            body["index"]["reason"] = NOTHING_CLOSE_REASON
    except _Stop as stop:
        body["index"] = {"status": stop.status, "reason": stop.reason, "partial": False}
    except sa.exc.TimeoutError:
        body["index"] = {"status": DEADLINE, "reason": DEADLINE_REASON, "partial": False}
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            raise
        body["index"] = {"status": DEADLINE, "reason": DEADLINE_REASON, "partial": False}
    return body
