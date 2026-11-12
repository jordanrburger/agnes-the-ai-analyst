# Session Analysis — Embeddings & Clustering (increment 2) Implementation Plan

> **Migration id note (added post-merge, PR #2746):** this plan was authored
> against `0123_session_topics` at the head of the day it was written. By the
> time the branch landed, `main` had moved twice — the revision was renumbered
> to `0138_session_topics` on the first rebase, and then again to
> **`0139_session_topics`** (parented on `0138_session_annotations`) once
> `main` itself took `0138` for an unrelated table. The migration actually
> shipped as `0139_session_topics`. The body below is left exactly as
> authored, `0123` and all — it is the historical record of what was planned,
> not a live reference; use `migrations/versions/0139_session_topics.py` and
> `docs/session-analysis.md` for the current shape.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Discover leaf topics across both conversation corpora by clustering distilled facet embeddings, and surface them with medoid-derived provisional names on `/admin/session-analysis`.

**Architecture:** Three cache tiers — facet (increment 1) → embedding → assignment — each invalidated only by the tier above. A hourly LIGHT job embeds new/changed facet text and assigns it to the active run's nearest centroid; it enqueues a full KMeans fit when there is no valid active run, the run is stale, or drift crosses a threshold. Four Postgres-only tables; a pure, stdlib-only core with one lazily-imported scikit-learn adapter.

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy + Alembic (Postgres), `sentence-transformers` (bge-small-en-v1.5, 384-dim) and `scikit-learn` (both in the `embeddings` extra), numpy, pytest.

**Spec:** [`docs/superpowers/specs/2026-09-16-session-analysis-clustering-design.md`](../specs/2026-09-16-session-analysis-clustering-design.md)

## Global Constraints

Every task's requirements implicitly include this section.

- **A3 PG-first ratchet.** All new app-state is Postgres-only: `*_pg.py` repositories, registered in `src/repositories/__init__.py` `_REGISTRY` with **only** the `PG` key. No DuckDB sibling module, no `src/db.py` `_vN_to_v(N+1)` step. `src/db.py::FROZEN_DUCKDB_SCHEMA_VERSION` is untouched.
- **Repos are reached through the factory**, never instantiated directly: `from src.repositories import session_topics_repo` then `session_topics_repo()`.
- **Alembic revision id:** `0123_session_topics`, `down_revision = "0122_session_facets"`.
- **Every model `server_default=` must mirror the migration literal exactly.** `tests/db_pg/test_alembic_roundtrip.py` runs with `compare_server_default=True`; a client-side-only `default=` with no `server_default` reads as drift.
- **Non-`id` primary keys must be registered** in `scripts/migrate_duckdb_to_pg/__init__.py`'s `_PK_COLUMNS`, or `tests/db_pg/test_data_migration.py::test_non_id_pk_tables_are_in_pk_columns_map` fails.
- **`migrations/shipped_revision_ids.txt` must gain `0123_session_topics`** (enforced by `tests/test_alembic_revision_ratchet.py`).
- **`src/session_analysis/` stays pure**: no database handle, no HTTP client, no LLM client. `facet_text.py` and `topics.py` are stdlib-only. `fit.py` is the ONLY module importing numpy/sklearn, and imports them lazily inside functions.
- **Both job kinds are LIGHT lane.** `EXTRACTION_LANE` is NOT used — it is absent from `app/worker/runtime.py`'s `_DEFAULT_LANES`, so jobs enqueued there sit `queued` forever on every default deployment.
- **Vendor-agnostic.** No customer-specific names, project ids, hostnames or brands in code, comments, docs, commit messages or the PR body.
- **AI attribution:** the `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>` commit trailer only. Nothing else advertises AI authorship.
- **Test lane discipline:** run `--lane impacted` per task; run `--lane fast` once before pushing. Always include `connectors/` in the path list.
- **HTTP tests for this feature use `seeded_app_both`** (`tests/db_pg/conftest.py:449`) and live under `tests/db_pg/`. The plain `seeded_app` seeds users into DuckDB, so a PG-only feature's test gets `401 "User not found"` when the backend flips — an error that reads as an auth bug and is not one.
- **Two endpoint guards are blocking in CI but invisible to a plain lane run:** `tests/test_documentation_api_triple_surface.py` and `tests/test_api_docs_coverage.py`. Any task adding a route runs both by hand.
- **The PostToolUse quality hook reformats whole edited files.** If ruff rewrites lines your diff never touched, revert that churn before committing — CI gates neither lint nor format, and the noise makes review harder.
- **Constants fixed by this plan** (use these exact values and names):
  - `EMBED_DIM = 384` (import from `src.ingest.embeddings`)
  - `EMBEDDING_VERSION = 1` (new, in `src/session_analysis/facet_text.py`)
  - `MISC_TOPIC_ID = 0`
  - Job kinds: `"session-topics-assign"`, `"session-topics-fit"`
  - Fit idempotency key: `"session-topics-fit"` (fixed, shared with the admin refit endpoint)

---

## File Structure

**Created**

| File | Responsibility |
|---|---|
| `src/session_analysis/facet_text.py` | Pure, stdlib-only: compose the text that gets embedded, hash it, carry `EMBEDDING_VERSION`. |
| `src/session_analysis/topics.py` | Pure, stdlib-only: `choose_k`, `collapse_small_topics`, `summarize_topics`. All the post-processing a bug could hide in. |
| `src/session_analysis/fit.py` | The only numpy/sklearn surface: `kmeans_fit`, `nearest_centroid`, `clustering_available`. |
| `src/models/session_topics.py` | All four SQLAlchemy models (they land together and change together). |
| `migrations/versions/0123_session_topics.py` | The one Alembic revision creating all four tables. |
| `src/repositories/session_facet_embeddings_pg.py` | Embedding tier CRUD — written by assign, read by fit. |
| `src/repositories/session_topics_pg.py` | Run/topic/assignment CRUD — the fit's atomic completion, the assign job's work query, the page's reads. |
| `app/worker/kinds_session_topics.py` | Both job handlers: `run_assign`, `run_fit`. |
| `tests/test_session_analysis_facet_text.py` | |
| `tests/test_session_analysis_topics.py` | |
| `tests/test_session_analysis_fit.py` | |
| `tests/db_pg/test_session_topics_repo.py` | |
| `tests/test_session_topics_worker.py` | |
| `tests/test_session_topics_api.py` | |
| `changelog.d/session-analysis-clustering.md` | |

**Modified**

| File | Change |
|---|---|
| `pyproject.toml` | `scikit-learn>=1.5` into the `embeddings` extra. |
| `uv.lock` | Re-locked. |
| `src/repositories/__init__.py` | Two `_REGISTRY` entries, two factory functions, two `__all__` names. |
| `scripts/migrate_duckdb_to_pg/__init__.py` | Three `_PK_COLUMNS` entries. |
| `migrations/shipped_revision_ids.txt` | `0123_session_topics`. |
| `app/instance_config.py` | `get_session_analysis_clustering_config()` + bounds. |
| `config/instance.yaml.example` | Commented `clustering:` block. |
| `app/worker/kinds.py` | Register both `JobKind`s. |
| `services/scheduler/__main__.py` | `_session_topics_schedule` + interval env var. |
| `app/api/admin_session_analysis.py` | Three endpoints. |
| `src/audit_events.py`, `src/audit_posture.py` | Refit action + three route postures. |
| `tests/db_pg/_parity_sweep_util.py` (or the sweep modules) | `_PG_ONLY_ROUTE_EXEMPTIONS` entries. |
| `app/web/templates/admin_session_analysis.html` | Topics section. |
| `docs/session-analysis.md` | Clustering section. |
| `CLAUDE.md` | Extend the session-analysis paragraph. |
| `src/repositories/session_facets_pg.py` | One-line stale docstring correction (dedupe covers running jobs). |

---

### Task 1: Dependency + facet text composition

**Files:**
- Modify: `pyproject.toml` (the `embeddings` extra)
- Modify: `uv.lock` (regenerated)
- Create: `src/session_analysis/facet_text.py`
- Test: `tests/test_session_analysis_facet_text.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `EMBEDDING_VERSION: int`, `compose_facet_text(task_label: str | None, task_summary: str | None) -> str | None`, `text_sha256(text: str) -> str`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_session_analysis_facet_text.py
"""compose_facet_text is the whole input to the vector — what it includes
decides what the clusters can discover, so its exclusions are guarded."""

import pytest

from src.session_analysis.facet_text import (
    EMBEDDING_VERSION,
    compose_facet_text,
    text_sha256,
)


@pytest.mark.parametrize(
    "label,summary,expected",
    [
        ("Fix a failing sync", "The nightly sync errors", "Fix a failing sync. The nightly sync errors"),
        ("Fix a failing sync", None, "Fix a failing sync"),
        (None, "User's sync fails", "User's sync fails"),
        ("  padded  ", "  text  ", "padded. text"),
        ("multi\n\nline", "a  b", "multi line. a b"),
        (None, None, None),
        ("", "   ", None),
    ],
)
def test_compose_normalizes_and_joins(label, summary, expected):
    assert compose_facet_text(label, summary) == expected


def test_compose_excludes_enum_facets_by_construction():
    """task_category / outcome_type must never reach the vector.

    Putting the enum in the embedding pulls clusters toward the enum's own
    boundaries, after which they can only ever confirm it. compose_facet_text
    takes ONLY the two free-text facets, so the exclusion is enforced by the
    signature rather than by discipline — this test pins that signature.
    """
    import inspect

    params = list(inspect.signature(compose_facet_text).parameters)
    assert params == ["task_label", "task_summary"]


def test_sha_is_stable_and_differs_on_content():
    assert text_sha256("abc") == text_sha256("abc")
    assert text_sha256("abc") != text_sha256("abd")
    assert len(text_sha256("abc")) == 64


def test_embedding_version_is_an_int():
    assert isinstance(EMBEDDING_VERSION, int)
    assert EMBEDDING_VERSION >= 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_session_analysis_facet_text.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.session_analysis.facet_text'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/session_analysis/facet_text.py
"""The text that gets embedded, and its cache identity (design 2026-09-16).

Pure and stdlib-only, like every other module in this package: no database, no
network, no LLM client, and — unlike ``fit.py`` — not even numpy.

What this composes is the ENTIRE input to the vector, which makes its
exclusions load-bearing. ``task_category`` and ``outcome_type`` are
deliberately absent: an enum in the vector pulls clusters toward that enum's
own boundaries, after which the discovered leaves can only ever confirm it.
Left out, a cluster that straddles two categories is evidence ABOUT the enum,
which is what increment 4 needs when it decides who owns the hierarchy's
middle tier.
"""

from __future__ import annotations

import hashlib

#: Bumped when the composition, the normalization, or the embedding model
#: changes. Stored on every embedding row and on every topic run.
#:
#: A bump invalidates BOTH tiers below it, and both invalidations are
#: required. The embedding rows need it because ``text_sha256`` is computed
#: from the composed text alone and does not move when only the model
#: changes. The active run needs it because its stored centroids are points
#: in the old vector space, so assigning a newly-embedded row against them is
#: meaningless rather than merely imprecise.
EMBEDDING_VERSION = 1


def compose_facet_text(task_label: str | None, task_summary: str | None) -> str | None:
    """Join the two free-text facets into one normalized line, or None.

    Returns ``None`` when neither facet has content — extraction failed for
    that conversation, and an empty string would embed to a meaningless point
    that still competes for a centroid. Such rows are excluded from
    clustering rather than clustered badly.
    """
    parts = [p.strip() for p in (task_label, task_summary) if p and p.strip()]
    if not parts:
        return None
    return " ".join(". ".join(parts).split())


def text_sha256(text: str) -> str:
    """Stable content hash of the composed text — the embedding cache key."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_session_analysis_facet_text.py -v`
Expected: PASS (10 tests)

- [ ] **Step 5: Add scikit-learn to the `embeddings` extra**

In `pyproject.toml`, inside `[project.optional-dependencies]`, extend the existing `embeddings` list:

```toml
embeddings = [
    # Self-hosted semantic embeddings for Collections retrieval (bge-small).
    # HEAVY — pulls torch — so opt-in only; imported lazily in
    # src/ingest/embeddings.py. Without it, retrieval runs lexical-only.
    "sentence-transformers>=3.0",
    # KMeans for session-analysis topic clustering (src/session_analysis/
    # fit.py), imported lazily behind the same availability probe as the
    # model. Declared rather than relied on transitively: sentence-
    # transformers already pulls scikit-learn + scipy, so this adds a
    # dependency EDGE and no new package to uv.lock — but depending on
    # another project's dependency list not changing is not a policy.
    "scikit-learn>=1.5",
]
```

- [ ] **Step 6: Re-lock and verify no new package entered the lock**

```bash
uv lock
git diff --stat uv.lock
# Count PACKAGE BLOCKS, not name occurrences: `name = "scikit-learn"` also
# appears once per dependent, so its raw count changes even when no package
# was added. The block count and the sorted package-name set are the claim.
grep -c '^\[\[package\]\]' uv.lock
git show HEAD:uv.lock | grep '^name = ' | sort > /tmp/lock-before.txt
grep '^name = ' uv.lock | sort > /tmp/lock-after.txt
diff /tmp/lock-before.txt /tmp/lock-after.txt && echo "no package added — as designed"
```

Expected: the package-block count is unchanged and the sorted package-name diff is EMPTY — `uv.lock` changes only in the project's own `requires-dist`/extra-member metadata, where scikit-learn gains an `extra == 'embeddings'` marker. If a genuinely new package appears, stop and report: that contradicts the spec's premise.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml uv.lock src/session_analysis/facet_text.py tests/test_session_analysis_facet_text.py
git commit -m "feat(session-analysis): facet text composition + scikit-learn in the embeddings extra"
```

---

### Task 2: Pure topic math

**Files:**
- Create: `src/session_analysis/topics.py`
- Test: `tests/test_session_analysis_topics.py`

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces: `MISC_TOPIC_ID: int`, `choose_k(n: int, *, target_topic_size: int, max_topics: int) -> int`, `collapse_small_topics(labels: list[int], *, min_topic_size: int) -> list[int]`, `TopicSummary` (frozen dataclass: `topic_id: int`, `size: int`, `mean_distance: float`, `medoid_key: tuple[str, str]`, `is_misc: bool`), `summarize_topics(topic_ids: list[int], distances: list[float], keys: list[tuple[str, str]]) -> list[TopicSummary]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_session_analysis_topics.py
"""choose_k and collapse_small_topics are where a bug is silent and expensive,
so both are tested with hand-written integer lists — no model, no vectors, no
database."""

import pytest

from src.session_analysis.topics import (
    MISC_TOPIC_ID,
    TopicSummary,
    choose_k,
    collapse_small_topics,
    summarize_topics,
)


@pytest.mark.parametrize(
    "n,expected",
    [
        (25_000, 125),   # the reference corpus size -> the reference topic count
        (40_000, 200),
        (1_000, 5),
        (100, 2),        # rounds to 0, floored at the minimum
        (3, 2),
        (2, 2),
    ],
)
def test_choose_k_sizes_by_target(n, expected):
    assert choose_k(n, target_topic_size=200, max_topics=500) == expected


def test_choose_k_respects_max_topics():
    assert choose_k(1_000_000, target_topic_size=200, max_topics=500) == 500


def test_choose_k_never_exceeds_n():
    """k > n is not merely silly, it raises inside sklearn."""
    assert choose_k(7, target_topic_size=1, max_topics=500) == 7


def test_choose_k_rejects_empty_corpus():
    with pytest.raises(ValueError):
        choose_k(0, target_topic_size=200, max_topics=500)


def test_collapse_small_topics_buckets_slivers_and_renumbers():
    labels = [5, 5, 5, 9, 9, 9, 2, 7, 7]  # sizes: 5->3, 9->3, 2->1, 7->2
    out = collapse_small_topics(labels, min_topic_size=3)
    # 2 and 7 are slivers -> MISC; 5 and 9 survive, renumbered 1.. in sorted
    # order of their original label so the mapping is deterministic.
    assert out == [1, 1, 1, 2, 2, 2, MISC_TOPIC_ID, MISC_TOPIC_ID, MISC_TOPIC_ID]


def test_collapse_small_topics_keeps_everything_when_none_are_small():
    labels = [3, 3, 1, 1]
    assert collapse_small_topics(labels, min_topic_size=2) == [2, 2, 1, 1]


def test_collapse_small_topics_all_small_gives_only_misc():
    labels = [4, 8, 15]
    out = collapse_small_topics(labels, min_topic_size=2)
    assert out == [MISC_TOPIC_ID, MISC_TOPIC_ID, MISC_TOPIC_ID]


def test_summarize_topics_picks_the_nearest_member_as_medoid():
    topic_ids = [1, 1, 1, MISC_TOPIC_ID]
    distances = [0.9, 0.2, 0.5, 0.7]
    keys = [("chat", "a"), ("chat", "b"), ("analyst", "c"), ("chat", "d")]

    out = summarize_topics(topic_ids, distances, keys)

    by_id = {s.topic_id: s for s in out}
    assert by_id[1] == TopicSummary(
        topic_id=1, size=3, mean_distance=pytest.approx(0.5333, abs=1e-3),
        medoid_key=("chat", "b"), is_misc=False,
    )
    assert by_id[MISC_TOPIC_ID].is_misc is True
    assert by_id[MISC_TOPIC_ID].size == 1


def test_summarize_topics_breaks_medoid_ties_deterministically():
    topic_ids = [1, 1]
    distances = [0.4, 0.4]
    keys = [("chat", "z"), ("chat", "a")]
    assert summarize_topics(topic_ids, distances, keys)[0].medoid_key == ("chat", "a")


def test_summarize_topics_rejects_ragged_input():
    with pytest.raises(ValueError):
        summarize_topics([1, 1], [0.1], [("chat", "a"), ("chat", "b")])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_session_analysis_topics.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.session_analysis.topics'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/session_analysis/topics.py
"""Topic post-processing (design 2026-09-16) — pure and stdlib-only.

Everything here operates on plain lists of labels, distances and keys rather
than on vectors, which is deliberate: this is where a bug would be silent
(clusters that look "a bit off" is not a bug report anyone can act on), so it
is the part that must be testable without a model.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

#: Reserved id for the miscellaneous bucket. Survivor topics are numbered
#: from 1, so 0 always means "collapsed sliver" and never a real topic.
MISC_TOPIC_ID = 0


def choose_k(n: int, *, target_topic_size: int, max_topics: int) -> int:
    """Pick k from the corpus size and a target topic size.

    Deliberately NOT a silhouette sweep. A sweep multiplies runtime by the
    candidate count for a score that is notoriously flat on cosine-normalized
    384-dim text embeddings, and the real constraint on k here is not a
    statistical optimum — it is how many topics a human can review and the
    naming increment can afford. Sizing k by target topic size states that
    constraint directly instead of laundering it through a metric that does
    not measure it.
    """
    if n <= 0:
        raise ValueError(f"choose_k needs a non-empty corpus, got n={n}")
    # `min(2, n)` rather than a bare 2: the floor must not push k back ABOVE n
    # for a one-row corpus, which is exactly the `k > n` case the docstring
    # warns raises inside sklearn.
    return max(min(2, n), min(max_topics, n, round(n / target_topic_size)))


def collapse_small_topics(labels: list[int], *, min_topic_size: int) -> list[int]:
    """Collapse under-sized clusters into MISC_TOPIC_ID, renumbering the rest.

    KMeans has no notion of an outlier and will happily emit two-member
    slivers. Those are worth neither a row on the page nor — in the naming
    increment — an LLM call each, so they go to one bucket.

    Survivors are renumbered from 1 in sorted order of their original label,
    so the same fit always produces the same topic ids.
    """
    counts = Counter(labels)
    survivors = sorted(label for label, count in counts.items() if count >= min_topic_size)
    remap = {label: index + 1 for index, label in enumerate(survivors)}
    return [remap.get(label, MISC_TOPIC_ID) for label in labels]


@dataclass(frozen=True)
class TopicSummary:
    topic_id: int
    size: int
    mean_distance: float
    medoid_key: tuple[str, str]
    is_misc: bool


def summarize_topics(
    topic_ids: list[int],
    distances: list[float],
    keys: list[tuple[str, str]],
) -> list[TopicSummary]:
    """Per-topic size, mean distance and medoid, ordered by topic id.

    The medoid is the member nearest the centroid; its ``task_label`` becomes
    the topic's provisional name. Ties break on the smaller key so a re-run
    over identical input yields an identical name.
    """
    if not (len(topic_ids) == len(distances) == len(keys)):
        raise ValueError(
            f"ragged input: {len(topic_ids)} topic_ids, {len(distances)} distances, {len(keys)} keys"
        )

    grouped: dict[int, list[tuple[float, tuple[str, str]]]] = {}
    for topic_id, distance, key in zip(topic_ids, distances, keys):
        grouped.setdefault(topic_id, []).append((distance, key))

    summaries = []
    for topic_id in sorted(grouped):
        members = grouped[topic_id]
        medoid_distance, medoid_key = min(members)
        summaries.append(
            TopicSummary(
                topic_id=topic_id,
                size=len(members),
                mean_distance=sum(d for d, _ in members) / len(members),
                medoid_key=medoid_key,
                is_misc=topic_id == MISC_TOPIC_ID,
            )
        )
    return summaries
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_session_analysis_topics.py -v`
Expected: PASS (15 tests)

- [ ] **Step 5: Commit**

```bash
git add src/session_analysis/topics.py tests/test_session_analysis_topics.py
git commit -m "feat(session-analysis): pure topic math — choose_k, sliver collapse, medoid summaries"
```

---

### Task 3: The scikit-learn adapter

**Files:**
- Create: `src/session_analysis/fit.py`
- Test: `tests/test_session_analysis_fit.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `clustering_available() -> bool`, `KMeansResult` (frozen dataclass: `labels: list[int]`, `centroids: list[list[float]]`, `distances: list[float]`), `kmeans_fit(vectors: list[list[float]], k: int, *, seed: int, n_init: int = 3) -> KMeansResult`, `nearest_centroid(vector: list[float], centroids: list[list[float]]) -> tuple[int, float]`.

This is the ONLY module in `src/session_analysis/` allowed to import numpy or sklearn, and both imports live inside function bodies so the package still imports cleanly on an instance without the `embeddings` extra.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_session_analysis_fit.py
"""The sklearn surface is one thin adapter, so its tests are correspondingly
thin: does it recover obvious structure, and is it deterministic."""

import math

import pytest

from src.session_analysis.fit import (
    KMeansResult,
    clustering_available,
    kmeans_fit,
    nearest_centroid,
)

pytestmark = pytest.mark.skipif(
    not clustering_available(),
    reason="clustering needs the agnes[embeddings] extra (scikit-learn)",
)


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector]


def _three_blobs() -> list[list[float]]:
    """Three well-separated, L2-normalized blobs in 4-space, 12 points total."""
    centers = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
    points = []
    for index, center in enumerate(centers):
        for jitter in (0.0, 0.01, 0.02, 0.03):
            moved = list(center)
            moved[3] = jitter + index * 0.001
            points.append(_unit(moved))
    return points


def test_kmeans_recovers_three_separated_blobs():
    result = kmeans_fit(_three_blobs(), 3, seed=42)

    assert isinstance(result, KMeansResult)
    assert len(result.labels) == 12
    assert len(result.centroids) == 3
    assert len(result.distances) == 12
    # Each contiguous group of 4 must share one label, and the three groups
    # must use three different labels.
    groups = [set(result.labels[i : i + 4]) for i in (0, 4, 8)]
    assert all(len(group) == 1 for group in groups)
    assert len({next(iter(group)) for group in groups}) == 3


def test_kmeans_is_deterministic_for_a_fixed_seed():
    vectors = _three_blobs()
    first = kmeans_fit(vectors, 3, seed=42)
    second = kmeans_fit(vectors, 3, seed=42)
    assert first.labels == second.labels
    assert first.centroids == second.centroids


def test_kmeans_distances_are_non_negative_and_small_for_tight_blobs():
    result = kmeans_fit(_three_blobs(), 3, seed=42)
    assert all(d >= 0.0 for d in result.distances)
    assert max(result.distances) < 0.1


def test_kmeans_rejects_k_larger_than_n():
    with pytest.raises(ValueError):
        kmeans_fit(_three_blobs(), 99, seed=42)


def test_kmeans_rejects_empty_input():
    with pytest.raises(ValueError):
        kmeans_fit([], 2, seed=42)


def test_nearest_centroid_picks_the_closest_and_reports_distance():
    centroids = [[1.0, 0.0], [0.0, 1.0]]
    index, distance = nearest_centroid([0.9, 0.1], centroids)
    assert index == 0
    assert distance == pytest.approx(math.sqrt(0.01 + 0.01), abs=1e-6)


def test_nearest_centroid_rejects_empty_centroids():
    with pytest.raises(ValueError):
        nearest_centroid([1.0, 0.0], [])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_session_analysis_fit.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.session_analysis.fit'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/session_analysis/fit.py
"""The ONLY numpy/sklearn surface in this package (design 2026-09-16).

Both imports live inside function bodies, so ``import src.session_analysis``
still succeeds on an instance without the ``embeddings`` extra — the package's
purity contract is about I/O, but its IMPORTABILITY has to survive a default
image too.

Why plain KMeans is correct rather than an approximation: ``src.ingest.
embeddings.embed_texts`` returns L2-normalized vectors
(``normalize_embeddings=True``), and Euclidean KMeans over unit vectors IS
spherical/cosine clustering. Nothing here is compensating for a mismatch
between the metric we want and the metric we run.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass


def clustering_available() -> bool:
    """True when scikit-learn is importable, without importing it.

    Mirrors ``src.ingest.embeddings.embedding_capability``'s discipline: a
    labeling path must be able to ask "could we cluster" without paying an
    import that drags scipy and numpy into a process that will never use them.
    """
    return importlib.util.find_spec("sklearn") is not None


@dataclass(frozen=True)
class KMeansResult:
    labels: list[int]
    centroids: list[list[float]]
    distances: list[float]


def kmeans_fit(
    vectors: list[list[float]],
    k: int,
    *,
    seed: int,
    n_init: int = 3,
) -> KMeansResult:
    """Cluster ``vectors`` into ``k`` groups; returns labels, centroids, distances.

    ``distances`` is each point's Euclidean distance to its OWN centroid. It is
    stored per assignment because it is the only thing that later tells an
    operator whether a conversation landed somewhere sensible or merely
    somewhere least-wrong.
    """
    if not vectors:
        raise ValueError("kmeans_fit needs at least one vector")
    if k > len(vectors):
        raise ValueError(f"k={k} exceeds n={len(vectors)}")

    import numpy as np
    from sklearn.cluster import MiniBatchKMeans

    matrix = np.asarray(vectors, dtype=np.float32)
    model = MiniBatchKMeans(
        n_clusters=k,
        init="k-means++",
        n_init=n_init,
        random_state=seed,
    ).fit(matrix)

    centroids = model.cluster_centers_
    labels = model.labels_
    distances = np.linalg.norm(matrix - centroids[labels], axis=1)

    return KMeansResult(
        labels=[int(x) for x in labels],
        centroids=[[float(x) for x in row] for row in centroids],
        distances=[float(x) for x in distances],
    )


def nearest_centroid(vector: list[float], centroids: list[list[float]]) -> tuple[int, float]:
    """Index of the closest centroid and the distance to it.

    This is the whole of the incremental assign step: one conversation against
    k centroids, no model refit and no LLM call.
    """
    if not centroids:
        raise ValueError("nearest_centroid needs at least one centroid")

    import numpy as np

    distances = np.linalg.norm(
        np.asarray(centroids, dtype=np.float32) - np.asarray(vector, dtype=np.float32),
        axis=1,
    )
    index = int(np.argmin(distances))
    return index, float(distances[index])
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_session_analysis_fit.py -v`
Expected: PASS (7 tests). If they SKIP instead, the local venv lacks the extra — install it with `uv pip install -e ".[dev,server,embeddings]"` and re-run, because these tests must actually execute at least once before this task is committed.

- [ ] **Step 5: Verify the package still imports without the extra**

```bash
.venv/bin/python -c "
import sys, importlib
sys.modules['sklearn'] = None
sys.modules['numpy'] = None
import src.session_analysis.fit as f
print('imported ok; clustering_available =', f.clustering_available())
"
```

Expected: prints `imported ok; ...` with no traceback. A failure here means an import escaped a function body.

- [ ] **Step 6: Commit**

```bash
git add src/session_analysis/fit.py tests/test_session_analysis_fit.py
git commit -m "feat(session-analysis): lazily-imported KMeans adapter"
```

---

### Task 4: Models and migration 0123

**Files:**
- Create: `src/models/session_topics.py`
- Create: `migrations/versions/0123_session_topics.py`
- Modify: `scripts/migrate_duckdb_to_pg/__init__.py` (`_PK_COLUMNS`)
- Modify: `migrations/shipped_revision_ids.txt`
- Modify: `src/db_pg.py` if models are not auto-discovered — check how `src/models/session_facets.py` is imported and follow it exactly.

**Interfaces:**
- Consumes: `EMBEDDING_VERSION` (Task 1) conceptually; no import.
- Produces: `SessionFacetEmbedding`, `SessionTopicRun`, `SessionTopic`, `SessionTopicAssignment`; tables `session_facet_embeddings`, `session_topic_runs`, `session_topics`, `session_topic_assignments`.

- [ ] **Step 1: Confirm how models reach `Base.metadata`**

```bash
grep -rn "session_facets" src/db_pg.py migrations/env.py | head
```

Whatever import mechanism `src/models/session_facets.py` uses, mirror it for `src/models/session_topics.py`. Do not invent a new one.

- [ ] **Step 2: Write the failing test**

```python
# tests/db_pg/test_session_topics_schema.py
"""The four tables land together; this pins their shape and the two guards
that would otherwise surface as a red CI run rather than as a design choice."""

from src.db_pg import Base


def test_all_four_tables_are_registered():
    names = set(Base.metadata.tables)
    assert {
        "session_facet_embeddings",
        "session_topic_runs",
        "session_topics",
        "session_topic_assignments",
    } <= names


def test_composite_pk_tables_are_in_the_pk_columns_map():
    """Non-``id`` primary keys must be declared for the data-migration tool.

    ``tests/db_pg/test_data_migration.py::test_non_id_pk_tables_are_in_pk_columns_map``
    enforces this globally; asserting it here too means THIS task fails rather
    than an unrelated suite three tasks later.
    """
    from scripts.migrate_duckdb_to_pg import _PK_COLUMNS

    assert _PK_COLUMNS["session_facet_embeddings"] == ["source", "thread_id"]
    assert _PK_COLUMNS["session_topics"] == ["run_id", "topic_id"]
    assert _PK_COLUMNS["session_topic_assignments"] == ["run_id", "source", "thread_id"]


def test_embeddings_cascade_from_session_facets():
    fks = list(Base.metadata.tables["session_facet_embeddings"].foreign_key_constraints)
    assert fks, "session_facet_embeddings must cascade from session_facets"
    assert all(fk.ondelete == "CASCADE" for fk in fks)


def test_revision_is_shipped():
    from pathlib import Path

    shipped = Path("migrations/shipped_revision_ids.txt").read_text().split()
    assert "0123_session_topics" in shipped
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_session_topics_schema.py -v`
Expected: FAIL — the tables are absent from `Base.metadata`.

- [ ] **Step 4: Write the models**

```python
# src/models/session_topics.py
"""Clustering tiers for session analysis (design 2026-09-16).

FOUR tables, one Alembic revision, all PG-ONLY under the A3 ratchet
(``CLAUDE.md`` -> "Dual-backend discipline"): no DuckDB siblings, no
``src/db.py`` step, registered ``PG``-only in ``src.repositories._REGISTRY``.

Why the embedding is its own table rather than a column on ``session_facets``:
``SessionFacetsPgRepository.upsert`` builds its ``ON CONFLICT DO UPDATE`` set
from EVERY non-PK column, so an ``embedding`` column there would be
overwritten on every re-extraction — including with ``NULL`` by a facets
driver running on an image with no embedder. The split is forced by the
existing write path.

Why assignments are run-scoped rather than a column on the facet row: a fit
that dies halfway then leaves a ``status='failed'`` run BESIDE an untouched
``active`` one, instead of leaving the corpus half-old and half-new with
nothing recording which half is which.

``sa.ARRAY(sa.REAL)`` rather than pgvector: pgvector is not installed anywhere
in this codebase (no migration issues ``CREATE EXTENSION vector``), and taking
on a Postgres extension dependency for k=125 centroid comparisons is out of
proportion. Note this is NOT the reason ``corpus_chunks.embedding`` uses
``real[]`` — that one matches DuckDB's ``FLOAT[384]`` precision for
round-trip parity, which a PG-only table has no need of.

Every ``server_default`` below mirrors the literal in
``migrations/versions/0123_session_topics.py`` exactly —
``compare_server_default=True`` in ``tests/db_pg/test_alembic_roundtrip.py``
diffs the two, so a client-side-only ``default=`` reads as drift even when
type and nullability already agree.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    REAL,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SessionFacetEmbedding(Base):
    """One vector per analysed conversation, keyed by the facet row it came from."""

    __tablename__ = "session_facet_embeddings"

    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)

    #: sha256 of the composed facet text. The embedding cache key, alongside
    #: ``embedding_version`` — and NOT ``conversation_end``: a re-extraction
    #: that produces identical text correctly skips the re-embed.
    text_sha256: Mapped[str] = mapped_column(String, nullable=False)
    embedding_version: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(ARRAY(REAL), nullable=False)
    embedded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["source", "thread_id"],
            ["session_facets.source", "session_facets.thread_id"],
            ondelete="CASCADE",
        ),
        # The assign job's staleness scan reads every row's version.
        Index("ix_session_facet_embeddings_version", "embedding_version"),
    )


class SessionTopicRun(Base):
    """One KMeans fit. Immutable once complete."""

    __tablename__ = "session_topic_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: running | active | superseded | failed
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'running'"))
    algorithm: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'minibatch-kmeans'"))
    k: Mapped[int | None] = mapped_column(Integer, nullable=True)
    n_conversations: Mapped[int | None] = mapped_column(Integer, nullable=True)
    random_seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    n_init: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String, nullable=True)
    #: A run whose embedding_version no longer matches the current constant is
    #: INVALID, not merely old: its centroids are points in the old vector
    #: space, so assigning a newly-embedded row against them is meaningless.
    embedding_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mean_distance: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_session_topic_runs_status", "status"),)


class SessionTopic(Base):
    """One leaf topic within a run. Increment 3 adds name/description here."""

    __tablename__ = "session_topics"

    run_id: Mapped[str] = mapped_column(
        String, ForeignKey("session_topic_runs.id", ondelete="CASCADE"), primary_key=True
    )
    #: 0 is reserved for the miscellaneous bucket (collapsed slivers).
    topic_id: Mapped[int] = mapped_column(Integer, primary_key=True)

    size: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Same 384-dim space as SessionFacetEmbedding.embedding, length-validated
    #: on the same rule.
    centroid: Mapped[list[float]] = mapped_column(ARRAY(REAL), nullable=False)
    mean_distance: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0"))
    medoid_source: Mapped[str | None] = mapped_column(String, nullable=True)
    medoid_thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    #: The medoid's task_label. Increment 3 replaces this with a generated name.
    provisional_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_misc: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())


class SessionTopicAssignment(Base):
    """One conversation's placement within one run."""

    __tablename__ = "session_topic_assignments"

    run_id: Mapped[str] = mapped_column(
        String, ForeignKey("session_topic_runs.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)

    topic_id: Mapped[int] = mapped_column(Integer, nullable=False)
    distance: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0"))
    #: fit | nearest_centroid — the share of the latter IS the drift metric.
    assigned_by: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'fit'"))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        # Drill-through: every conversation in one topic of one run.
        Index("ix_session_topic_assignments_run_topic", "run_id", "topic_id"),
    )
```

- [ ] **Step 5: Write the migration**

```python
# migrations/versions/0123_session_topics.py
"""session topics — embeddings, runs, topics and assignments.

Increment 2 of ``docs/superpowers/specs/2026-09-16-session-analysis-
clustering-design.md``. Four tables land together because they are one
feature's storage and are meaningless apart; ``0029_collections_v82.py`` sets
the precedent for a multi-table revision.

PG-ONLY (A3 PG-first ratchet): Alembic-only, with no matching
``_vN_to_v(N+1)`` step in ``src/db.py`` and no DuckDB repository siblings.

Revision ID: 0123_session_topics
Revises: 0122_session_facets
Create Date: 2026-09-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0123_session_topics"
down_revision: str | None = "0122_session_facets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "session_facet_embeddings" not in existing:
        op.create_table(
            "session_facet_embeddings",
            sa.Column("source", sa.String(), primary_key=True),
            sa.Column("thread_id", sa.String(), primary_key=True),
            sa.Column("text_sha256", sa.String(), nullable=False),
            sa.Column("embedding_version", sa.Integer(), nullable=False),
            sa.Column("embedding", ARRAY(sa.REAL()), nullable=False),
            sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["source", "thread_id"],
                ["session_facets.source", "session_facets.thread_id"],
                ondelete="CASCADE",
            ),
        )
        op.create_index(
            "ix_session_facet_embeddings_version", "session_facet_embeddings", ["embedding_version"]
        )

    if "session_topic_runs" not in existing:
        op.create_table(
            "session_topic_runs",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'running'")),
            sa.Column(
                "algorithm", sa.String(), nullable=False, server_default=sa.text("'minibatch-kmeans'")
            ),
            sa.Column("k", sa.Integer(), nullable=True),
            sa.Column("n_conversations", sa.Integer(), nullable=True),
            sa.Column("random_seed", sa.Integer(), nullable=True),
            sa.Column("n_init", sa.Integer(), nullable=True),
            sa.Column("embedding_model", sa.String(), nullable=True),
            sa.Column("embedding_version", sa.Integer(), nullable=True),
            sa.Column("mean_distance", sa.Float(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
        )
        op.create_index("ix_session_topic_runs_status", "session_topic_runs", ["status"])

    if "session_topics" not in existing:
        op.create_table(
            "session_topics",
            sa.Column(
                "run_id",
                sa.String(),
                sa.ForeignKey("session_topic_runs.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("topic_id", sa.Integer(), primary_key=True),
            sa.Column("size", sa.Integer(), nullable=False),
            sa.Column("centroid", ARRAY(sa.REAL()), nullable=False),
            sa.Column("mean_distance", sa.Float(), nullable=False, server_default=sa.text("0")),
            sa.Column("medoid_source", sa.String(), nullable=True),
            sa.Column("medoid_thread_id", sa.String(), nullable=True),
            sa.Column("provisional_name", sa.Text(), nullable=True),
            sa.Column("is_misc", sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    if "session_topic_assignments" not in existing:
        op.create_table(
            "session_topic_assignments",
            sa.Column(
                "run_id",
                sa.String(),
                sa.ForeignKey("session_topic_runs.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("source", sa.String(), primary_key=True),
            sa.Column("thread_id", sa.String(), primary_key=True),
            sa.Column("topic_id", sa.Integer(), nullable=False),
            sa.Column("distance", sa.Float(), nullable=False, server_default=sa.text("0")),
            sa.Column("assigned_by", sa.String(), nullable=False, server_default=sa.text("'fit'")),
            sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_session_topic_assignments_run_topic",
            "session_topic_assignments",
            ["run_id", "topic_id"],
        )


def downgrade() -> None:
    op.drop_table("session_topic_assignments")
    op.drop_table("session_topics")
    op.drop_table("session_topic_runs")
    op.drop_table("session_facet_embeddings")
```

- [ ] **Step 6: Register the composite primary keys**

In `scripts/migrate_duckdb_to_pg/__init__.py`, extend `_PK_COLUMNS` (the entry for `session_facets` at the end of the dict is the model to follow):

```python
    # Session-analysis clustering (0123_session_topics). Like session_facets
    # above, these are keyed on natural pairs/triples rather than "id".
    "session_facet_embeddings": ["source", "thread_id"],
    "session_topics": ["run_id", "topic_id"],
    "session_topic_assignments": ["run_id", "source", "thread_id"],
```

`session_topic_runs` has a plain `id` and is deliberately NOT listed.

- [ ] **Step 7: Record the shipped revision**

```bash
echo "0123_session_topics" >> migrations/shipped_revision_ids.txt
tail -2 migrations/shipped_revision_ids.txt
```

- [ ] **Step 8: Run the schema tests plus the two global guards**

```bash
.venv/bin/pytest tests/db_pg/test_session_topics_schema.py -v
.venv/bin/pytest tests/db_pg/test_data_migration.py::test_non_id_pk_tables_are_in_pk_columns_map -v
.venv/bin/pytest tests/test_alembic_revision_ratchet.py -v
.venv/bin/pytest tests/db_pg/test_alembic_roundtrip.py -v
.venv/bin/pytest tests/test_db_schema_version_frozen.py tests/test_repository_registry_pg_first_ratchet.py -v
```

Expected: all PASS. `test_alembic_roundtrip` is the one that catches a `server_default` mismatch between the model and the migration — if it reports drift, fix the **model or migration literal**, never the test.

- [ ] **Step 9: Commit**

```bash
git add src/models/session_topics.py migrations/versions/0123_session_topics.py \
        migrations/shipped_revision_ids.txt scripts/migrate_duckdb_to_pg/__init__.py \
        tests/db_pg/test_session_topics_schema.py
git commit -m "feat(session-analysis): clustering tables (0123_session_topics)"
```

---

### Task 5: Repositories and factory registration

**Files:**
- Create: `src/repositories/session_facet_embeddings_pg.py`
- Create: `src/repositories/session_topics_pg.py`
- Modify: `src/repositories/__init__.py` (`_REGISTRY`, two factory functions, `__all__`)
- Modify: `src/repositories/session_facets_pg.py` (one-line stale docstring correction)
- Test: `tests/db_pg/test_session_topics_repo.py`

**Interfaces:**
- Consumes: models from Task 4.
- Produces:
  - `session_facet_embeddings_repo()` → `SessionFacetEmbeddingsPgRepository` with `get_states() -> dict[tuple[str, str], tuple[str, int]]`, `upsert_many(rows: list[dict]) -> int`, `load_for_version(embedding_version: int) -> list[dict]`, `pending_count(embedding_version: int) -> int`
  - `session_topics_repo()` → `SessionTopicsPgRepository` with `active_run() -> dict | None`, `start_run(...) -> None`, `complete_run(...) -> None`, `fail_run(run_id, *, error, completed_at) -> None`, `rows_needing_assignment(run_id: str, embedding_version: int) -> list[dict]`, `assign_many(run_id: str, rows: list[dict]) -> int`, `topics_for(run_id: str) -> list[dict]`, `drift_for(run_id: str) -> dict`, `sample_conversations(run_id: str, topic_id: int, limit: int) -> list[dict]`

Row shapes (use these keys exactly — Task 7 depends on them):
- embedding row: `{"source", "thread_id", "text_sha256", "embedding_version", "embedding", "embedded_at"}`
- topic row: `{"topic_id", "size", "centroid", "mean_distance", "medoid_source", "medoid_thread_id", "provisional_name", "is_misc"}`
- assignment row: `{"source", "thread_id", "topic_id", "distance", "assigned_by", "assigned_at"}`

- [ ] **Step 1: Write the failing test**

```python
# tests/db_pg/test_session_topics_repo.py
"""Contract tests for the two clustering repos.

Follow the fixture style already used by tests/db_pg/test_session_facets_*.py
in this directory — reuse its Postgres engine fixture rather than standing up
a new one.
"""

from datetime import datetime, timedelta, timezone

import pytest

from src.repositories import session_facet_embeddings_repo, session_topics_repo

NOW = datetime(2026, 9, 16, 12, 0, tzinfo=timezone.utc)


def _facet(pg_seed, source, thread_id, label="a label"):
    """Insert the parent session_facets row an embedding cascades from."""
    from src.repositories import session_facets_repo

    session_facets_repo().upsert(
        {
            "source": source,
            "thread_id": thread_id,
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": label,
            "conversation_end": NOW,
        }
    )


def _embedding(source, thread_id, *, sha="s1", version=1, vector=None, at=NOW):
    return {
        "source": source,
        "thread_id": thread_id,
        "text_sha256": sha,
        "embedding_version": version,
        "embedding": vector or [0.1, 0.2],
        "embedded_at": at,
    }


def test_get_states_returns_sha_and_version_per_key(pg_app):
    _facet(pg_app, "chat", "t1")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1", sha="abc", version=2)])

    assert session_facet_embeddings_repo().get_states() == {("chat", "t1"): ("abc", 2)}


def test_upsert_many_replaces_rather_than_appends(pg_app):
    _facet(pg_app, "chat", "t1")
    repo = session_facet_embeddings_repo()
    repo.upsert_many([_embedding("chat", "t1", sha="old")])
    repo.upsert_many([_embedding("chat", "t1", sha="new")])

    assert repo.get_states() == {("chat", "t1"): ("new", 1)}


def test_load_for_version_excludes_other_versions(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    session_facet_embeddings_repo().upsert_many(
        [_embedding("chat", "t1", version=1), _embedding("chat", "t2", version=2)]
    )

    loaded = session_facet_embeddings_repo().load_for_version(1)
    assert [(r["source"], r["thread_id"]) for r in loaded] == [("chat", "t1")]


def test_pending_count_sees_missing_and_stale_versions(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    _facet(pg_app, "chat", "t3")
    session_facet_embeddings_repo().upsert_many(
        [_embedding("chat", "t1", version=1), _embedding("chat", "t2", version=99)]
    )

    # t2 is stale (wrong version), t3 has no embedding at all.
    assert session_facet_embeddings_repo().pending_count(1) == 2


def test_deleting_a_facet_cascades_to_its_embedding(pg_app):
    _facet(pg_app, "chat", "t1")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1")])

    from sqlalchemy import text as sql_text

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sql_text("DELETE FROM session_facets WHERE thread_id = 't1'"))

    assert session_facet_embeddings_repo().get_states() == {}


def _complete_a_run(run_id="r1", *, topic_id=1, keys=(("chat", "t1"),)):
    repo = session_topics_repo()
    repo.start_run(
        run_id,
        created_at=NOW,
        random_seed=42,
        n_init=3,
        embedding_model="bge-small",
        embedding_version=1,
    )
    repo.complete_run(
        run_id,
        topics=[
            {
                "topic_id": topic_id,
                "size": len(keys),
                "centroid": [0.1, 0.2],
                "mean_distance": 0.3,
                "medoid_source": keys[0][0],
                "medoid_thread_id": keys[0][1],
                "provisional_name": "a label",
                "is_misc": False,
            }
        ],
        assignments=[
            {
                "source": s,
                "thread_id": t,
                "topic_id": topic_id,
                "distance": 0.3,
                "assigned_by": "fit",
                "assigned_at": NOW,
            }
            for s, t in keys
        ],
        k=1,
        n_conversations=len(keys),
        mean_distance=0.3,
        completed_at=NOW,
    )
    return repo


def test_complete_run_makes_it_active(pg_app):
    _facet(pg_app, "chat", "t1")
    repo = _complete_a_run()

    run = repo.active_run()
    assert run is not None
    assert run["id"] == "r1"
    assert run["status"] == "active"
    assert run["k"] == 1


def test_a_second_completed_run_supersedes_the_first(pg_app):
    _facet(pg_app, "chat", "t1")
    _complete_a_run("r1")
    repo = _complete_a_run("r2")

    assert repo.active_run()["id"] == "r2"


def test_fail_run_leaves_the_previous_active_run_intact(pg_app):
    """The invariant that makes run-scoped assignments worth their key."""
    _facet(pg_app, "chat", "t1")
    repo = _complete_a_run("r1")

    repo.start_run(
        "r2",
        created_at=NOW,
        random_seed=42,
        n_init=3,
        embedding_model="bge-small",
        embedding_version=1,
    )
    repo.fail_run("r2", error="boom", completed_at=NOW)

    assert repo.active_run()["id"] == "r1"


def test_rows_needing_assignment_covers_unassigned_and_restaled(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    embeddings = session_facet_embeddings_repo()
    embeddings.upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])

    repo = _complete_a_run("r1", keys=(("chat", "t1"), ("chat", "t2")))
    assert repo.rows_needing_assignment("r1", 1) == []

    # t1's facet text changed: re-embedded AFTER it was assigned.
    embeddings.upsert_many(
        [_embedding("chat", "t1", sha="changed", at=NOW + timedelta(minutes=5))]
    )

    pending = repo.rows_needing_assignment("r1", 1)
    assert [(r["source"], r["thread_id"]) for r in pending] == [("chat", "t1")]


def test_drift_counts_incremental_assignments(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])
    repo = _complete_a_run("r1", keys=(("chat", "t1"),))

    repo.assign_many(
        "r1",
        [
            {
                "source": "chat",
                "thread_id": "t2",
                "topic_id": 1,
                "distance": 0.9,
                "assigned_by": "nearest_centroid",
                "assigned_at": NOW,
            }
        ],
    )

    assert repo.drift_for("r1") == {"total": 2, "incremental": 1}


def test_sample_conversations_returns_nearest_first(pg_app):
    _facet(pg_app, "chat", "t1", label="closest")
    _facet(pg_app, "chat", "t2", label="furthest")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])
    repo = _complete_a_run("r1", keys=(("chat", "t1"),))
    repo.assign_many(
        "r1",
        [
            {
                "source": "chat",
                "thread_id": "t2",
                "topic_id": 1,
                "distance": 9.0,
                "assigned_by": "nearest_centroid",
                "assigned_at": NOW,
            }
        ],
    )

    rows = repo.sample_conversations("r1", 1, limit=10)
    assert [r["thread_id"] for r in rows] == ["t1", "t2"]
    assert rows[0]["task_label"] == "closest"


def test_repos_are_registered_pg_only():
    from src.repositories import _REGISTRY

    for key in ("session_facet_embeddings", "session_topics"):
        assert set(_REGISTRY[key]) == {"pg"}, f"{key} must be Postgres-only under A3"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_session_topics_repo.py -v`
Expected: FAIL with `ImportError: cannot import name 'session_facet_embeddings_repo'`

If `pg_app` is not the fixture name used by the sibling `tests/db_pg/` files, read one of them and use whatever fixture they use. Do not invent a fixture.

- [ ] **Step 3: Write the embeddings repository**

```python
# src/repositories/session_facet_embeddings_pg.py
"""Embedding tier for session-analysis clustering (design 2026-09-16).

PG-ONLY under the A3 ratchet. Written by the assign job, read by the fit job.

The cache key is ``(text_sha256, embedding_version)``, and BOTH halves are
load-bearing. ``text_sha256`` alone misses a model or normalization change,
because it is computed from the composed text and does not move when only
``EMBEDDING_VERSION`` does — which would silently leave rows embedded under an
old model and let a later fit blend two vector spaces in one KMeans run.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.models.session_facets import SessionFacet
from src.models.session_topics import SessionFacetEmbedding


class SessionFacetEmbeddingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_states(self) -> dict[tuple[str, str], tuple[str, int]]:
        """Every stored ``(key -> (sha, version))`` — one query, not one per row."""
        stmt = select(
            SessionFacetEmbedding.source,
            SessionFacetEmbedding.thread_id,
            SessionFacetEmbedding.text_sha256,
            SessionFacetEmbedding.embedding_version,
        )
        with self._engine.connect() as conn:
            return {(r[0], r[1]): (r[2], r[3]) for r in conn.execute(stmt)}

    def upsert_many(self, rows: list[dict[str, Any]]) -> int:
        """Insert or replace embeddings. A re-embed REPLACES; it never appends."""
        if not rows:
            return 0
        table = SessionFacetEmbedding.__table__
        stmt = pg_insert(table).values(rows)
        update_cols = {
            c.name: stmt.excluded[c.name]
            for c in table.columns
            if c.name not in ("source", "thread_id")
        }
        stmt = stmt.on_conflict_do_update(index_elements=["source", "thread_id"], set_=update_cols)
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return len(rows)

    def load_for_version(self, embedding_version: int) -> list[dict[str, Any]]:
        """Every embedding at the CURRENT version — the fit's input.

        Filtering by version here is belt-and-braces beside the assign job's
        own predicate: the run-level check already treats a version mismatch
        as fully invalid, so the fit should not trust the tier above it to
        have been cleaned.
        """
        stmt = (
            select(
                SessionFacetEmbedding.source,
                SessionFacetEmbedding.thread_id,
                SessionFacetEmbedding.embedding,
            )
            .where(SessionFacetEmbedding.embedding_version == embedding_version)
            .order_by(SessionFacetEmbedding.source, SessionFacetEmbedding.thread_id)
        )
        with self._engine.connect() as conn:
            return [
                {"source": r[0], "thread_id": r[1], "embedding": list(r[2])}
                for r in conn.execute(stmt)
            ]

    def pending_count(self, embedding_version: int) -> int:
        """Analysed conversations with no current embedding.

        Reported separately from drift and never folded into it: drift is
        computed over rows that HAVE an assignment, so a growing never-embedded
        backlog is invisible to it. One number answers "are the topics still
        true"; this one answers "are the topics still about everything".
        """
        joined = select(func.count()).select_from(
            SessionFacet.__table__.outerjoin(
                SessionFacetEmbedding.__table__,
                (SessionFacet.source == SessionFacetEmbedding.source)
                & (SessionFacet.thread_id == SessionFacetEmbedding.thread_id),
            )
        ).where(
            (SessionFacetEmbedding.source.is_(None))
            | (SessionFacetEmbedding.embedding_version != embedding_version)
        )
        with self._engine.connect() as conn:
            return int(conn.execute(joined).scalar_one())
```

- [ ] **Step 4: Write the topics repository**

```python
# src/repositories/session_topics_pg.py
"""Run / topic / assignment tier for session-analysis clustering.

PG-ONLY under the A3 ratchet.

``complete_run`` is ONE transaction that writes the topics, writes the
assignments, flips this run to ``active`` and supersedes the previous one. A
fit that dies before it therefore leaves a ``failed`` run beside an untouched
``active`` one, rather than a corpus half-old and half-new with nothing
recording which half is which.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Engine, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.models.session_facets import SessionFacet
from src.models.session_topics import SessionTopic, SessionTopicAssignment, SessionTopicRun


class SessionTopicsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def active_run(self) -> dict[str, Any] | None:
        stmt = (
            select(SessionTopicRun)
            .where(SessionTopicRun.status == "active")
            .order_by(SessionTopicRun.completed_at.desc())
            .limit(1)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def start_run(
        self,
        run_id: str,
        *,
        created_at: datetime,
        random_seed: int,
        n_init: int,
        embedding_model: str,
        embedding_version: int,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(SessionTopicRun.__table__).values(
                    id=run_id,
                    created_at=created_at,
                    status="running",
                    algorithm="minibatch-kmeans",
                    random_seed=random_seed,
                    n_init=n_init,
                    embedding_model=embedding_model,
                    embedding_version=embedding_version,
                )
            )

    def complete_run(
        self,
        run_id: str,
        *,
        topics: list[dict[str, Any]],
        assignments: list[dict[str, Any]],
        k: int,
        n_conversations: int,
        mean_distance: float,
        completed_at: datetime,
    ) -> None:
        with self._engine.begin() as conn:
            if topics:
                conn.execute(
                    pg_insert(SessionTopic.__table__),
                    [{"run_id": run_id, **t} for t in topics],
                )
            if assignments:
                conn.execute(
                    pg_insert(SessionTopicAssignment.__table__),
                    [{"run_id": run_id, **a} for a in assignments],
                )
            # Supersede first, activate second: two active runs must never
            # coexist, not even inside this transaction's own ordering.
            conn.execute(
                update(SessionTopicRun.__table__)
                .where(SessionTopicRun.status == "active")
                .values(status="superseded")
            )
            conn.execute(
                update(SessionTopicRun.__table__)
                .where(SessionTopicRun.id == run_id)
                .values(
                    status="active",
                    k=k,
                    n_conversations=n_conversations,
                    mean_distance=mean_distance,
                    completed_at=completed_at,
                )
            )

    def fail_run(self, run_id: str, *, error: str, completed_at: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(SessionTopicRun.__table__)
                .where(SessionTopicRun.id == run_id)
                .values(status="failed", error=error[:2000], completed_at=completed_at)
            )

    def rows_needing_assignment(self, run_id: str, embedding_version: int) -> list[dict[str, Any]]:
        """Embeddings with no assignment for this run, or one older than them.

        ``assigned_at < embedded_at`` is the whole point: a re-extracted
        conversation already HAS an assignment — a stale one, pointing at the
        topic its previous facet text landed in — so selecting only unassigned
        rows would leave it stale forever.
        """
        from src.models.session_topics import SessionFacetEmbedding

        e = SessionFacetEmbedding
        a = SessionTopicAssignment
        stmt = (
            select(e.source, e.thread_id, e.embedding)
            .select_from(
                e.__table__.outerjoin(
                    a.__table__,
                    (a.run_id == run_id) & (a.source == e.source) & (a.thread_id == e.thread_id),
                )
            )
            .where(e.embedding_version == embedding_version)
            .where(a.run_id.is_(None) | (a.assigned_at < e.embedded_at))
            .order_by(e.source, e.thread_id)
        )
        with self._engine.connect() as conn:
            return [
                {"source": r[0], "thread_id": r[1], "embedding": list(r[2])}
                for r in conn.execute(stmt)
            ]

    def assign_many(self, run_id: str, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        table = SessionTopicAssignment.__table__
        stmt = pg_insert(table).values([{"run_id": run_id, **r} for r in rows])
        update_cols = {
            c.name: stmt.excluded[c.name]
            for c in table.columns
            if c.name not in ("run_id", "source", "thread_id")
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=["run_id", "source", "thread_id"], set_=update_cols
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return len(rows)

    def topics_for(self, run_id: str) -> list[dict[str, Any]]:
        stmt = (
            select(SessionTopic)
            .where(SessionTopic.run_id == run_id)
            .order_by(SessionTopic.size.desc(), SessionTopic.topic_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def drift_for(self, run_id: str) -> dict[str, int]:
        """Total assignments and how many were placed after the fit."""
        a = SessionTopicAssignment
        stmt = select(
            func.count(),
            func.count().filter(a.assigned_by == "nearest_centroid"),
        ).where(a.run_id == run_id)
        with self._engine.connect() as conn:
            total, incremental = conn.execute(stmt).one()
        return {"total": int(total), "incremental": int(incremental)}

    def sample_conversations(self, run_id: str, topic_id: int, limit: int) -> list[dict[str, Any]]:
        """Members of one topic, most representative (nearest centroid) first."""
        a = SessionTopicAssignment
        f = SessionFacet
        stmt = (
            select(
                a.source,
                a.thread_id,
                a.distance,
                a.assigned_by,
                f.task_label,
                f.task_summary,
                f.task_category,
                f.task_succeeded,
                f.conversation_start,
            )
            .select_from(
                a.__table__.join(
                    f.__table__, (a.source == f.source) & (a.thread_id == f.thread_id)
                )
            )
            .where((a.run_id == run_id) & (a.topic_id == topic_id))
            .order_by(a.distance.asc(), a.thread_id.asc())
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]
```

- [ ] **Step 5: Register both repos in the factory**

In `src/repositories/__init__.py`:

1. Add to `__all__` (near `"session_facets_repo"`):

```python
    "session_facet_embeddings_repo",
    "session_topics_repo",
```

2. Add to `_REGISTRY`, immediately after the `"session_facets"` entry:

```python
    # Session-analysis clustering (0123_session_topics) — POSTGRES-ONLY under
    # the A3 ratchet, same as session_facets above. No DuckDB siblings.
    "session_facet_embeddings": {
        PG: (
            "src.repositories.session_facet_embeddings_pg",
            "SessionFacetEmbeddingsPgRepository",
        ),
    },
    "session_topics": {
        PG: ("src.repositories.session_topics_pg", "SessionTopicsPgRepository"),
    },
```

3. Add the two factory functions beside `session_facets_repo`:

```python
def session_facet_embeddings_repo() -> Any:
    return _build("session_facet_embeddings")


def session_topics_repo() -> Any:
    return _build("session_topics")
```

- [ ] **Step 6: Correct the stale docstring in the facets repo**

In `src/repositories/session_facets_pg.py`, the `upsert` docstring says the queue "dedupes a pending key, not a running one". That does not match `src/repositories/jobs_pg.py`, whose partial unique index is `WHERE idempotency_key IS NOT NULL AND status IN ('queued', 'running')`. Replace that clause with:

```
    read order. (The job queue's idempotency key dedupes against a RUNNING
    job too — see the partial unique index in ``src/repositories/jobs_pg.py``
    — but two jobs can still overlap when one was enqueued under a different
    key, so this guard is not redundant.)
```

Keep the surrounding paragraph and the guard itself unchanged; only the parenthetical claim about dedupe was wrong.

- [ ] **Step 7: Run the tests**

```bash
.venv/bin/pytest tests/db_pg/test_session_topics_repo.py -v
.venv/bin/pytest tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py \
                 tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_backend_split_guard.py -v
```

Expected: all PASS.

- [ ] **Step 8: Commit**

```bash
git add src/repositories/ tests/db_pg/test_session_topics_repo.py
git commit -m "feat(session-analysis): clustering repositories, PG-only in the factory"
```

---

### Task 6: Configuration resolution

**Files:**
- Modify: `app/instance_config.py`
- Modify: `config/instance.yaml.example`
- Test: `tests/test_session_analysis_clustering_config.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `get_session_analysis_clustering_config() -> Optional[dict]` returning, when enabled, a dict with keys `target_topic_size`, `min_topic_size`, `min_conversations`, `max_topics`, `refit_interval_days`, `refit_drift_threshold`, `random_seed`, `max_embed_per_run`. Returns `None` when `session_analysis.enabled` is false OR `session_analysis.clustering.enabled` is false.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_session_analysis_clustering_config.py
import pytest

from app.instance_config import get_session_analysis_clustering_config


def test_returns_none_when_session_analysis_is_off(monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "false")
    assert get_session_analysis_clustering_config() is None


def test_returns_none_when_clustering_is_off_even_if_facets_are_on(monkeypatch):
    """Clustering needs a different image variant, so an operator running
    facets on the default image must be able to leave it off without that
    reading as a misconfiguration."""
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "false")
    assert get_session_analysis_clustering_config() is None


def test_defaults_when_enabled(monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")

    cfg = get_session_analysis_clustering_config()

    assert cfg == {
        "target_topic_size": 200,
        "min_topic_size": 5,
        "min_conversations": 100,
        "max_topics": 500,
        "refit_interval_days": 7,
        "refit_drift_threshold": 0.20,
        "random_seed": 42,
        "max_embed_per_run": 2000,
    }


@pytest.mark.parametrize(
    "key,raw,expected",
    [
        ("target_topic_size", 5, 20),          # below floor -> clamped up
        ("target_topic_size", 99999, 5000),    # above ceiling -> clamped down
        ("min_topic_size", 1, 2),
        ("max_topics", 1, 2),
        ("refit_interval_days", 0, 1),
        ("max_embed_per_run", 0, 1),
        ("target_topic_size", "not a number", 200),  # garbage -> default
    ],
)
def test_values_are_clamped_or_defaulted_never_raised(monkeypatch, key, raw, expected):
    """Read on a scheduler tick: a typo must degrade the feature, not take
    the tick down."""
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda section, k, default=None: raw if k == key else default,
    )

    assert get_session_analysis_clustering_config()[key] == expected


def test_drift_threshold_is_clamped_as_a_fraction(monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda section, k, default=None: 5.0 if k == "refit_drift_threshold" else default,
    )
    assert get_session_analysis_clustering_config()["refit_drift_threshold"] == 1.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_session_analysis_clustering_config.py -v`
Expected: FAIL with `ImportError: cannot import name 'get_session_analysis_clustering_config'`

Read `get_session_analysis_config` (`app/instance_config.py`, around line 2569) first and mirror its structure, its `feature_enabled` usage and its `_clamped_int` helper exactly — including reading nested values via whatever accessor that function uses for a sub-block. If no nested accessor exists, add the smallest one that works and note it in the commit message.

- [ ] **Step 3: Write the implementation**

```python
# app/instance_config.py — beside SESSION_ANALYSIS_BOUNDS

#: (default, lo, hi) per clustering knob. Mirrors SESSION_ANALYSIS_BOUNDS
#: above; the commented block in config/instance.yaml.example documents the
#: same numbers.
SESSION_ANALYSIS_CLUSTERING_BOUNDS: dict[str, tuple[int, int, int]] = {
    "target_topic_size": (200, 20, 5000),
    "min_topic_size": (5, 2, 100),
    "min_conversations": (100, 10, 100_000),
    "max_topics": (500, 2, 2000),
    "refit_interval_days": (7, 1, 365),
    "random_seed": (42, 0, 2**31 - 1),
    "max_embed_per_run": (2000, 1, 50_000),
}

_DRIFT_THRESHOLD_DEFAULT = 0.20
_DRIFT_THRESHOLD_LO = 0.01
_DRIFT_THRESHOLD_HI = 1.0


def get_session_analysis_clustering_config() -> Optional[dict]:
    """Resolved ``session_analysis.clustering`` block, or ``None`` when off.

    Returns ``None`` — not a dict carrying ``enabled: False`` — so every
    caller guards with one ``if cfg is None: return``, matching
    :func:`get_session_analysis_config`.

    Two gates, not one: clustering additionally requires the ``embeddings``
    extra (a different image variant), so an instance running facets on the
    default image must be able to leave clustering off deliberately rather
    than have it read as a misconfiguration.

    Malformed values are clamped or defaulted, never raised: this is read on a
    scheduler tick.
    """
    if get_session_analysis_config() is None:
        return None
    # NOTE the varargs key path. `feature_enabled(*keys)` and `get_value(*keys)`
    # traverse nested dicts one key per argument — a dotted "clustering.enabled"
    # is looked up as a LITERAL key, silently misses, and returns the default.
    if not feature_enabled(
        "session_analysis",
        "clustering",
        "enabled",
        env_var="AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED",
        default=False,
    ):
        return None

    resolved: dict = {}
    for key, (default, lo, hi) in SESSION_ANALYSIS_CLUSTERING_BOUNDS.items():
        resolved[key] = _clamped_int(
            get_value("session_analysis", "clustering", key, default=default),
            default=default,
            lo=lo,
            hi=hi,
        )

    raw_drift = get_value(
        "session_analysis", "clustering", "refit_drift_threshold", default=_DRIFT_THRESHOLD_DEFAULT
    )
    try:
        drift = float(raw_drift)
    except (TypeError, ValueError):
        drift = _DRIFT_THRESHOLD_DEFAULT
    resolved["refit_drift_threshold"] = max(_DRIFT_THRESHOLD_LO, min(_DRIFT_THRESHOLD_HI, drift))

    return resolved
```

**Do NOT use a dotted key path.** `get_value(*keys)` and `feature_enabled(*keys)`
(`app/instance_config.py:478` and `:514`) traverse nested dicts one key per
positional argument. A dotted `"clustering.enabled"` is treated as a literal
key, misses, and returns the default — which for `feature_enabled` means
`False`, so `clustering.enabled: true` in `instance.yaml` would never enable
the feature. This is verified behavior, not a guess.

That failure is silent under the tests below, because they set environment
variables and `env_var` takes precedence over `get_value`. So this task MUST
also include a test that drives the YAML path with no env var set:

```python
def test_yaml_path_enables_without_any_env_var(monkeypatch):
    """Pins the nested-key traversal. A dotted key path would make this fail
    while every env-var-driven test above still passed."""
    import app.instance_config as ic

    monkeypatch.delenv("AGNES_SESSION_ANALYSIS_ENABLED", raising=False)
    monkeypatch.delenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", raising=False)
    monkeypatch.setattr(
        ic,
        "load_instance_config",
        lambda: {
            "session_analysis": {
                "enabled": True,
                "clustering": {"enabled": True, "target_topic_size": 999},
            }
        },
    )

    cfg = ic.get_session_analysis_clustering_config()

    assert cfg is not None, "clustering.enabled: true in YAML must enable the feature"
    assert cfg["target_topic_size"] == 999, "nested YAML values must be read, not defaulted"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_session_analysis_clustering_config.py -v`
Expected: PASS (11 tests)

- [ ] **Step 5: Document the block in the example config**

In `config/instance.yaml.example`, inside the existing commented `session_analysis:` block, append:

```yaml
#   clustering:               # leaf topics over facet embeddings (increment 2)
#     enabled: false          # REQUIRES the agnes[embeddings] extra (the -rich
#                             # image): bge-small + scikit-learn. On an image
#                             # without it the feature reports exactly that and
#                             # the page shows an empty state.
#     target_topic_size: 200  # k = clamp(round(n / this), 2, max_topics)
#     min_topic_size: 5       # smaller clusters collapse into a Miscellaneous bucket
#     min_conversations: 100  # below this, no fit runs at all
#     max_topics: 500
#     refit_interval_days: 7
#     refit_drift_threshold: 0.20   # refit once this fraction of the corpus was
#                                   # placed by nearest-centroid rather than fitted
#     random_seed: 42         # same embeddings + seed + k => same topics
#     max_embed_per_run: 2000 # per assign tick
```

- [ ] **Step 6: Commit**

```bash
git add app/instance_config.py config/instance.yaml.example tests/test_session_analysis_clustering_config.py
git commit -m "feat(session-analysis): clustering config block, clamped not raised"
```

---

### Task 7: The assign and fit job handlers

**Files:**
- Create: `app/worker/kinds_session_topics.py`
- Test: `tests/test_session_topics_worker.py`

**Interfaces:**
- Consumes: `compose_facet_text`, `text_sha256`, `EMBEDDING_VERSION` (Task 1); `choose_k`, `collapse_small_topics`, `summarize_topics` (Task 2); `kmeans_fit`, `nearest_centroid`, `clustering_available` (Task 3); both repos (Task 5); `get_session_analysis_clustering_config` (Task 6).
- Produces: `run_assign(payload: dict) -> dict`, `run_fit(payload: dict) -> dict`, `FIT_IDEMPOTENCY_KEY: str`, `EmbedderDegraded(RuntimeError)`, `degradation_state() -> dict | None` (IN-PROCESS only), `last_degradation_from_jobs() -> dict | None` (the CROSS-PROCESS channel — this is what Task 9 consumes).

Both handlers return a result dict with at least `{"status": "ok" | "skipped" | "failed", "reason": str | None}`, matching how `app/worker/kinds_session_facets.py` shapes its results — read that file's handler return shape and mirror it.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_session_topics_worker.py
"""The three review-driven cases plus the ordinary happy path.

Everything here runs against fakes: a fake embedder, and the real repos on the
test Postgres. No torch, no sklearn model download.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.worker import kinds_session_topics as worker

NOW = datetime(2026, 9, 16, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def clustering_on(monkeypatch):
    monkeypatch.setattr(
        worker,
        "get_session_analysis_clustering_config",
        lambda: {
            "target_topic_size": 2,
            "min_topic_size": 1,
            "min_conversations": 2,
            "max_topics": 500,
            "refit_interval_days": 7,
            "refit_drift_threshold": 0.20,
            "random_seed": 42,
            "max_embed_per_run": 2000,
        },
    )


@pytest.fixture
def fake_embedder(monkeypatch):
    """Deterministic 2-dim 'embeddings' derived from the text itself."""
    calls = []

    def _embed(texts):
        calls.append(list(texts))
        return [[float(len(t) % 7), float(sum(map(ord, t)) % 11)] for t in texts]

    monkeypatch.setattr(worker, "embed_texts", _embed)
    monkeypatch.setattr(worker, "embedding_available", lambda: True)
    monkeypatch.setattr(worker, "clustering_available", lambda: True)
    return calls


def test_skips_cleanly_when_clustering_is_off(monkeypatch, pg_app):
    monkeypatch.setattr(worker, "get_session_analysis_clustering_config", lambda: None)
    assert worker.run_assign({})["status"] == "skipped"
    assert worker.run_fit({})["status"] == "skipped"


def test_skips_cleanly_without_the_embeddings_extra(monkeypatch, pg_app, clustering_on):
    monkeypatch.setattr(worker, "embedding_available", lambda: False)
    result = worker.run_assign({})
    assert result["status"] == "skipped"
    assert "embeddings" in result["reason"]


def test_assign_embeds_only_new_or_changed_facets(pg_app, clustering_on, fake_embedder, seed_facets):
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])

    worker.run_assign({})
    assert len(fake_embedder[0]) == 2

    fake_embedder.clear()
    worker.run_assign({})
    assert fake_embedder == [], "unchanged facets must be a cache hit"


def test_embedding_version_bump_re_embeds_unchanged_text(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """The silent-failure case a two-clause predicate would miss.

    text_sha256 is computed from the composed text alone, so it does NOT move
    when only EMBEDDING_VERSION does. Without the version clause these rows
    would stay embedded under the old model forever and the next fit would
    blend two vector spaces.
    """
    seed_facets([("chat", "t1", "alpha")])
    worker.run_assign({})
    fake_embedder.clear()

    monkeypatch.setattr(worker, "EMBEDDING_VERSION", 2)
    worker.run_assign({})

    assert fake_embedder and fake_embedder[0] == ["alpha"]


def test_fit_is_enqueued_once_under_a_fixed_idempotency_key(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    enqueued = []
    monkeypatch.setattr(
        worker, "_enqueue_fit", lambda reason: enqueued.append((reason, worker.FIT_IDEMPOTENCY_KEY))
    )
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])

    worker.run_assign({})

    assert enqueued == [("no_active_run", "session-topics-fit")]


def test_fit_produces_topics_with_medoid_provisional_names(
    pg_app, clustering_on, fake_embedder, seed_facets
):
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])
    worker.run_assign({})

    result = worker.run_fit({})
    assert result["status"] == "ok"

    from src.repositories import session_topics_repo

    run = session_topics_repo().active_run()
    assert run["status"] == "active"
    topics = session_topics_repo().topics_for(run["id"])
    assert topics
    assert all(t["provisional_name"] for t in topics if not t["is_misc"])


