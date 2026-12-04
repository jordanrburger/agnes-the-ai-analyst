from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from src.artifacts.errors import ArtifactError
from src.brain_pages import load
from src.brain_pages.assign import has_enough_items
from src.brain_pages.audience import Audience, autopilot, item_in_brain, resolve_brain
from src.brain_pages.audit import IN_SHORT, writer_findings
from src.brain_pages.brain_artifacts import members_for
from src.brain_pages.check import (
    CheckResult,
    apply_check,
    check_page,
    fallback_page,
    needs_repair,
    repair_findings,
)
from src.brain_pages.entities import Entity, Readers, Terms, artifact_readers, catalog, find_entities
from src.brain_pages.naming import (
    HOME_TITLE,
    SEP,
    TITLE_SEP,
    brain_name,
    digest,
    home_slug,
    humanize,
    is_general_page,
    is_home,
    parse_ref,
    space_title,
    tag_of,
)
from src.brain_pages.publish import MAX_SPACE_MEMBERS, NOBODY, Publisher
from src.brain_pages.render import render_page, space_intro_markdown
from src.brain_pages.unsettled import STATE_KEY, as_items, assign_definitions, fallback_part, unsettled_for
from src.brain_pages.write import Draft, WriteInput, write_page

logger = logging.getLogger(__name__)

PAGE_FORMAT = "people-3"
REWRITES_PER_RUN = 25
NEW = 0
FINDINGS = 1
FORMAT = 2
RETRY = 3
RETRY_AFTER = timedelta(hours=1)
PROSE = "prose"
FALLBACK = "fallback"
RETIRED = "retired"
BASE_TITLE = "base_title"
DISPUTED = "disputed"
UNSETTLED = "unsettled"
ASKED = "asked"
SUBJECTS = "subjects"
LISTED_ITEM_TITLES = 10


