from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import (
    get_session_analysis_clustering_config,
    get_session_analysis_taxonomy_config,
    get_value,
)
from app.switches import switch_value
from connectors.llm.exceptions import LLMError
from src.ingest.embeddings import builtin_model_name
from src.observability.llm_context import llm_context
from src.repositories import (
    RequiresPostgresBackend,
    session_facet_embeddings_repo,
    session_taxonomy_repo,
    session_topics_repo,
)
from src.session_analysis.facet_text import EMBEDDING_VERSION
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.naming import (
    INDUCTION_MAX_TOKENS,
    INDUCTION_SCHEMA,
    INDUCTION_SYSTEM,
    MAX_SAMPLE,
    NAMING_MAX_TOKENS,
    Induction,
    InductionTopic,
    NamingPolicy,
    NamingProposal,
    NewNode,
    PlacementBudget,
    SampleConversation,
    TaxonomyView,
    ViewCategory,
    ViewTheme,
    batches,
    clean_description,
    description_repairs,
    disambiguate,
    induction_prompt,
    name_collides,
    naming_prompt,
    naming_schema,
    naming_system,
    parse_induction,
    parse_naming,
    place,
    select_name_fit_checks,
    similarity_order,
)

logger = logging.getLogger(__name__)

NAME_KIND = "session-taxonomy-name"
REBUILD_IDEMPOTENCY_KEY = f"{NAME_KIND}:rebuild"
LIVE_STATUSES = ("active", "dormant")
FOLLOW_UP_DELAY = timedelta(hours=1)
MAX_FOLLOW_UPS = 24


class RunSuperseded(Exception):
    pass