def test_fit_refuses_below_min_conversations(monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets):
    # Capture the current config BEFORE patching — a lambda that calls the
    # name it is replacing recurses forever.
    base = worker.get_session_analysis_clustering_config()
    monkeypatch.setattr(
        worker, "get_session_analysis_clustering_config", lambda: {**base, "min_conversations": 500}
    )
    seed_facets([("chat", "t1", "alpha")])
    worker.run_assign({})

    result = worker.run_fit({})
    assert result["status"] == "skipped"
    assert "not enough" in result["reason"].lower()


def test_a_failed_fit_leaves_the_previous_active_run_intact(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})
    worker.run_fit({})

    from src.repositories import session_topics_repo

    first = session_topics_repo().active_run()["id"]

    def _boom(*args, **kwargs):
        raise RuntimeError("kmeans exploded")

    monkeypatch.setattr(worker, "kmeans_fit", _boom)
    result = worker.run_fit({})

    assert result["status"] == "failed"
    assert session_topics_repo().active_run()["id"] == first


def test_an_encode_failure_records_a_distinguishable_degradation_signal(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """embed_texts returns None (never raises) when it degrades. The page runs
    in the api process and cannot see the worker's cached model, so a
    persisted signal is the ONLY channel — and it must not be conflated with
    'the extra is not installed'."""
    seed_facets([("chat", "t1", "alpha")])
    monkeypatch.setattr(worker, "embed_texts", lambda texts: None)

    result = worker.run_assign({})

    assert result["status"] == "failed"
    state = worker.degradation_state()
    assert state is not None
    assert state["reason"] == "embedder_degraded"


def test_fit_still_runs_on_a_process_whose_embedder_degraded(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """A dividend of the tier separation: the fit reads stored vectors and
    never calls embed_texts, so it completes over a corpus that has merely
    stopped growing."""
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})

    monkeypatch.setattr(worker, "embed_texts", lambda texts: None)
    assert worker.run_fit({})["status"] == "ok"