def _hash(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _plain_title(text: str) -> str:
    return " ".join(str(text or "").split())


def topic_value(
    items: list[dict],
    conflicts: dict,
    entities: list[Entity],
    findings: list[dict],
    unsettled: list[str] | None = None,
    subjects: dict[str, str] | None = None,
) -> str:
    rows = sorted(
        [
            str(i["id"]),
            int(i.get("current_revision") or 0),
            str(i.get("statement") or ""),
            str(i.get("title") or ""),
            bool(conflicts.get(str(i["id"]))),
        ]
        for i in items
    )
    hashed: dict[str, Any] = {
        "items": rows,
        "conflicts": {key: conflicts[key] for key in sorted(conflicts) if conflicts[key]},
        "entities": [[e.key, e.name, e.kind, e.url] for e in entities],
    }
    if unsettled:
        hashed[UNSETTLED] = sorted(unsettled)
    if subjects:
        hashed[SUBJECTS] = sorted(subjects.items())
    content = _hash(hashed)
    found = _hash(findings) if findings else ""
    return f"{PAGE_FORMAT}|{content}|{found}"


def _fallback_mark(now: datetime) -> str:
    return f"|{FALLBACK}@{int(now.timestamp())}"


def _fell_back_at(mark: str) -> int | None:
    kind, _, at = mark.partition("@")
    return int(at) if kind == FALLBACK and at.isdigit() else None


def _priority(stored: str | None, value: str, now: datetime) -> int | None:
    if stored is None:
        return NEW
    old_format, old_content, old_findings, mark = (stored.split("|") + ["", "", ""])[:4]
    _, content, findings = value.split("|")
    if old_content != content:
        return NEW
    if findings and findings != old_findings:
        return FINDINGS
    if old_format != PAGE_FORMAT:
        return FORMAT
    at = _fell_back_at(mark)
    if at is not None and now.timestamp() - at >= RETRY_AFTER.total_seconds():
        return RETRY
    return None


@dataclass
class Page:
    topic: dict
    area: dict
    reach: Audience
    items: list[dict]
    conflicts: dict[str, list[dict]] = field(default_factory=dict)
    entities: list[Entity] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    unsettled: list[str] = field(default_factory=list)
    subjects: dict[str, str] = field(default_factory=dict)
    value: str = ""
    priority: int | None = None
    blocked: bool = False
    held: bool = False


def _enough(page: Page) -> bool:
    return has_enough_items(page.items) or (is_general_page(page.topic) and bool(page.items))


class PageBuilder:
    def __init__(
        self,
        *,
        repo: Any,
        actor: dict,
        items: dict[str, dict],
        active: set[str],
        unchecked: set[str],
        brains: dict[str, list[Audience]],
        sharing: Any,
        full: bool,
        now: datetime,
        counts: Counter[str],
        writer: Any = None,
        opened: datetime | None = None,
        assigner: Any = None,
    ) -> None:
        self.repo = repo
        self.items = items
        self.active = active
        self.unchecked = unchecked
        self.brains = brains
        self.sharing = sharing
        self.full = full
        self.now = now
        self.counts = counts
        self.writer = writer
        self.assigner = assigner
        self.unsettled: dict[str, list[str]] = {}
        self.people = load.People()
        self.out = Publisher(actor, opened=opened)
        self.domain_names: dict[str, str] | None = None
        self.terms: Terms | None = None
        self.readers: Readers | None = None
        self.disputed: frozenset[str] | None = None
        self.open_findings: dict[str, list[dict]] = {}
        self.rewrites = 0

    def publish(self) -> None:
        self.areas = {a["slug"]: a for a in self.repo.areas()}
        self.open_findings = self.repo.open_audit_findings()
        self.assigned: dict[str, list[str]] = {}
        self.sections: dict[str, str] = {}
        for row in self.repo.assignments():
            self.assigned.setdefault(row["topic_id"], []).append(row["item_id"])
            self.sections[f"{row['topic_id']}/{row['item_id']}"] = str(row["section_key"])
        pages = self._pages()
        for page in pages:
            self._hold_unchecked(page)
        for page in pages:
            if page.topic.get("artifact_id") and not page.blocked:
                self._guard(page)
        self._definitions([p for p in pages if _enough(p)])
        live = [p for p in pages if _enough(p) and not p.blocked]
        self.counts["too_few"] += sum(len(p.items) for p in pages if p.items and not _enough(p) and not p.blocked)
        self.counts["topics"] = len(live)
        held = [p for p in pages if p.held]
        self._build(live)
        self.counts["unchanged"] += sum(1 for p in live if p.priority is None)
        self._spaces(live, held)
        self.counts["trashed"] = self.out.trashed
        self.counts["failed"] = self.out.failed

    def _build(self, pages: list[Page]) -> None:
        for page in pages:
            self._plan(page)
        queue = sorted(
            (p for p in pages if p.priority is not None),
            key=lambda p: (p.priority, p.topic["area_slug"], p.topic["slug"]),
        )
        for page in queue:
            if self.rewrites < REWRITES_PER_RUN:
                self.rewrites += 1
                self._rewrite(page)
            else:
                self.counts["deferred"] += 1
                self._retitle(page)
        for page in pages:
            if page.priority is None:
                self._retitle(page)

    def _retitle(self, page: Page) -> None:
        artifact_id = page.topic.get("artifact_id")
        row = self.out.artifact(str(artifact_id)) if artifact_id else None
        state = self.repo.page_state(str(artifact_id)) if row is not None else None
        if row is None or state is None or page.reach.everyone:
            return
        current = str(row.get("title") or "")
        record = self.repo.page_record(str(artifact_id), int(state["published_revision"])) or {}
        base = str(record.get(BASE_TITLE) or "") or current.rpartition(TITLE_SEP)[0] or current
        wanted = self._page_title(page, base)
        if wanted == current:
            return
        try:
            self.out.artifacts.update_settings(actor=self.out.actor, artifact_id=str(artifact_id), title=wanted)
        except ArtifactError:
            logger.exception("brain pages: could not retitle %s", artifact_id)
            self.out.failed += 1
            return
        self.counts["retitled"] += 1

    def _definitions(self, pages: list[Page]) -> None:
        from src.corporate_memory.autopilot import autopilot_on
        from src.corporate_memory.scope import ALL
        from src.repositories import memory_signal_placements_repo

        if not autopilot_on():
            return
        placements = memory_signal_placements_repo()
        try:
            rows = [d for d in placements.open_definitions() if d.get("scope") == ALL]
        except Exception:
            logger.warning("brain pages: could not read open definitions; pages keep their last list", exc_info=True)
            self._keep_unsettled(pages)
            return
        topics = {str(p.topic["id"]): p for p in pages}
        waiting = [d for d in rows if str(d.get("topic_id") or "") not in topics]
        if waiting:
            self._assign_definitions(waiting, topics, placements)
        for topic_id in topics:
            lines = unsettled_for(topic_id, rows)
            if lines:
                self.unsettled[topic_id] = lines

    def _keep_unsettled(self, pages: list[Page]) -> None:
        for page in pages:
            artifact_id = page.topic.get("artifact_id")
            state = self.repo.page_state(str(artifact_id)) if artifact_id else None
            if state is None:
                continue
            record = self.repo.page_record(str(artifact_id), int(state["published_revision"])) or {}
            lines = [str(line) for line in record.get(UNSETTLED) or []]
            if lines:
                self.unsettled[str(page.topic["id"])] = lines

    def _assign_definitions(self, waiting: list[dict], topics: dict[str, Page], placements: Any) -> None:
        structure = [
            {
                "topic_id": topic_id,
                "title": str(page.topic.get("title") or ""),
                "area": str(page.area.get("title") or ""),
                "item_titles": [str(i.get("title") or "") for i in page.items][:LISTED_ITEM_TITLES],
            }
            for topic_id, page in sorted(topics.items())
        ]
        shape = _hash({"topics": [[row["topic_id"], row["title"]] for row in structure]})
        state = self.repo.page_state(STATE_KEY)
        asked: set[str] = set()
        if state is not None and str(state["statements_hash"]) == shape:
            asked = {str(i) for i in (self.repo.page_record(STATE_KEY, 0) or {}).get(ASKED) or []}
        fresh = [d for d in waiting if str(d["signal_id"]) not in asked]
        if not fresh:
            return
        found = assign_definitions(self._assigner(), fresh, structure)
        moved: dict[str | None, list[str]] = {}
        for row in fresh:
            signal_id = str(row["signal_id"])
            if signal_id not in found:
                continue
            row["topic_id"] = found[signal_id]
            moved.setdefault(found[signal_id], []).append(signal_id)
        for topic_id, signal_ids in moved.items():
            placements.set_topic(signal_ids, topic_id)
        waiting_ids = {str(d["signal_id"]) for d in waiting}
        self.repo.save_page_state(
            STATE_KEY,
            statements_hash=shape,
            published_revision=0,
            record={ASKED: sorted((asked | set(found)) & waiting_ids)},
        )

    def _assigner(self) -> Any:
        if self.assigner is None:
            from src.corporate_memory.llm_client import build_memory_extractor

            self.assigner = build_memory_extractor()
        return self.assigner

    def _subjects(self, general: dict, items: list[dict], titles: dict[tuple[str, str], str]) -> dict[str, str]:
        tag = tag_of(str(general["area_slug"]))
        refs: dict[str, tuple[str, str]] = {}
        for item in items:
            ref = parse_ref(self.sections.get(f"{general['id']}/{item['id']}"))
            if ref is not None:
                refs[str(item["id"])] = ref
        plain = {ref: titles.get((f"{ref[0]}{SEP}{tag}", ref[1])) or humanize(ref[1]) for ref in refs.values()}
        named = Counter(plain.values())
        areas = {
            ref: str((self.areas.get(f"{ref[0]}{SEP}{tag}") or {}).get("title") or humanize(ref[0])) for ref in plain
        }
        labels = {ref: title if named[title] == 1 else f"{title} ({areas[ref]})" for ref, title in plain.items()}
        clashing = Counter(labels.values())
        for ref, label in list(labels.items()):
            if clashing[label] > 1:
                labels[ref] = f"{plain[ref]} ({areas[ref]}, {ref[0]}/{ref[1]})"
        return {item_id: labels[ref] for item_id, ref in refs.items()}

    def _pages(self) -> list[Page]:
        pages: list[Page] = []
        topics = self.repo.topics()
        titles = {(str(t["area_slug"]), str(t["slug"])): str(t["title"]) for t in topics}
        for topic in topics:
            area = self.areas.get(topic["area_slug"])
            if area is None or is_home(str(area["slug"])):
                continue
            key = str(area["audience_key"])
            reach = resolve_brain(key, self.sharing) or Audience(key, False, ())
            ids = self.assigned.get(topic["id"], [])
            items = [
                self.items[i]
                for i in ids
                if i in self.items and item_in_brain(self.items[i], reach, self.sharing, unchecked=self.unchecked)
            ]
            subjects = self._subjects(topic, items, titles) if is_general_page(topic) else {}
            if subjects:
                items.sort(key=lambda i: (subjects.get(str(i["id"]), ""), str(i["id"])))
            pages.append(Page(topic=topic, area=area, reach=reach, items=items, subjects=subjects))
        return pages

    def _forget(self, page: Page) -> None:
        artifact_id = str(page.topic["artifact_id"])
        self.repo.delete_page_state(artifact_id)
        self.repo.set_topic_artifact(page.topic["id"], None)
        page.topic["artifact_id"] = None

    def _guard(self, page: Page) -> None:
        artifact_id = str(page.topic["artifact_id"])
        if self.out.artifact(artifact_id) is None:
            self._forget(page)
            return
        if _enough(page) and not self._shows_out_of_reach(page, artifact_id):
            return
        if self.out.trash(artifact_id):
            self._forget(page)
            return
        logger.warning("brain pages: %s could not be trashed; closing its sharing instead", artifact_id)
        self.out.share(artifact_id, NOBODY)
        page.blocked = True

    def _shown(self, artifact_id: str) -> list[str]:
        state = self.repo.page_state(artifact_id)
        record = self.repo.page_record(artifact_id, int(state["published_revision"])) if state else None
        return [str(i) for i in ((record or {}).get("items") or {})]

    def _hold_unchecked(self, page: Page) -> None:
        if not self.unchecked:
            return
        artifact_id = page.topic.get("artifact_id")
        live = bool(artifact_id) and self.out.artifact(str(artifact_id)) is not None
        ids = set(self.assigned.get(page.topic["id"], []))
        if live:
            ids.update(self._shown(str(artifact_id)))
        if not ids & self.unchecked:
            return
        page.blocked = True
        page.held = True
        if live:
            logger.warning("brain pages: SharePoint check failed for items on %s; sharing closed this run", artifact_id)
            self.out.share(str(artifact_id), NOBODY)

    def _shows_out_of_reach(self, page: Page, artifact_id: str) -> bool:
        from src.repositories import memory_items_repo

        shown = self._shown(artifact_id)
        missing = []
        for item_id in shown:
            found = self.brains.get(item_id)
            if found is not None and all(b.key != page.reach.key for b in found):
                return True
            if found is None:
                missing.append(item_id)
        if not missing:
            return False
        if any(item_id in self.active for item_id in missing):
            return True
        rows = memory_items_repo().current_many(missing, reader=load.org_reader())
        return any((rows.get(item_id) or {}).get("status") != RETIRED for item_id in missing)

    def _terms(self) -> Terms:
        if self.terms is None:
            self.terms = catalog()
        return self.terms

    def _readers(self) -> Readers:
        if self.readers is None:
            self.readers = artifact_readers()
        return self.readers

    def _disputed(self) -> frozenset[str]:
        if self.disputed is None:
            from src.repositories import improvement_proposals_repo

            self.disputed = improvement_proposals_repo().disputed_item_ids(reader=load.org_reader())
        return self.disputed

    def _plan(self, page: Page) -> None:
        page.conflicts = load.conflicts_for(
            page.items, page.reach, self.sharing, people=self.people, disputed=self._disputed()
        )
        page.entities = find_entities(
            [str(i.get("statement") or "") for i in page.items],
            terms=self._terms(),
            reach=page.reach,
            readers=self._readers(),
        )
        artifact_id = page.topic.get("artifact_id")
        state = self.repo.page_state(str(artifact_id)) if artifact_id else None
        if state is not None:
            page.findings = self._findings(str(artifact_id), int(state["published_revision"]))
        page.unsettled = self.unsettled.get(str(page.topic["id"]), [])
        page.value = topic_value(
            page.items, page.conflicts, page.entities, page.findings, page.unsettled, page.subjects
        )
        if state is None or int(state["published_revision"]) != self.out.head(str(artifact_id)):
            page.priority = NEW
            return
        page.priority = _priority(str(state["statements_hash"]), page.value, self.now)
        if page.priority is None and self.full:
            page.priority = FORMAT

    def _findings(self, artifact_id: str, revision: int) -> list[dict]:
        rows = [r for r in self.open_findings.get(artifact_id, []) if int(r["revision"]) == revision]
        if not rows:
            return []
        record = self.repo.page_record(artifact_id, revision) or {}
        found: dict[str, dict] = {}
        for row in rows:
            for finding in writer_findings(row["findings"] or {}, record):
                found.setdefault(json.dumps(finding, sort_keys=True, ensure_ascii=False), finding)
        return list(found.values())

    def _writer(self) -> Any:
        if self.writer is None:
            from src.corporate_memory import llm_client

            self.writer = llm_client.build_brain_pages_extractor()
        return self.writer

    def _domain_names(self) -> dict[str, str]:
        if self.domain_names is None:
            self.domain_names = load.domain_names()
        return self.domain_names

    def _brain_label(self, page: Page) -> str:
        return "" if page.reach.everyone else brain_name(page.reach, self._domain_names())

    def _page_title(self, page: Page, title: str) -> str:
        label = self._brain_label(page)
        return (f"{title}{TITLE_SEP}{label}" if label else title).strip()

    def _prose_live(self, page: Page) -> bool:
        artifact_id = page.topic.get("artifact_id")
        state = self.repo.page_state(str(artifact_id)) if artifact_id else None
        if state is None or int(state["published_revision"]) != self.out.head(str(artifact_id)):
            return False
        record = self.repo.page_record(str(artifact_id), int(state["published_revision"])) or {}
        return record.get("layout") == PROSE

    def _rewrite(self, page: Page) -> None:
        topic = page.topic
        items = [
            {**i, "conflicts": page.conflicts.get(str(i["id"]), []), "subject": page.subjects.get(str(i["id"]))}
            for i in page.items
        ]
        if autopilot():
            items = load.with_own_views(items, self.people)
        data = WriteInput(
            topic_id=str(topic["id"]),
            title=str(topic["title"]),
            items=items,
            entities=page.entities,
            findings=page.findings,
            unsettled=page.unsettled,
        )
        claims = [*items, *as_items(page.unsettled)]
        draft = write_page(data, extractor=self._writer())
        checked, replaced, repaired = (None, 0, False)
        if draft is not None:
            result = check_page(draft, claims, extractor=self._writer())
            if needs_repair(result):
                draft, result, repaired = self._repair(data, draft, result, claims)
            if result is None and self._prose_live(page):
                logger.info("brain pages: check failed for %s; current version kept until the next run", topic["id"])
                self.counts["check_errors"] += 1
                return
            checked, replaced = apply_check(draft, result, claims)
        layout = PROSE
        if checked is None:
            checked = fallback_page(str(topic["title"]), items)
            part = fallback_part(page.unsettled)
            if part is not None:
                checked.sections.append(part)
            layout = FALLBACK
            self.counts["fallbacks"] += 1
        else:
            self.counts["check_replaced"] += replaced
            self.counts["repaired"] += int(repaired)
        rendered = render_page(checked, topic_id=str(topic["id"]), entities={e.key: e for e in page.entities})
        record = {
            **rendered.record,
            "items": {str(i["id"]): int(i.get("current_revision") or 0) for i in page.items},
            "layout": layout,
            IN_SHORT: len(checked.in_short),
            DISPUTED: sorted(str(i["id"]) for i in items if i.get("conflicts")),
            UNSETTLED: list(page.unsettled),
        }
        stored = page.value + (_fallback_mark(self.now) if layout == FALLBACK else "")
        base_title = _plain_title(checked.title) or str(topic["title"])
        record[BASE_TITLE] = base_title
        title = self._page_title(page, base_title)
        artifact_id = topic.get("artifact_id")
        if artifact_id:
            state = self.repo.page_state(str(artifact_id))
            base = int(state["published_revision"]) if state else None
            if layout == FALLBACK and page.priority == RETRY and base is not None:
                self.repo.save_page_state(str(artifact_id), statements_hash=stored, published_revision=base)
                return
            version = self.out.publish_version(str(artifact_id), rendered.markdown, title=title, base=base)
        else:
            artifact_id, version = self._create(page, title, rendered.markdown)
        if not artifact_id or version is None:
            return
        self.repo.save_page_state(str(artifact_id), statements_hash=stored, published_revision=version, record=record)
        self.repo.resolve_audits(str(artifact_id), version - 1)
        self.counts["rewritten"] += 1

    def _repair(
        self, data: WriteInput, draft: Draft, result: CheckResult | None, items: list[dict]
    ) -> tuple[Draft, CheckResult | None, bool]:
        if result is None:
            return draft, result, False
        findings = [*repair_findings(draft, result, items), *data.findings]
        again = write_page(replace(data, findings=findings), extractor=self._writer())
        if again is None:
            return draft, result, False
        second = check_page(again, items, extractor=self._writer())
        if second is None:
            return draft, result, False
        return again, second, True

    def _create(self, page: Page, title: str, markdown: str) -> tuple[str | None, int | None]:
        try:
            created = self.out.create(title, markdown)
        except ArtifactError:
            logger.exception("brain pages: could not create the page %s", page.topic["id"])
            self.out.failed += 1
            return None, None
        artifact_id = str(created["id"])
        self.repo.set_topic_artifact(page.topic["id"], artifact_id)
        page.topic["artifact_id"] = artifact_id
        return artifact_id, int(created.get("head_version") or 1)

    def _home_row(self, audience: Audience) -> dict:
        slug = home_slug(audience)
        row = self.areas.get(slug)
        if row is None:
            row = self.repo.upsert_area(slug=slug, title=HOME_TITLE, audience_key=audience.key)
            self.areas[slug] = row
        return row

    def _spaces(self, live: list[Page], held: list[Page]) -> None:
        reaches: dict[str, tuple[Audience, list[tuple[str, str]]]] = {}
        for page in [*live, *held]:
            artifact_id = page.topic.get("artifact_id")
            if not artifact_id:
                continue
            if page.held:
                if self.out.artifact(str(artifact_id)) is None:
                    continue
            elif not self.out.share(str(artifact_id), page.reach):
                continue
            entry = reaches.setdefault(page.reach.key, (page.reach, []))
            entry[1].append((str(artifact_id), str(page.area["title"])))
        for slug, row in sorted(self.areas.items()):
            if is_home(slug) and row.get("artifact_id") and str(row["audience_key"]) not in reaches:
                self._drop_space(row)
        for _, (audience, members) in sorted(reaches.items()):
            title = space_title(audience, self._domain_names())
            space_id = self._space(self._home_row(audience), title, audience)
            if space_id is None:
                continue
            self._overview(space_id, title)
            extra = members_for(audience, self.sharing)[: max(0, MAX_SPACE_MEMBERS - len(members))]
            self.out.curate_space(
                space_id, [*members, *extra], audience, frozenset(member_id for member_id, _ in extra)
            )

    def _drop_space(self, row: dict) -> None:
        artifact_id = str(row["artifact_id"])
        if self.out.artifact(artifact_id) is not None and not self.out.trash(artifact_id):
            self.out.share(artifact_id, NOBODY)
            return
        self.repo.delete_page_state(f"artifact:{artifact_id}")
        self.repo.set_area_artifact(row["id"], None)
        row["artifact_id"] = None

    def _space(self, row: dict, title: str, audience: Audience) -> str | None:
        artifact_id = row.get("artifact_id")
        if self.out.artifact(artifact_id) is None:
            markdown = space_intro_markdown(title)
            try:
                created = self.out.create(title, markdown)
            except ArtifactError:
                logger.exception("brain pages: could not create the Brain space %s", row["slug"])
                self.out.failed += 1
                return None
            artifact_id = str(created["id"])
            self.repo.set_area_artifact(row["id"], artifact_id)
            row["artifact_id"] = artifact_id
            self.repo.save_page_state(
                f"artifact:{artifact_id}",
                statements_hash=digest(PAGE_FORMAT, title, markdown),
                published_revision=int(created.get("head_version") or 1),
            )
        return str(artifact_id) if self.out.share(str(artifact_id), audience) else None

    def _overview(self, artifact_id: str, title: str) -> None:
        markdown = space_intro_markdown(title)
        key = f"artifact:{artifact_id}"
        value = digest(PAGE_FORMAT, title, markdown)
        state = self.repo.page_state(key)
        live = state is not None and int(state["published_revision"]) == self.out.head(artifact_id)
        if state and state["statements_hash"] == value and live and not self.full:
            return
        base = int(state["published_revision"]) if state else None
        head = self.out.publish_version(artifact_id, markdown, title=title, base=base)
        if head is not None:
            self.repo.save_page_state(key, statements_hash=value, published_revision=head)