def enqueue_naming(run_id: str) -> None:
    from src.repositories import jobs_repo

    try:
        jobs_repo().enqueue(NAME_KIND, {"run_id": run_id}, idempotency_key=f"{NAME_KIND}:{run_id}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("session-taxonomy: could not enqueue naming for run %s: %s", run_id, exc)


def enqueue_rebuild(actor_user_id: str) -> dict[str, Any] | None:
    from src.repositories import jobs_repo

    return jobs_repo().enqueue(
        NAME_KIND, {"mode": "rebuild", "actor_user_id": actor_user_id}, idempotency_key=REBUILD_IDEMPOTENCY_KEY
    )


def _follow_up(run_id: str, payload: dict[str, Any], reason: str) -> bool:
    from src.repositories import jobs_repo

    attempt = int(payload.get("attempt") or 0) + 1
    if attempt > MAX_FOLLOW_UPS:
        logger.warning("session-taxonomy: run %s still has %s after %d follow-ups", run_id, reason, MAX_FOLLOW_UPS)
        return False
    try:
        jobs_repo().enqueue(
            NAME_KIND,
            {"run_id": run_id, "attempt": attempt},
            run_after=datetime.now(UTC) + FOLLOW_UP_DELAY,
            idempotency_key=f"{NAME_KIND}:{run_id}:{attempt}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("session-taxonomy: could not schedule a follow-up for run %s: %s", run_id, exc)
        return False
    return True


def _apply(taxonomy: Any, **changes: Any) -> None:
    if not taxonomy.apply_naming(**changes):
        raise RunSuperseded(changes["run_id"])


def _skip(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason}


def _model(policy: NamingPolicy) -> str:
    if policy.model:
        return policy.model
    fallback = get_value("session_analysis", "model", default="")
    return fallback.strip() if isinstance(fallback, str) else ""


def naming_legacy_model() -> str | None:
    from app.worker.kinds_session_facets import session_analysis_legacy_model
    from src.corporate_memory.llm_client import ai_block

    return session_analysis_legacy_model(_model(get_session_analysis_taxonomy_config()) or None, ai_block())


def build_naming_extractor(policy: NamingPolicy) -> Any:
    from app.worker.kinds_session_facets import session_analysis_extractor

    return session_analysis_extractor(_model(policy) or None, "session_taxonomy")


@dataclass
class _Namer:
    extractor: Any
    policy: NamingPolicy
    calls: int = 0
    failed: int = 0
    counts: dict[str, int] = field(default_factory=dict)

    def can_call(self) -> bool:
        return self.calls < self.policy.max_naming_calls_per_run

    def call(self, *, prompt: str, schema: dict, system: str, max_tokens: int, subject: str) -> Any:
        self.calls += 1
        try:
            with llm_context(workload="session_analysis", purpose="session_taxonomy", subject_id=subject):
                return self.extractor.extract_json(
                    prompt=prompt,
                    max_tokens=max_tokens,
                    json_schema=schema,
                    schema_name="conversation_taxonomy",
                    system=system,
                )
        except LLMError as exc:
            self.failed += 1
            logger.warning("session-taxonomy: naming call for %s failed: %s", subject, exc)
            return None

    def bump(self, key: str, by: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + by


def _samples(topics: Any, run_id: str, topic: dict[str, Any]) -> list[SampleConversation]:
    return [
        SampleConversation(row.get("task_label") or "", row.get("task_summary") or "", row.get("source") or "")
        for row in topics.sample_conversations(
            run_id, topic["topic_id"], MAX_SAMPLE, spread=topic.get("name_fit") is not None
        )
    ]


def _name_topic(
    namer: _Namer,
    samples: list[SampleConversation],
    view: TaxonomyView | None,
    topic: dict[str, Any],
    taken: list[str],
    *,
    with_category: bool,
) -> NamingProposal | None:
    if not samples:
        namer.bump("no_visible_samples")
        return None
    drifted = bool(topic["drifted"])
    current = (topic["name"] or "", topic["description"] or "") if drifted else None
    schema = naming_schema(with_category=with_category, drifted=drifted)
    system = naming_system(with_category=with_category)
    shown = view if with_category else None
    payload = namer.call(
        prompt=naming_prompt(samples, shown, current=current),
        schema=schema,
        system=system,
        max_tokens=NAMING_MAX_TOKENS,
        subject=topic["node_id"],
    )
    proposal = parse_naming(payload, drifted=drifted)
    if proposal is None and payload is not None:
        namer.bump("invalid_output")
    if proposal is None or proposal.keep_name or not name_collides(proposal.name, taken):
        return proposal
    namer.bump("collisions")
    best = proposal
    if topic.get("name_fit") is None and namer.can_call():
        retry = parse_naming(
            drifted=drifted,
            payload=namer.call(
                prompt=naming_prompt(samples, shown, current=current, taken_names=taken),
                schema=schema,
                system=system,
                max_tokens=NAMING_MAX_TOKENS,
                subject=topic["node_id"],
            ),
        )
        if retry is not None and (retry.keep_name or not name_collides(retry.name, taken)):
            return retry
        best = retry or proposal
    if drifted and topic["name"]:
        return NamingProposal(topic["name"], best.description, best.category, keep_name=True)
    return NamingProposal(disambiguate(best.name, taken), best.description, best.category)


def _taken_names(run_topics: list[dict[str, Any]], exclude: str) -> list[str]:
    return [t["name"] for t in run_topics if t["node_id"] != exclude and t["name"] and t["named_at"] is not None]


def _naming_update(topic: dict[str, Any], proposal: NamingProposal) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    values: dict[str, Any] = {"named_centroid": topic["centroid"], "named_at": datetime.now(UTC)}
    events: list[dict[str, Any]] = []
    stored = topic["description"] or ""
    if proposal.keep_name and (clean_description(stored) or not proposal.description):
        return values, events
    name = topic["name"] if proposal.keep_name else proposal.name
    values.update(name=name, description=proposal.description)
    if name != topic["name"] or proposal.description != stored:
        after: dict[str, Any] = {"name": name, "description": proposal.description}
        if topic.get("name_fit") is not None:
            after.update(reason="members_changed", name_fit=round(topic["name_fit"], 3))
        events.append(
            {
                "kind": "renamed" if name != topic["name"] else "description_changed",
                "node_id": topic["node_id"],
                "before": {"name": topic["name"], "description": topic["description"]},
                "after": after,
            }
        )
    return values, events


def _created(
    node_id: str, level: str, node: NewNode, parent_id: str | None, flags: tuple[str, ...] = ()
) -> tuple[dict[str, Any], dict[str, Any]]:
    row = {"id": node_id, "level": level, "name": node.name, "description": node.description, "parent_id": parent_id}
    after: dict[str, Any] = {"name": node.name, "level": level}
    if flags:
        after["flags"] = list(flags)
    return row, {"kind": "created", "node_id": node_id, "after": after}


def _moved(topic: dict[str, Any], parent_id: str, flags: tuple[str, ...]) -> dict[str, Any]:
    after: dict[str, Any] = {"parent_id": parent_id}
    if flags:
        after["flags"] = list(flags)
    if "placement_capped" in flags:
        after["placement_capped"] = True
    return {"kind": "moved", "node_id": topic["node_id"], "before": {"parent_id": topic["parent_id"]}, "after": after}


def _extend_view(view: TaxonomyView, *, theme: ViewTheme | None, category: ViewCategory | None) -> TaxonomyView:
    return TaxonomyView(
        themes=view.themes + ((theme,) if theme else ()),
        categories=view.categories + ((category,) if category else ()),
    )


def _name_warm(namer: _Namer, taxonomy: Any, topics: Any, run_id: str, queue: list[dict[str, Any]]) -> TaxonomyView:
    view = taxonomy.taxonomy_view(run_id)
    budget = PlacementBudget(namer.policy.max_new_categories_per_run, namer.policy.max_new_themes_per_run)
    run_topics = taxonomy.run_topics(run_id)
    for topic in queue:
        if not namer.can_call():
            namer.bump("deferred")
            continue
        with_category = topic["parent_id"] is None
        proposal = _name_topic(
            namer,
            _samples(topics, run_id, topic),
            view,
            topic,
            _taken_names(run_topics, topic["node_id"]),
            with_category=with_category,
        )
        if proposal is None:
            continue
        values, events = _naming_update(topic, proposal)
        new_nodes: list[dict[str, Any]] = []
        if with_category:
            placement = place(proposal, view, budget)
            theme_id = placement.theme_id
            new_theme = None
            if placement.new_theme is not None:
                theme_id = str(uuid.uuid4())
                row, event = _created(theme_id, "theme", placement.new_theme, None)
                new_nodes.append(row)
                events.append(event)
                new_theme = ViewTheme(theme_id, placement.new_theme.name, placement.new_theme.description)
                namer.bump("new_themes")
            category_id = placement.category_id
            new_category = None
            if placement.new_category is not None:
                category_id = str(uuid.uuid4())
                row, event = _created(category_id, "category", placement.new_category, theme_id, placement.flags)
                new_nodes.append(row)
                events.append(event)
                new_category = ViewCategory(
                    category_id, placement.new_category.name, placement.new_category.description, theme_id
                )
                namer.bump("new_categories")
            if category_id is not None:
                values["parent_id"] = category_id
                events.append(_moved(topic, category_id, placement.flags))
                namer.bump("placed")
            if "placement_capped" in placement.flags:
                namer.bump("placement_capped")
            if "unshown_id" in placement.flags:
                namer.bump("unshown_id")
            view = _extend_view(view, theme=new_theme, category=new_category)
        _apply(
            taxonomy,
            run_id=run_id,
            now=datetime.now(UTC),
            new_nodes=new_nodes,
            updates=[(topic["node_id"], values)],
            events=events,
        )
        namer.bump("kept" if proposal.keep_name else "named")
        if topic.get("name_fit") is not None:
            namer.bump("name_fit_checked")
        for item in run_topics:
            if item["node_id"] == topic["node_id"] and not proposal.keep_name:
                item.update(name=proposal.name, named_at=values["named_at"])
    return view


def _induce(namer: _Namer, items: list[InductionTopic], existing: TaxonomyView | None, subject: str) -> Induction:
    refs = [item.ref for item in items]
    existing_ids = [c.id for c in existing.categories] + [t.id for t in existing.themes] if existing else []
    if not namer.can_call():
        return Induction(missing=refs)
    payload = namer.call(
        prompt=induction_prompt(items, existing),
        schema=INDUCTION_SCHEMA,
        system=INDUCTION_SYSTEM,
        max_tokens=INDUCTION_MAX_TOKENS,
        subject=subject,
    )
    return parse_induction(payload, refs, existing_ids)


def _induced_view(induction: Induction) -> TaxonomyView:
    return TaxonomyView(
        themes=tuple(ViewTheme(key, t.name, t.description) for key, t in induction.themes.items()),
        categories=tuple(
            ViewCategory(key, c.name, c.description, c.theme_ref) for key, c in induction.categories.items()
        ),
    )


def _merge_inductions(target: Induction, extra: Induction) -> None:
    for key, theme in extra.themes.items():
        target.themes.setdefault(key, theme)
    for key, category in extra.categories.items():
        target.categories.setdefault(key, category)
    target.assignments.update(extra.assignments)


def _induce_all(
    namer: _Namer, run_id: str, selected: list[dict[str, Any]], existing: TaxonomyView | None = None
) -> tuple[Induction, dict[str, dict[str, Any]]]:
    by_ref = {f"t{i + 1}": topic for i, topic in enumerate(selected)}
    items = [
        InductionTopic(ref, topic["name"], topic["description"] or "", int(topic["size"] or 0))
        for ref, topic in by_ref.items()
    ]
    if len(items) <= namer.policy.induction_max_topics:
        induction = _induce(namer, items, existing, f"induction:{run_id}")
    else:
        order = similarity_order([by_ref[item.ref]["centroid"] or [] for item in items])
        groups = batches([items[i] for i in order], namer.policy.induction_max_topics)
        induction = _reconcile(
            namer,
            run_id,
            [_induce(namer, group, existing, f"induction:{run_id}") for group in groups],
            existing,
        )
    if induction.missing and (induction.categories or (existing is not None and existing.categories)):
        missed = [item for item in items if item.ref in induction.missing]
        retry_view = _combined_view(existing, _induced_view(induction))
        _merge_inductions(induction, _induce(namer, missed, retry_view, f"induction-retry:{run_id}"))
        induction.missing = [item.ref for item in items if item.ref not in induction.assignments]
    return induction, by_ref


def _combined_view(existing: TaxonomyView | None, induced: TaxonomyView) -> TaxonomyView:
    if existing is None:
        return induced
    theme_ids = {t.id for t in existing.themes}
    category_ids = {c.id for c in existing.categories}
    return TaxonomyView(
        themes=existing.themes + tuple(t for t in induced.themes if t.id not in theme_ids),
        categories=existing.categories + tuple(c for c in induced.categories if c.id not in category_ids),
    )


def _reconcile(namer: _Namer, run_id: str, parts: list[Induction], existing: TaxonomyView | None = None) -> Induction:
    batch_categories: dict[str, tuple[int, str]] = {}
    items: list[InductionTopic] = []
    merged = Induction()
    for index, part in enumerate(parts):
        sizes: dict[str, int] = {}
        for topic_ref, category_key in part.assignments.items():
            sizes[category_key] = sizes.get(category_key, 0) + 1
        for key, category in part.categories.items():
            ref = f"b{index + 1}-{key}"
            batch_categories[ref] = (index, key)
            items.append(InductionTopic(ref, category.name, category.description, sizes.get(key, 0)))
        merged.missing += part.missing
        for topic_ref, category_key in part.assignments.items():
            if category_key not in part.categories:
                merged.assignments[topic_ref] = category_key
    if not items:
        return merged
    final = _induce(namer, items, existing, f"induction-reconcile:{run_id}")
    merged.themes = final.themes
    merged.categories = final.categories
    for ref, (index, key) in batch_categories.items():
        target = final.assignments.get(ref)
        for topic_ref, category_key in parts[index].assignments.items():
            if category_key != key:
                continue
            if target is None:
                merged.missing.append(topic_ref)
            else:
                merged.assignments[topic_ref] = target
    return merged


def _apply_induction(
    namer: _Namer, taxonomy: Any, run_id: str, induction: Induction, by_ref: dict[str, dict[str, Any]]
) -> None:
    now = datetime.now(UTC)
    theme_ids = {key: str(uuid.uuid4()) for key in induction.themes}
    category_ids = {key: str(uuid.uuid4()) for key in induction.categories}
    new_nodes: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for key, theme in induction.themes.items():
        row, event = _created(theme_ids[key], "theme", theme, None)
        new_nodes.append(row)
        events.append(event)
    for key, category in induction.categories.items():
        row, event = _created(
            category_ids[key],
            "category",
            NewNode(category.name, category.description),
            theme_ids.get(category.theme_ref),
        )
        new_nodes.append(row)
        events.append(event)
    updates: list[tuple[str, dict[str, Any]]] = []
    for topic_ref, topic in by_ref.items():
        assigned = induction.assignments.get(topic_ref)
        if assigned is None:
            namer.bump("unplaced")
            continue
        updates.append((topic["node_id"], {"parent_id": category_ids[assigned]}))
        events.append(_moved(topic, category_ids[assigned], ()))
    _apply(taxonomy, run_id=run_id, now=now, new_nodes=new_nodes, updates=updates, events=events)
    namer.bump("new_themes", len(theme_ids))
    namer.bump("new_categories", len(category_ids))
    namer.bump("placed", len(updates))


def _cold_start(namer: _Namer, taxonomy: Any, topics: Any, run_id: str, queue: list[dict[str, Any]]) -> None:
    run_topics = taxonomy.run_topics(run_id)
    for topic in queue:
        if not namer.can_call():
            namer.bump("deferred")
            continue
        proposal = _name_topic(
            namer,
            _samples(topics, run_id, topic),
            None,
            topic,
            _taken_names(run_topics, topic["node_id"]),
            with_category=False,
        )
        if proposal is None:
            continue
        values, events = _naming_update(topic, proposal)
        _apply(
            taxonomy,
            run_id=run_id,
            now=datetime.now(UTC),
            new_nodes=[],
            updates=[(topic["node_id"], values)],
            events=events,
        )
        namer.bump("named")
        for item in run_topics:
            if item["node_id"] == topic["node_id"]:
                item.update({key: values[key] for key in ("name", "description", "named_at") if key in values})
    if namer.counts.get("deferred"):
        return
    named = [t for t in run_topics if t["named_at"] is not None]
    if not named:
        return
    induction, by_ref = _induce_all(namer, run_id, [t for t in named if t["parent_id"] is None and t["name"]])
    if induction.categories:
        _apply_induction(namer, taxonomy, run_id, induction, by_ref)
    else:
        namer.bump("grouping_incomplete")


@dataclass
class _Regrouping:
    new_nodes: list[dict[str, Any]] = field(default_factory=list)
    created_events: list[dict[str, Any]] = field(default_factory=list)
    moves: list[tuple[str, str | None, str]] = field(default_factory=list)
    retirements: list[str] = field(default_factory=list)

    def create(self, row: dict[str, Any], event: dict[str, Any]) -> None:
        self.new_nodes.append(row)
        self.created_events.append(event)


def _regroup(induction: Induction, by_ref: dict[str, dict[str, Any]], live: list[dict[str, Any]]) -> _Regrouping:
    plan = _Regrouping()
    by_id = {node["id"]: node for node in live}
    assigned = set(induction.assignments.values())
    kept = {
        key: category
        for key, category in induction.categories.items()
        if key in assigned or by_id.get(key, {}).get("level") == "category"
    }
    wanted_themes = {category.theme_ref for category in kept.values()}
    theme_ids: dict[str, str] = {}
    for key, theme in induction.themes.items():
        if key not in wanted_themes:
            continue
        if by_id.get(key, {}).get("level") == "theme":
            theme_ids[key] = key
            continue
        theme_ids[key] = str(uuid.uuid4())
        plan.create(*_created(theme_ids[key], "theme", theme, None))
    parents = {node["id"]: node["parent_id"] for node in live}
    category_ids: dict[str, str] = {}
    for key, category in kept.items():
        theme_id = theme_ids.get(category.theme_ref) or (
            category.theme_ref if by_id.get(category.theme_ref, {}).get("level") == "theme" else None
        )
        existing = by_id.get(key)
        if existing is not None and existing["level"] == "category":
            category_ids[key] = key
            if not existing["name_pinned"] and theme_id is not None and theme_id != existing["parent_id"]:
                plan.moves.append((key, existing["parent_id"], theme_id))
                parents[key] = theme_id
            continue
        category_ids[key] = str(uuid.uuid4())
        plan.create(*_created(category_ids[key], "category", NewNode(category.name, category.description), theme_id))
        parents[category_ids[key]] = theme_id
    for ref, topic in by_ref.items():
        choice = induction.assignments.get(ref)
        if choice is None:
            continue
        target = category_ids.get(choice, choice)
        if target not in category_ids.values() and by_id.get(target, {}).get("level") != "category":
            continue
        if target != topic["parent_id"]:
            plan.moves.append((topic["node_id"], topic["parent_id"], target))
            parents[topic["node_id"]] = target
    used_categories = {parents[n["id"]] for n in live if n["level"] == "topic"}
    for node in live:
        if node["level"] == "category" and not node["name_pinned"] and node["id"] not in used_categories:
            plan.retirements.append(node["id"])
            parents.pop(node["id"], None)
    retired = set(plan.retirements)
    used_themes = {parents.get(n["id"]) for n in live if n["level"] == "category" and n["id"] not in retired} | {
        row["parent_id"] for row in plan.new_nodes if row["level"] == "category"
    }
    for node in live:
        if node["level"] == "theme" and not node["name_pinned"] and node["id"] not in used_themes:
            plan.retirements.append(node["id"])
    return plan


def _rebuild(payload: dict[str, Any], taxonomy: Any, run: dict[str, Any], extractor_factory: Any) -> dict[str, Any]:
    run_id = run["id"]
    view = taxonomy.taxonomy_view(run_id)
    if not view.categories:
        return _skip("there are no Conversation Categories yet; the first naming pass groups the Topics")
    movable = [
        t for t in taxonomy.run_topics(run_id) if t["name"] and t["named_at"] is not None and not t["name_pinned"]
    ]
    if not movable:
        return {"status": "ok", "run_id": run_id, "mode": "rebuild", "calls": 0}
    policy = get_session_analysis_taxonomy_config()
    if policy.max_naming_calls_per_run == 0:
        return {"status": "ok", "run_id": run_id, "mode": "rebuild", "calls": 0, "deferred": len(movable)}
    extractor = extractor_factory(policy)
    namer = _Namer(extractor, policy)
    induction, by_ref = _induce_all(namer, run_id, movable, view)
    result: dict[str, Any] = {
        "status": "ok",
        "run_id": run_id,
        "mode": "rebuild",
        "model": extractor_model(extractor),
        "calls": namer.calls,
        "failed": namer.failed,
    }
    if not induction.assignments:
        return {**result, "grouping_incomplete": len(movable)}
    live = taxonomy.nodes(statuses=LIVE_STATUSES)
    plan = _regroup(induction, by_ref, live)
    applied = taxonomy.apply_rebuild(
        run_id=run_id,
        now=datetime.now(UTC),
        actor_user_id=payload.get("actor_user_id"),
        new_nodes=plan.new_nodes,
        created_events=plan.created_events,
        moves=plan.moves,
        retirements=plan.retirements,
    )
    if applied is None:
        return _skip(f"run {run_id} was superseded while the categories were being rebuilt; ask again")
    return {**result, "unassigned": len(induction.missing), **applied}


def _name_fit_checks(
    taxonomy: Any, topics: Any, run_id: str, queue: list[dict[str, Any]], policy: NamingPolicy
) -> list[dict[str, Any]]:
    if not switch_value("session_topic_name_fit_check") or policy.max_name_fit_checks_per_run == 0:
        return []
    queued = {item["node_id"] for item in queue}
    chosen = select_name_fit_checks(
        [t for t in taxonomy.run_topics(run_id) if t["node_id"] not in queued],
        topics.topic_member_texts(run_id),
        below=policy.name_fit_below,
        limit=policy.max_name_fit_checks_per_run,
        checked_before=datetime.now(UTC) - timedelta(days=policy.name_fit_recheck_days),
    )
    return [{**topic, "drifted": True, "name_fit": fit} for topic, fit in chosen]


def _repair_stored_descriptions(taxonomy: Any, run_id: str) -> dict[str, int]:
    repairs = description_repairs(taxonomy.nodes(statuses=LIVE_STATUSES))
    if not repairs:
        return {}
    repaired = taxonomy.repair_descriptions(run_id=run_id, now=datetime.now(UTC), repairs=repairs)
    return {"descriptions_repaired": repaired} if repaired else {}


def _backfill_share(run: dict[str, Any]) -> float:
    pending = session_facet_embeddings_repo().pending_count(EMBEDDING_VERSION, builtin_model_name())
    total = pending + int(run.get("n_conversations") or 0)
    return pending / total if total else 0.0


def run_name(payload: dict[str, Any], *, extractor_factory: Any = build_naming_extractor) -> dict[str, Any]:
    if get_session_analysis_clustering_config() is None:
        return _skip("session-analysis clustering is not enabled")
    try:
        taxonomy = session_taxonomy_repo()
        topics = session_topics_repo()
    except RequiresPostgresBackend as exc:
        return _skip(f"requires the Postgres app-state backend ({exc})")
    run = topics.active_run()
    if run is None:
        return _skip("no active clustering run")
    if payload.get("mode") == "rebuild":
        return _rebuild(payload, taxonomy, run, extractor_factory)
    wanted = payload.get("run_id")
    if wanted and wanted != run["id"]:
        return _skip(f"run {wanted} is no longer active; the active run is named by its own job")
    policy = get_session_analysis_taxonomy_config()
    repaired = _repair_stored_descriptions(taxonomy, run["id"])
    share = _backfill_share(run)
    if share > policy.naming_backfill_threshold:
        return {
            "status": "held",
            "reason": "embedding backfill still draining",
            "run_id": run["id"],
            "pending_share": round(share, 4),
            "follow_up": _follow_up(run["id"], payload, "an embedding backfill"),
            **repaired,
        }
    view = taxonomy.taxonomy_view(run["id"])
    cold = not view.categories
    queue = taxonomy.naming_queue(run["id"], rename_check_below=policy.rename_check_below, placing=not cold)
    if not cold:
        queue += _name_fit_checks(taxonomy, topics, run["id"], queue, policy)
    if not queue and not (cold and any(t["parent_id"] is None for t in taxonomy.run_topics(run["id"]))):
        return {"status": "ok", "run_id": run["id"], "calls": 0, **repaired}
    if policy.max_naming_calls_per_run == 0:
        return {"status": "ok", "run_id": run["id"], "calls": 0, "deferred": len(queue), **repaired}
    extractor = extractor_factory(policy)
    namer = _Namer(extractor, policy)
    try:
        if cold:
            _cold_start(namer, taxonomy, topics, run["id"], queue)
        else:
            _name_warm(namer, taxonomy, topics, run["id"], queue)
    except RunSuperseded:
        return _skip(f"run {run['id']} was superseded while it was being named; the newer run is named by its own job")
    unfinished_kinds = ("deferred", "grouping_incomplete", "unplaced", "invalid_output")
    unfinished = [k for k in unfinished_kinds if namer.counts.get(k)] + (["failed"] if namer.failed else [])
    result = {
        "status": "ok",
        "run_id": run["id"],
        "mode": "cold_start" if cold else "incremental",
        "model": extractor_model(extractor),
        "calls": namer.calls,
        "failed": namer.failed,
        **namer.counts,
        **repaired,
    }
    if unfinished:
        result["follow_up"] = _follow_up(run["id"], payload, "unfinished naming (" + ", ".join(unfinished) + ")")
    return result


__all__ = ["NAME_KIND", "REBUILD_IDEMPOTENCY_KEY", "enqueue_naming", "enqueue_rebuild", "run_name"]