```

Add a `seed_facets` fixture in this file that inserts `session_facets` rows via `session_facets_repo().upsert(...)` — reuse the `_facet` helper shape from Task 5's test file rather than inventing a second one.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_session_topics_worker.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.worker.kinds_session_topics'`

- [ ] **Step 3: Write the implementation**

```python
# app/worker/kinds_session_topics.py
"""Assign and fit handlers for session-analysis clustering (design 2026-09-16).

Two handlers, one module, because they share every gate, every config read and
the same three-tier reasoning — splitting them would duplicate all of it.

Neither handler raises out to the runtime for an expected condition: the
feature being off, the extra being absent, or the corpus being too small are
all ``"skipped"`` results, matching ``app/worker/kinds_session_facets.py``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.instance_config import get_session_analysis_clustering_config
from src.ingest.embeddings import embed_texts, embedding_available, embedding_model_name
from src.repositories import (
    RequiresPostgresBackend,
    session_facet_embeddings_repo,
    session_facets_repo,
    session_topics_repo,
)
from src.session_analysis.facet_text import EMBEDDING_VERSION, compose_facet_text, text_sha256
from src.session_analysis.fit import clustering_available, kmeans_fit, nearest_centroid
from src.session_analysis.topics import choose_k, collapse_small_topics, summarize_topics

logger = logging.getLogger(__name__)

#: FIXED, and shared with POST /api/admin/session-analysis/topics/refit.
#: The jobs table's partial unique index covers status IN ('queued','running'),
#: so one key means two overlapping assign ticks — or an operator clicking
#: "refit" during an automatic fit — cannot spawn two concurrent KMeans runs.
FIT_IDEMPOTENCY_KEY = "session-topics-fit"

#: Process-local record of an embedder that degraded at runtime. src/ingest/
#: embeddings.py flips its cached model to False permanently on ANY encode
#: failure, so this state is sticky until restart — which is exactly what the
#: page needs to say, and cannot discover for itself: it renders in the api
#: process and has no view of this worker's cached model.
_DEGRADATION: dict[str, Any] | None = None


def degradation_state() -> dict[str, Any] | None:
    return _DEGRADATION


def _record_degradation(reason: str, detail: str) -> None:
    global _DEGRADATION
    _DEGRADATION = {
        "reason": reason,
        "detail": detail[:500],
        "since": datetime.now(timezone.utc).isoformat(),
    }


def _skip(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason}


def _gate() -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(config, skip_result) — exactly one is non-None."""
    cfg = get_session_analysis_clustering_config()
    if cfg is None:
        return None, _skip("session-analysis clustering is not enabled")
    if not embedding_available() or not clustering_available():
        return None, _skip(
            "clustering requires the agnes[embeddings] extra (bge-small + scikit-learn)"
        )
    return cfg, None


def run_assign(payload: dict[str, Any]) -> dict[str, Any]:
    """Embed new/changed facet text, assign it, and decide whether to refit."""
    cfg, skip = _gate()
    if skip is not None:
        return skip

    try:
        facets = session_facets_repo()
        embeddings = session_facet_embeddings_repo()
        topics = session_topics_repo()
    except RequiresPostgresBackend as exc:
        return _skip(f"requires the Postgres app-state backend ({exc})")

    embedded = _embed_pending(facets, embeddings, cfg)
    if embedded is None:
        return {"status": "failed", "reason": "embedder_degraded"}

    run = topics.active_run()
    refit_reason = _refit_reason(run, topics, cfg)
    assigned = 0
    if run is not None and refit_reason is None:
        assigned = _assign_pending(topics, run)

    if refit_reason is not None:
        _enqueue_fit(refit_reason)

    return {
        "status": "ok",
        "reason": None,
        "embedded": embedded,
        "assigned": assigned,
        "refit_enqueued": refit_reason,
    }


def _embed_pending(facets, embeddings, cfg) -> int | None:
    """Embed every facet row that is missing, text-changed, or version-stale.

    THREE clauses, all load-bearing. Dropping the version clause is the silent
    failure: ``text_sha256`` does not move when only ``EMBEDDING_VERSION``
    does, so those rows would stay embedded under the old model and the next
    fit would blend two vector spaces in one run — valid floats, incomparable
    semantics, no error.
    """
    states = embeddings.get_states()
    pending: list[tuple[tuple[str, str], str, str]] = []

    for row in facets.iter_text_facets():
        key = (row["source"], row["thread_id"])
        text = compose_facet_text(row.get("task_label"), row.get("task_summary"))
        if text is None:
            continue  # extraction produced nothing to cluster on
        sha = text_sha256(text)
        stored = states.get(key)
        if stored is not None and stored == (sha, EMBEDDING_VERSION):
            continue
        pending.append((key, text, sha))
        if len(pending) >= cfg["max_embed_per_run"]:
            break

    if not pending:
        return 0

    vectors = embed_texts([text for _, text, _ in pending])
    if vectors is None:
        _record_degradation("embedder_degraded", "embed_texts returned None")
        logger.warning("session-topics: embedder degraded on this worker; restart to recover")
        return None

    now = datetime.now(timezone.utc)
    embeddings.upsert_many(
        [
            {
                "source": key[0],
                "thread_id": key[1],
                "text_sha256": sha,
                "embedding_version": EMBEDDING_VERSION,
                "embedding": vector,
                "embedded_at": now,
            }
            for (key, _, sha), vector in zip(pending, vectors)
        ]
    )
    return len(pending)


def _assign_pending(topics, run) -> int:
    """Place every row whose embedding is newer than its assignment."""
    existing = topics.topics_for(run["id"])
    centroids = [t["centroid"] for t in existing]
    topic_ids = [t["topic_id"] for t in existing]
    if not centroids:
        return 0

    pending = topics.rows_needing_assignment(run["id"], EMBEDDING_VERSION)
    if not pending:
        return 0

    now = datetime.now(timezone.utc)
    rows = []
    for row in pending:
        index, distance = nearest_centroid(row["embedding"], centroids)
        rows.append(
            {
                "source": row["source"],
                "thread_id": row["thread_id"],
                "topic_id": topic_ids[index],
                "distance": distance,
                "assigned_by": "nearest_centroid",
                "assigned_at": now,
            }
        )
    return topics.assign_many(run["id"], rows)


def _refit_reason(run, topics, cfg) -> str | None:
    """Why a refit is due, or None. Order matters: cheapest, hardest first."""
    if run is None:
        return "no_active_run"
    if run.get("embedding_version") != EMBEDDING_VERSION:
        # The stored centroids are points in the OLD vector space. Assigning
        # against them is meaningless, not merely imprecise.
        return "embedding_version_changed"
    completed = run.get("completed_at")
    if completed is not None:
        age = datetime.now(timezone.utc) - completed
        if age > timedelta(days=cfg["refit_interval_days"]):
            return "run_is_stale"
    drift = topics.drift_for(run["id"])
    if drift["total"] and drift["incremental"] / drift["total"] > cfg["refit_drift_threshold"]:
        return "drift_threshold_exceeded"
    return None


def _enqueue_fit(reason: str) -> None:
    """Best-effort enqueue under the FIXED key; log and swallow on failure.

    Mirrors ``_maybe_enqueue_distribution_mirror`` in ``app/worker/kinds.py``.
    """
    try:
        from src.repositories import jobs_repo

        jobs_repo().enqueue(
            "session-topics-fit", {"reason": reason}, idempotency_key=FIT_IDEMPOTENCY_KEY
        )
    except Exception as exc:  # noqa: BLE001 - never fail the assign tick over this
        logger.warning("session-topics: could not enqueue fit (%s): %s", reason, exc)


def run_fit(payload: dict[str, Any]) -> dict[str, Any]:
    """One whole-corpus KMeans fit, landing as a new active run."""
    cfg, skip = _gate()
    if skip is not None:
        return skip

    try:
        embeddings = session_facet_embeddings_repo()
        topics = session_topics_repo()
    except RequiresPostgresBackend as exc:
        return _skip(f"requires the Postgres app-state backend ({exc})")

    rows = embeddings.load_for_version(EMBEDDING_VERSION)
    if len(rows) < cfg["min_conversations"]:
        return _skip(
            f"not enough analysed conversations to cluster "
            f"({len(rows)} < {cfg['min_conversations']})"
        )

    run_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    topics.start_run(
        run_id,
        created_at=now,
        random_seed=cfg["random_seed"],
        n_init=3,
        embedding_model=embedding_model_name(),
        embedding_version=EMBEDDING_VERSION,
    )

    try:
        keys = [(r["source"], r["thread_id"]) for r in rows]
        vectors = [r["embedding"] for r in rows]
        k = choose_k(
            len(vectors),
            target_topic_size=cfg["target_topic_size"],
            max_topics=cfg["max_topics"],
        )
        result = kmeans_fit(vectors, k, seed=cfg["random_seed"], n_init=3)
        topic_ids = collapse_small_topics(result.labels, min_topic_size=cfg["min_topic_size"])
        summaries = summarize_topics(topic_ids, result.distances, keys)

        labels_by_key = dict(zip(keys, zip(topic_ids, result.distances)))
        centroid_by_topic = _centroids_for(topic_ids, vectors)
        provisional = _provisional_names(summaries)

        topic_rows = [
            {
                "topic_id": s.topic_id,
                "size": s.size,
                "centroid": centroid_by_topic[s.topic_id],
                "mean_distance": s.mean_distance,
                "medoid_source": s.medoid_key[0],
                "medoid_thread_id": s.medoid_key[1],
                "provisional_name": provisional[s.topic_id],
                "is_misc": s.is_misc,
            }
            for s in summaries
        ]
        assignment_rows = [
            {
                "source": key[0],
                "thread_id": key[1],
                "topic_id": topic_id,
                "distance": distance,
                "assigned_by": "fit",
                "assigned_at": now,
            }
            for key, (topic_id, distance) in labels_by_key.items()
        ]
        mean_distance = sum(result.distances) / len(result.distances)

        # Status flips LAST, immediately before the job completes: completing
        # the job first would release the idempotency key while the domain
        # still reads "no active run", so the next assign tick would enqueue a
        # second fit.
        topics.complete_run(
            run_id,
            topics=topic_rows,
            assignments=assignment_rows,
            k=k,
            n_conversations=len(vectors),
            mean_distance=mean_distance,
            completed_at=datetime.now(timezone.utc),
        )
    except Exception as exc:  # noqa: BLE001 - a failed fit must not touch the live run
        logger.exception("session-topics: fit %s failed", run_id)
        topics.fail_run(run_id, error=str(exc), completed_at=datetime.now(timezone.utc))
        return {"status": "failed", "reason": str(exc), "run_id": run_id}

    return {"status": "ok", "reason": None, "run_id": run_id, "k": k, "n": len(vectors)}


def _centroids_for(topic_ids, vectors) -> dict[int, list[float]]:
    """Centroid per POST-COLLAPSE topic id.

    A survivor topic keeps its KMeans centroid. The miscellaneous bucket has
    none of its own — it is the union of several slivers — so it gets the mean
    of its members, which is what nearest-centroid assignment needs in order
    to treat it like any other topic.
    """
    import numpy as np

    by_topic: dict[int, list[int]] = {}
    for index, topic_id in enumerate(topic_ids):
        by_topic.setdefault(topic_id, []).append(index)

    matrix = np.asarray(vectors, dtype=np.float32)
    centroids: dict[int, list[float]] = {}
    for topic_id, indexes in by_topic.items():
        centroids[topic_id] = [float(x) for x in matrix[indexes].mean(axis=0)]
    return centroids


def _provisional_names(summaries) -> dict[int, str | None]:
    """The medoid conversation's task_label, per topic.

    Zero LLM cost, and enough to make a topic actionable before the naming
    increment: "Debug a failing snapshot fetch (+212 similar)" reads as a
    finding where "Cluster 47 (213)" does not.
    """
    from src.repositories import session_facets_repo

    facets = session_facets_repo()
    names: dict[int, str | None] = {}
    for s in summaries:
        if s.is_misc:
            names[s.topic_id] = "Miscellaneous"
            continue
        row = facets.get(s.medoid_key[0], s.medoid_key[1])
        names[s.topic_id] = (row or {}).get("task_label")
    return names
```

- [ ] **Step 4: Add a public model-name accessor**

`src/ingest/embeddings.py` exposes the model name only as the private
`_MODEL_NAME`, and the run row needs to record which model produced its
vectors. Add beside `embedding_capability()`:

```python
def embedding_model_name() -> str:
    """The configured model id, without loading anything.

    Recorded on every topic run so a later reader can tell which model's
    vector space that run's centroids live in.
    """
    return _MODEL_NAME
```

- [ ] **Step 5: Add the two repository methods this handler needs**

`_embed_pending` calls `facets.iter_text_facets()` and `_provisional_names` calls `facets.get(source, thread_id)`. Check `src/repositories/session_facets_pg.py` for equivalents first — `list_facets` may already cover the read. If neither exists, add them there (and to the contract test from Task 5's sibling file):

```python
    def iter_text_facets(self):
        """(source, thread_id, task_label, task_summary) for every analysed row.

        Only the fields that compose the embedded text, so the clustering path
        never pulls the wide row it does not need.
        """
        stmt = select(
            SessionFacet.source,
            SessionFacet.thread_id,
            SessionFacet.task_label,
            SessionFacet.task_summary,
        ).order_by(SessionFacet.source, SessionFacet.thread_id)
        with self._engine.connect() as conn:
            for r in conn.execute(stmt):
                yield {"source": r[0], "thread_id": r[1], "task_label": r[2], "task_summary": r[3]}

    def get(self, source: str, thread_id: str) -> dict | None:
        stmt = select(SessionFacet).where(
            (SessionFacet.source == source) & (SessionFacet.thread_id == thread_id)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None
```

- [ ] **Step 6: Run the tests**

Run: `.venv/bin/pytest tests/test_session_topics_worker.py -v`
Expected: PASS (10 tests). The three that matter most are `test_embedding_version_bump_re_embeds_unchanged_text`, `test_a_failed_fit_leaves_the_previous_active_run_intact`, and `test_an_encode_failure_records_a_distinguishable_degradation_signal` — if any of those pass trivially (e.g. because the code path was never reached), fix the test before moving on.

- [ ] **Step 7: Commit**

```bash
git add app/worker/kinds_session_topics.py src/repositories/session_facets_pg.py \
        src/ingest/embeddings.py tests/test_session_topics_worker.py
git commit -m "feat(session-analysis): assign + fit handlers with three-tier caching"
```

---

### Task 8: Job kinds and the scheduler row

**Files:**
- Modify: `app/worker/kinds.py` (register both kinds)
- Modify: `services/scheduler/__main__.py` (`_session_topics_schedule`, interval constant)
- Test: `tests/test_session_topics_scheduling.py`

**Interfaces:**
- Consumes: `run_assign`, `run_fit` (Task 7); `get_session_analysis_clustering_config` (Task 6).
- Produces: registered job kinds `"session-topics-assign"` (LIGHT) and `"session-topics-fit"` (LIGHT); scheduler row `session-topics-assign` on `SCHEDULER_SESSION_TOPICS_INTERVAL` (default 3600).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_session_topics_scheduling.py
import pytest

from app.worker.registry import JOB_KINDS, LIGHT_LANE


def test_both_kinds_are_registered_on_the_light_lane():
    """NOT the extraction lane.

    app/worker/runtime.py's _DEFAULT_LANES is (heavy, light) — a process polls
    'extraction' only when AGNES_WORKER_LANES names it, which in practice
    means one profile-gated compose service. A fit enqueued there would sit
    'queued' forever on every default deployment.
    """
    from app.worker.kinds import register_all_kinds

    register_all_kinds()
    for name in ("session-topics-assign", "session-topics-fit"):
        assert name in JOB_KINDS, f"{name} is not registered"
        assert JOB_KINDS[name].lane == LIGHT_LANE


def test_the_default_lanes_do_not_include_extraction():
    """Pins the premise the lane choice rests on, so a future change to
    _DEFAULT_LANES surfaces here rather than as silently queued jobs."""
    from app.worker.runtime import _DEFAULT_LANES

    from app.worker.registry import EXTRACTION_LANE

    assert EXTRACTION_LANE not in _DEFAULT_LANES


def test_fit_does_not_auto_retry():
    """A failed fit needs no retry: the next assign tick re-enqueues it
    because there is still no valid active run, and the previous active run
    is untouched meanwhile."""
    from app.worker.kinds import register_all_kinds

    register_all_kinds()
    assert JOB_KINDS["session-topics-fit"].retry_in_seconds is None


def test_no_scheduler_row_when_clustering_is_off(monkeypatch):
    import services.scheduler.__main__ as sched

    monkeypatch.setattr(sched, "get_session_analysis_clustering_config", lambda: None)
    assert sched._session_topics_schedule() is None


def test_one_scheduler_row_when_clustering_is_on(monkeypatch):
    import services.scheduler.__main__ as sched

    monkeypatch.setattr(sched, "get_session_analysis_clustering_config", lambda: {"x": 1})
    row = sched._session_topics_schedule()

    assert row is not None
    assert row["idempotency_key"] == "session-topics-assign"
```

Read `_session_facets_schedule` in `services/scheduler/__main__.py` first and match the exact dict shape it returns — the assertions above assume an `idempotency_key` key because every existing row uses a fixed one; adjust to the real shape if it differs.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_session_topics_scheduling.py -v`
Expected: FAIL — the kinds are not registered and `_session_topics_schedule` does not exist.

- [ ] **Step 3: Register the job kinds**

In `app/worker/kinds.py`, beside the existing `session-facets` registration:

```python
    # Session-analysis clustering (design 2026-09-16). Registered
    # UNCONDITIONALLY, same no-op posture as session-facets above — both
    # handlers return a "skipped" result when the feature is off, the
    # embeddings extra is absent, or the instance is DuckDB-backed.
    #
    # LIGHT, not EXTRACTION: app/worker/runtime.py's _DEFAULT_LANES is
    # (heavy, light), so a job on the extraction lane is only polled by the
    # profile-gated extraction-worker service — and no published image is
    # both extraction-capable and embeddings-capable. The fit is also not the
    # expensive step: MiniBatchKMeans over 25k x 384 is seconds, while the
    # minutes belong to embedding, which lives in the assign job and is
    # already bounded per tick by max_embed_per_run.
    from app.worker.kinds_session_topics import run_assign as _run_topics_assign
    from app.worker.kinds_session_topics import run_fit as _run_topics_fit

    register_kind(
        JobKind(
            name="session-topics-assign",
            handler=_run_topics_assign,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="session-topics-fit",
            handler=_run_topics_fit,
            lane=LIGHT_LANE,
            # Sized to the heartbeat, never to expected duration — see the
            # "Lease/retry tuning" note above.
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            # Deliberately no auto-retry: the next assign tick re-enqueues a
            # fit because there is still no valid active run, and the previous
            # active run stays intact while an operator looks at the failure.
            retry_in_seconds=None,
        )
    )
```

Match the surrounding registration style exactly (import placement, argument order). If `JobKind` has no `retry_in_seconds=None` default semantics, read its dataclass definition and use whatever expresses "no auto-retry".

- [ ] **Step 4: Add the scheduler row**

In `services/scheduler/__main__.py`, beside `SCHEDULER_SESSION_FACETS_INTERVAL` (~line 179):

```python
SCHEDULER_SESSION_TOPICS_INTERVAL = _int_env("SCHEDULER_SESSION_TOPICS_INTERVAL", 3600)
```

and beside `_session_facets_schedule` (~line 451):

```python
def _session_topics_schedule():
    """One row for the assign job, or None when clustering is off.

    Only ONE row: the fit is job-chained from the assign tick rather than
    cron'd, so the refit trigger is measured state (no valid active run, a
    stale run, or drift over threshold) instead of a cadence guessed in
    advance. Mirrors distribution-mirror's event-chained shape.

    Omitting the row entirely when the feature is off — rather than emitting
    one whose handler no-ops — is the same discipline conversation-export and
    session-facets already follow.
    """
    if get_session_analysis_clustering_config() is None:
        return None
    return {
        "name": "session-topics-assign",
        "interval_seconds": SCHEDULER_SESSION_TOPICS_INTERVAL,
        "idempotency_key": "session-topics-assign",
        "kind": "session-topics-assign",
    }
```

Then wire it into `build_jobs()` exactly the way `_session_facets_schedule` is wired, and import `get_session_analysis_clustering_config` at the top alongside `get_session_analysis_config`.

- [ ] **Step 5: Run the tests**

```bash
.venv/bin/pytest tests/test_session_topics_scheduling.py -v
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add app/worker/kinds.py services/scheduler/__main__.py tests/test_session_topics_scheduling.py
git commit -m "feat(session-analysis): register clustering job kinds on the LIGHT lane"
```

---

### Task 9: API endpoints

**Files:**
- Modify: `app/api/admin_session_analysis.py`
- Modify: `src/audit_events.py` (CATALOG), `src/audit_posture.py` (three route postures)
- Modify: the parity sweep's `_PG_ONLY_ROUTE_EXEMPTIONS`
- Test: `tests/db_pg/test_session_topics_api.py` (NOT `tests/` — see Step 1)

**Interfaces:**
- Consumes: both repos (Task 5), `get_session_analysis_clustering_config` (Task 6), `FIT_IDEMPOTENCY_KEY` and **`last_degradation_from_jobs`** (Task 7). NOT `degradation_state` — that is a worker-process global and the API process always sees `None` through it.
- Produces:
  - `GET /api/admin/session-analysis/topics` → `{"available": bool, "reason": str | None, "run": {...} | None, "topics": [...], "drift": {...}, "pending_embeddings": int}`
  - `GET /api/admin/session-analysis/topics/{topic_id}` → `{"topic_id": int, "conversations": [...]}`
  - `POST /api/admin/session-analysis/topics/refit` → `{"status": "enqueued" | "skipped", "reason": str | None}`

- [ ] **Step 1: Write the failing test**

```python
# tests/db_pg/test_session_topics_api.py
"""Lives in tests/db_pg/ and uses seeded_app_both, NOT the plain seeded_app.

seeded_app (tests/conftest.py) seeds its users into DuckDB. This feature is
PG-only, so a test that flips the backend under that fixture gets 401 "User
not found" rather than the behaviour it meant to assert. seeded_app_both
(tests/db_pg/conftest.py:449) is parametrized on state_backend, seeds users
into whichever backend is active, and returns a dict — client, tokens, env,
plus a `backend` key — which is also what lets one test body assert the
DuckDB side degrades cleanly and the Postgres side works.

Never create_app() in a fixture: it costs ~430ms a test (CLAUDE.md ->
"Writing tests: never build the app per test")."""

import pytest


@pytest.fixture
def client(seeded_app_both):
    return seeded_app_both["client"]


@pytest.fixture
def tokens(seeded_app_both):
    return seeded_app_both


def test_duckdb_backend_degrades_cleanly_rather_than_500(seeded_app_both):
    """On DuckDB this PG-only feature must answer a readable empty state or a
    typed 501 — never an unhandled 500."""
    if seeded_app_both["backend"] != "duckdb":
        pytest.skip("DuckDB-side behaviour")
    r = seeded_app_both["client"].get(
        "/api/admin/session-analysis/topics",
        headers={"Authorization": f"Bearer {seeded_app_both['admin']}"},
    )
    assert r.status_code in (200, 501)
    if r.status_code == 501:
        assert r.json()["error"] == "requires_postgres_backend"
    else:
        assert r.json()["available"] is False


def test_topics_requires_admin(client, tokens):
    r = client.get("/api/admin/session-analysis/topics", headers={"Authorization": f"Bearer {tokens['analyst']}"})
    assert r.status_code in (401, 403)


def test_topics_reports_each_unavailable_reason_distinctly(client, tokens, monkeypatch):
    """Five gates, five messages. In particular a degraded embedder must NOT
    be reported as a missing extra: one is fixed by restarting a worker, the
    other by rebuilding an image."""
    import app.api.admin_session_analysis as api

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: None)
    body = client.get(
        "/api/admin/session-analysis/topics", headers={"Authorization": f"Bearer {tokens['admin']}"}
    ).json()
    assert body["available"] is False
    assert "not enabled" in body["reason"]

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "embedding_capability", lambda: False)
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    body = client.get(
        "/api/admin/session-analysis/topics", headers={"Authorization": f"Bearer {tokens['admin']}"}
    ).json()
    assert "embeddings" in body["reason"]

    monkeypatch.setattr(
        api,
        "last_degradation_from_jobs",
        lambda: {"reason": "embedder_degraded", "at": "2026-09-16T12:00:00+00:00"},
    )
    body = client.get(
        "/api/admin/session-analysis/topics", headers={"Authorization": f"Bearer {tokens['admin']}"}
    ).json()
    assert "restart" in body["reason"].lower()
    assert "agnes[embeddings]" not in body["reason"]


def test_topics_returns_an_empty_state_rather_than_an_error_with_no_run(client, tokens):
    r = client.get(
        "/api/admin/session-analysis/topics", headers={"Authorization": f"Bearer {tokens['admin']}"}
    )
    assert r.status_code == 200
    assert r.json()["topics"] == []


def test_refit_enqueues_under_the_shared_fixed_key(client, tokens, monkeypatch):
    import app.api.admin_session_analysis as api
    from app.worker.kinds_session_topics import FIT_IDEMPOTENCY_KEY

    seen = {}

    class _Jobs:
        def enqueue(self, kind, payload, idempotency_key=None):
            seen.update(kind=kind, key=idempotency_key)
            return "job-1"

    monkeypatch.setattr(api, "jobs_repo", lambda: _Jobs())
    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "embedding_capability", lambda: True)

    r = client.post(
        "/api/admin/session-analysis/topics/refit",
        headers={"Authorization": f"Bearer {tokens['admin']}"},
    )

    assert r.status_code == 200
    assert seen == {"kind": "session-topics-fit", "key": FIT_IDEMPOTENCY_KEY}
    assert FIT_IDEMPOTENCY_KEY == "session-topics-fit"


def test_refit_requires_admin(client, tokens):
    r = client.post(
        "/api/admin/session-analysis/topics/refit",
        headers={"Authorization": f"Bearer {tokens['analyst']}"},
    )
    assert r.status_code in (401, 403)


def test_all_three_routes_declare_an_audit_posture():
    from src.audit_posture import ROUTE_POSTURE

    for route in (
        "GET /api/admin/session-analysis/topics",
        "GET /api/admin/session-analysis/topics/{topic_id}",
        "POST /api/admin/session-analysis/topics/refit",
    ):
        assert route in ROUTE_POSTURE, f"{route} has no declared audit posture"


def test_the_refit_action_is_in_the_audit_catalog():
    from src.audit_events import CATALOG

    assert "session_topics_refit" in CATALOG
```

Read `src/audit_posture.py` for the real name and shape of its route mapping (the test above assumes `ROUTE_POSTURE`) and `tests/test_audit_route_posture.py` for the key format; match them rather than the guess above.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_session_topics_api.py -v`
Expected: FAIL with 404s on the three routes.

- [ ] **Step 3: Write the endpoints**

Append to `app/api/admin_session_analysis.py`, matching the existing router, dependency and response style in that file:

```python
from src.ingest.embeddings import embedding_capability


def _clustering_availability() -> tuple[dict | None, str | None]:
    """(config, unavailable_reason). Five gates, five distinct messages.

    Gate 5 exists because ``embedding_capability()`` returns False BOTH when
    the extra is absent and when a load/encode already failed — and because
    this endpoint runs in the api process, which has no view of a worker
    process's cached model at all. Only the persisted signal can tell the two
    apart, and telling them apart is the difference between "rebuild your
    image" and "restart your worker".
    """
    cfg = get_session_analysis_clustering_config()
    if get_session_analysis_config() is None:
        return None, "session analysis is not enabled"
    if cfg is None:
        return None, "session-analysis clustering is not enabled"
    # last_degradation_from_jobs(), NOT degradation_state(): the worker's
    # in-process global is invisible here. This reads the marker the assign
    # job persisted into jobs.error, which is the only channel that crosses
    # the process boundary.
    degraded = last_degradation_from_jobs()
    if degraded is not None:
        return None, (
            f"the embedding model degraded on a worker at {degraded['at']} — "
            "restart the worker to recover"
        )
    if not embedding_capability():
        return None, "clustering requires the agnes[embeddings] extra (the -rich image)"
    return cfg, None


@router.get("/api/admin/session-analysis/topics")
async def get_topics(_admin=Depends(require_admin)) -> dict:
    """Active run, its topics, drift, and the pending-embedding backlog."""
    cfg, reason = _clustering_availability()
    if reason is not None:
        return {
            "available": False,
            "reason": reason,
            "run": None,
            "topics": [],
            "drift": {"total": 0, "incremental": 0},
            "pending_embeddings": 0,
        }

    try:
        topics_repo = session_topics_repo()
        embeddings_repo = session_facet_embeddings_repo()
    except RequiresPostgresBackend:
        return {
            "available": False,
            "reason": "clustering requires the Postgres app-state backend",
            "run": None,
            "topics": [],
            "drift": {"total": 0, "incremental": 0},
            "pending_embeddings": 0,
        }

    run = topics_repo.active_run()
    return {
        "available": True,
        "reason": None,
        "run": run,
        "topics": topics_repo.topics_for(run["id"]) if run else [],
        "drift": topics_repo.drift_for(run["id"]) if run else {"total": 0, "incremental": 0},
        # Reported SEPARATELY from drift, never folded into it: drift is
        # computed over rows that have an assignment, so a growing
        # never-embedded backlog is invisible to it.
        "pending_embeddings": embeddings_repo.pending_count(EMBEDDING_VERSION),
    }


@router.get("/api/admin/session-analysis/topics/{topic_id}")
async def get_topic_conversations(topic_id: int, limit: int = 50, _admin=Depends(require_admin)) -> dict:
    """Members of one topic, most representative (nearest centroid) first."""
    _cfg, reason = _clustering_availability()
    if reason is not None:
        return {"topic_id": topic_id, "conversations": [], "reason": reason}
    try:
        repo = session_topics_repo()
    except RequiresPostgresBackend:
        return {"topic_id": topic_id, "conversations": [], "reason": "requires Postgres"}

    run = repo.active_run()
    if run is None:
        return {"topic_id": topic_id, "conversations": [], "reason": "no active topic run"}
    return {
        "topic_id": topic_id,
        "conversations": repo.sample_conversations(run["id"], topic_id, min(max(limit, 1), 200)),
        "reason": None,
    }


@router.post("/api/admin/session-analysis/topics/refit")
async def refit_topics(request: Request, _admin=Depends(require_admin)) -> dict:
    """Enqueue a fit under the SAME fixed key the assign job uses.

    Sharing the key means clicking this during an automatic fit joins that
    run rather than racing a second KMeans over the same corpus — the jobs
    table's partial unique index covers status IN ('queued','running').
    """
    _cfg, reason = _clustering_availability()
    if reason is not None:
        return {"status": "skipped", "reason": reason}

    jobs_repo().enqueue(
        "session-topics-fit", {"reason": "admin_requested"}, idempotency_key=FIT_IDEMPOTENCY_KEY
    )
    log_safe(
        request,
        action="session_topics_refit",
        detail={"trigger": "admin"},
    )
    return {"status": "enqueued", "reason": None}
```

Adjust imports, the `log_safe` call signature and the `require_admin` dependency form to match what the rest of `app/api/admin_session_analysis.py` already does.

- [ ] **Step 4: Register the audit action and the route postures**

In `src/audit_events.py`, add to `CATALOG`:

```python
    "session_topics_refit": "Admin enqueued a session-analysis topic refit",
```

In `src/audit_posture.py`, declare all three routes — the POST as the cataloged action, the two GETs with whichever exempt reason from the closed vocabulary matches "admin read of aggregate telemetry" (copy the reason the existing `/api/admin/session-analysis/summary` route uses).

- [ ] **Step 5: Add the parity-sweep exemptions**

Both GETs are backed by PG-only repos, so the DuckDB side legitimately diverges. Add them to `_PG_ONLY_ROUTE_EXEMPTIONS` with a one-line reason each, exactly as increment 1 did for `/api/admin/session-analysis/*`:

```python
    "GET /api/admin/session-analysis/topics": "session_topics is PG-only (A3)",
    "POST /api/admin/session-analysis/topics/refit": "session_topics is PG-only (A3)",
```

`assert_pg_only_exemptions_fail_clean` must then prove the DuckDB side answers a typed `501` (`body["error"] == "requires_postgres_backend"`), not a raw 500 and not an unrelated 4xx. If these endpoints return a 200 empty-state on DuckDB instead of raising (as written above, they do), they do **not** belong in the exemption list at all — verify which behavior the sweep observes and only add the ones that genuinely diverge.

- [ ] **Step 6: Declare the three routes in the triple-surface guard**

New endpoints are classified by `tests/test_documentation_api_triple_surface.py`
(REST x CLI x MCP coverage). Increment 1's endpoints each carry an entry with a
written reason — see `/api/admin/session-analysis/summary` around line 889 of
that file — and these three belong in the same dict for the same reason: admin
console reads plus one admin action, with no analyst-facing surface by design.

```python
    "/api/admin/session-analysis/topics": (
        "admin-console read behind /admin/session-analysis: the topic mix for "
        "the active clustering run, same posture as "
        "/api/admin/session-analysis/summary above"
    ),
    "/api/admin/session-analysis/topics/{topic_id}": (
        "admin-console read behind /admin/session-analysis: per-topic "
        "drill-through, same posture as /api/admin/session-analysis/facets above"
    ),
    "/api/admin/session-analysis/topics/refit": (
        "admin-console action behind /admin/session-analysis: enqueues the "
        "clustering fit job, same posture as the backfill estimate above"
    ),
```

Also check `tests/test_api_docs_coverage.py` — if it requires an API-reference
entry per route, add one there too.

- [ ] **Step 7: Run the tests, INCLUDING the two guards a lane run skips**

```bash
.venv/bin/pytest tests/db_pg/test_session_topics_api.py -v
.venv/bin/pytest tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -v
.venv/bin/pytest tests/db_pg/ -k parity -v
.venv/bin/pytest tests/test_shared_app_contract.py -v
# BLOCKING in CI, but NOT selected by a plain --lane run. Run them here or
# they fail after the push instead of before it.
.venv/bin/pytest tests/test_documentation_api_triple_surface.py -v
.venv/bin/pytest tests/test_api_docs_coverage.py -v
```

Expected: all PASS.

- [ ] **Step 8: Commit**

```bash
git add app/api/admin_session_analysis.py src/audit_events.py src/audit_posture.py tests/
git commit -m "feat(session-analysis): topics API with five distinct availability states"
```

---

### Task 10: The Topics section on the admin page

**Files:**
- Modify: `app/web/templates/admin_session_analysis.html`
- Test: `tests/db_pg/test_session_topics_page.py`

**Interfaces:**
- Consumes: the three endpoints from Task 9.
- Produces: no Python API. A `<section id="topics">` on the existing page.

No new page and no nav change: the topic mix belongs beside the category mix it refines, and `tests/test_web_admin_nav.py` needs nothing because no new `require_admin`-gated template route appears.

- [ ] **Step 1: Write the failing test**

```python
# tests/db_pg/test_session_topics_page.py
"""seeded_app_both for the same reason as the API test — see its docstring."""

import pytest


@pytest.fixture
def client(seeded_app_both):
    return seeded_app_both["client"]


@pytest.fixture
def tokens(seeded_app_both):
    return seeded_app_both


def test_page_renders_a_topics_section(client, tokens):
    r = client.get("/admin/session-analysis", headers={"Authorization": f"Bearer {tokens['admin']}"})
    assert r.status_code == 200
    assert 'id="topics"' in r.text


def test_provisional_names_are_escaped_not_raw(client, tokens):
    """Provisional names are LLM-derived from untrusted transcripts and now
    render in HTML. Autoescape covers them; nothing may opt out with |safe."""
    from pathlib import Path

    template = Path("app/web/templates/admin_session_analysis.html").read_text()
    topics_block = template[template.index('id="topics"') :]
    assert "|safe" not in topics_block
    assert "innerHTML" not in topics_block


def test_no_new_nav_entry_is_required(client, tokens):
    """The section lives on an existing page, so nav reachability is unchanged."""
    from app.web.admin_nav import ADMIN_NAV

    hrefs = [item["href"] for section in ADMIN_NAV for item in section["items"]]
    assert "/admin/session-analysis" in hrefs
    assert not any(h.startswith("/admin/session-topics") for h in hrefs)
```

Adjust `ADMIN_NAV`'s real structure by reading `app/web/admin_nav.py` — the shape above is a guess and must be replaced with the actual one.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_session_topics_page.py -v`
Expected: FAIL — no `id="topics"` in the rendered page.

- [ ] **Step 3: Add the section**

In `app/web/templates/admin_session_analysis.html`, inside the existing `{% block content %}` (or `{% block page %}` — use whichever the file already has), append a section that:

1. Renders a run banner: fitted-at, `k`, `n_conversations`, drift as `incremental / total` with a percentage, and `pending_embeddings` as its own separate figure with a one-line label distinguishing it from drift ("conversations analysed but not yet embedded").
2. Renders a table of topics: provisional name, size, share of total, mean distance, and a link to the medoid conversation.
3. Renders the unavailable state by showing `reason` verbatim when `available` is false — all five reasons are already written to be read by a human.
4. Has a "Refit topics" button POSTing to `/api/admin/session-analysis/topics/refit`.
5. Expands a topic row into its drill-through via `GET /api/admin/session-analysis/topics/{topic_id}`.

Constraints (enforced by `tests/test_design_system_contract.py`):
- `ds.*` macros are auto-imported — do NOT add `{% import "_components.html" %}`.
- `--ds-*` tokens only. No raw `#hex`, no `var(--primary)`, no bare `:root{}`, no `.container:has()`.
- Page CSS goes in `{% block head_extra %}`, never inline in the body.
- Build DOM with `textContent` / `createElement`, never `innerHTML`, for any value coming from the API — provisional names and task labels are LLM output derived from untrusted transcripts.

- [ ] **Step 4: Run the tests**

```bash
.venv/bin/pytest tests/db_pg/test_session_topics_page.py tests/test_design_system_contract.py tests/test_web_admin_nav.py -v
```

Expected: all PASS.

- [ ] **Step 5: Verify it renders**

Follow `.claude/skills/verify-agnes-app/SKILL.md` to start the server without real auth or LLM credentials, open `/admin/session-analysis`, and confirm the Topics section shows its empty state with a readable reason (clustering will be off by default, which is exactly the state to check). Take a screenshot for the PR.

- [ ] **Step 6: Commit**

```bash
git add app/web/templates/admin_session_analysis.html tests/db_pg/test_session_topics_page.py
git commit -m "feat(session-analysis): topics section on the admin page"
```

---

### Task 11: Documentation and changelog

**Files:**
- Modify: `docs/session-analysis.md`
- Modify: `CLAUDE.md` (the session-analysis paragraph)
- Create: `changelog.d/session-analysis-clustering.md`

**Interfaces:** none.

- [ ] **Step 1: Write the changelog fragment**

```bash
cat > changelog.d/session-analysis-clustering.md <<'EOF'
### Added

- Session analysis can now discover leaf topics by clustering conversation
  facets. An hourly job embeds each conversation's distilled facet text with
  the self-hosted bge-small model and places it against the current topic
  run; a periodic KMeans fit redraws the topics when the run goes stale or
  drifts. Topics carry a provisional name taken from their most
  representative conversation, and appear on `/admin/session-analysis`.
  Off by default (`session_analysis.clustering.enabled`) and requires the
  `agnes[embeddings]` extra — the published `-rich` image — because the
  embedding model and scikit-learn both ship there.

### Internal

- `scikit-learn` is now declared in the `embeddings` extra. It was already
  present in `uv.lock` as a transitive dependency of `sentence-transformers`,
  so this adds a dependency edge rather than a package.
EOF
```

Verify the format against `changelog.d/README.md`. Do **not** write this bullet into `CHANGELOG.md` — `tests/test_changelog_integrity.py` rejects an inline bullet and names the fix.

- [ ] **Step 2: Document the feature**

Add a `## Clustering (leaf topics)` section to `docs/session-analysis.md` covering, in this order:

- What it does and the one invariant (cluster distilled facets, never raw transcripts).
- The `-rich` image requirement, stated as the first thing an operator needs to know.
- The three cache tiers as a table (facet / embedding / assignment), with each tier's key and what invalidates it — including that `assigned_at < embedded_at` is the assign selection, and why.
- The config table, mirroring the existing Configuration table's format, with every default and bound.
- Scheduling: one row (`session-topics-assign`), `SCHEDULER_SESSION_TOPICS_INTERVAL`, and the fit being job-chained under a fixed idempotency key rather than cron'd.
- How `k` is chosen and why there is no silhouette sweep.
- The miscellaneous bucket and what it does *not* do (per-point outliers are not bucketed; their distance is surfaced instead).
- A **Known limitations** subsection carrying, at minimum: a `PROMPT_VERSION` or `EMBEDDING_VERSION` bump re-embeds the whole corpus and forces a refit; a degraded embedder is process-wide until restart and shows as its own page state; topics have provisional names only until the naming increment; drift and pending-embedding count answer different questions and neither substitutes for the other.

- [ ] **Step 3: Extend the CLAUDE.md paragraph**

In the `### Session analysis (conversation facet extraction)` section, append two or three sentences covering: clustering over facet embeddings, the four PG-only tables, the LIGHT-lane assign/fit split, and the `-rich` image requirement. Keep it to the density of the surrounding paragraphs — this file is read into every session, so it earns brevity.

- [ ] **Step 4: Verify the docs guards**

```bash
.venv/bin/pytest tests/test_changelog_integrity.py -v
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

Expected: PASS.

- [ ] **Step 5: Run the fast lane before pushing**

```bash
AGNES_TEST_MAX_WORKERS=10 .venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```

Expected: PASS. Failures in code this plan touched must be fixed before pushing. Failures elsewhere: confirm they reproduce on a clean branch before dismissing them, and note them in the PR body.

- [ ] **Step 6: Commit**

```bash
git add docs/session-analysis.md CLAUDE.md changelog.d/session-analysis-clustering.md
git commit -m "docs(session-analysis): document topic clustering"
```

- [ ] **Step 7: Review and open the PR**

```bash
.venv/bin/python scripts/verify_syncmap.py
```

Then run `/agnes-review` on the full diff, address what it finds, and open a **draft** PR (`gh pr create --draft`). Take it out of draft only when the change is complete, the changelog fragment is in, the fast lane is green, and review feedback is addressed — in this repo "ready for review" means "ready to merge".

---

## Self-Review

**Spec coverage.** Every section of the design maps to a task: the dependency decision and facet-text composition → Task 1; topic math (`choose_k`, miscellaneous bucket, medoid) → Task 2; the KMeans adapter and determinism → Task 3; the four tables, A3 compliance, `_PK_COLUMNS` and `server_default` → Task 4; repositories and the factory → Task 5; config and the five-way gate's first two states → Task 6; the three cache tiers, the `EMBEDDING_VERSION` predicate, the fixed idempotency key, run-status ordering and the degradation signal → Task 7; the lane correction and scheduling → Task 8; the API, audit posture and the remaining gate states → Task 9; the surface → Task 10; docs, changelog and the security note about escaping → Tasks 10–11.

**Deliberately deferred to the increment it belongs to.** The spec records that increment 3 must decide whether naming auto-follows a refit, and must treat cluster samples as untrusted input. Neither is implemented here; both are carried in `docs/session-analysis.md` and the spec so the decision is made rather than defaulted.

**Known soft spots an implementer will hit.** Three places name a guess and tell the implementer to read the real thing rather than trust it: the `pg_app`/`seeded_app` fixture names in Tasks 5 and 9, `ROUTE_POSTURE`'s real name in Task 9, and `ADMIN_NAV`'s real structure in Task 10. Task 9 Step 5 additionally requires verifying whether the topics endpoints genuinely diverge on DuckDB before adding parity-sweep exemptions — as written they return a 200 empty state, in which case they must **not** be listed.
