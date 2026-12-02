from __future__ import annotations

from collections import Counter
from typing import Any

from src.brain_pages.assign import GENERAL_AREA, assign_items, has_enough_items, off_subject
from src.brain_pages.audience import Audience, audience_tag
from src.brain_pages.naming import (
    GENERAL_PAGE_SLUG,
    Ref,
    area_slug,
    humanize,
    is_general_page,
    is_home,
    parse_ref,
    subject_of,
    tag_of,
)
from src.brain_pages.restructure import FAILED, apply_restructure, record_restructure

GENERAL_TITLE = "General"


def _by_function() -> bool:
    from src.corporate_memory.autopilot import autopilot_on

    return autopilot_on()


class Bucket:
    def __init__(
        self,
        *,
        repo: Any,
        audience: Audience,
        item_ids: list[str],
        items: dict[str, dict],
        before: dict[str, str],
        requests: list[str],
        extractor: Any,
        sections: dict[str, str] | None = None,
        requested_by: str | None = None,
        regroup: bool = False,
    ) -> None:
        self.repo = repo
        self.audience = audience
        self.tag = audience_tag(audience)
        self.item_ids = sorted(item_ids)
        self.items = items
        self.before = before
        self.sections = sections or {}
        self.subjects: dict[str, str] = {}
        self.requests = requests
        self.requested_by = requested_by
        self.regroup = regroup
        self.extractor = extractor
        self.titles: dict[Ref, str] = {}
        self.area_titles: dict[str, str] = {GENERAL_AREA: GENERAL_TITLE}
        self.intended: dict[Ref, str] = {}
        self.model_titles: dict[Ref, str] = {}
        self.model_area_titles: dict[str, str] = {}
        self.carry: dict[Ref, Ref] = {}
        self.asked = False
        self.failed = False
        self.refiled = 0

    def place(self) -> int:
        logical = self._load()
        if self.regroup:
            self._tidy(logical)
        result = assign_items(
            [self.items[i] for i in self.item_ids],
            existing=dict(logical),
            structure=self._structure(logical),
            structure_requests=self.requests,
            extractor=self.extractor,
            by_function=_by_function(),
            regroup=self.regroup,
        )
        self.asked = result.asked
        self.failed = self.failed or result.failed
        for new in result.new_topics:
            key = (new["area"], new["topic"])
            self.model_titles.setdefault(key, new["topic_title"])
            self.model_titles.setdefault((new["intended_area"], new["topic"]), new["topic_title"])
            if new["area"] != GENERAL_AREA:
                self.model_area_titles.setdefault(new["area"], new["area_title"])
            elif new["intended_area"] != GENERAL_AREA:
                self.intended[key] = new["intended_area"]
        logical.update(result.assigned)
        applied = []
        for row in result.restructures:
            done = apply_restructure(row, logical, self.items, self.carry, self.extractor, self.intended)
            if done is not None and done.get(FAILED):
                self.failed = True
                self.asked = False
            elif done is not None:
                applied.append(done)
        final = self._write(logical)
        by = self.requested_by if self.asked else None
        return sum(1 for done in applied if record_restructure(self.repo, done, self.subjects, final, by))

    def _tidy(self, logical: dict[str, Ref]) -> None:
        held: dict[Ref, list[str]] = {}
        for item_id, ref in sorted(logical.items()):
            held.setdefault(ref, []).append(item_id)
        for ref, ids in sorted(held.items()):
            if len(ids) < 2:
                continue
            title = self.titles.get(ref, humanize(ref[1]))
            found = off_subject(title, [self.items[i] for i in ids], self._extractor())
            if found is None:
                self.failed = True
                continue
            for item_id in found:
                del logical[item_id]
            self.refiled += len(found)

    def _extractor(self) -> Any:
        if self.extractor is None:
            from src.corporate_memory.llm_client import build_memory_extractor

            self.extractor = build_memory_extractor()
        return self.extractor

    def _load(self) -> dict[str, Ref]:
        topics = {t["id"]: t for t in self.repo.topics() if tag_of(t["area_slug"]) == self.tag}
        for row in self.repo.areas():
            if not is_home(row["slug"]) and tag_of(row["slug"]) == self.tag:
                self.area_titles.setdefault(subject_of(row["slug"]), row["title"])
        for topic in topics.values():
            key = (subject_of(topic["area_slug"]), topic["slug"])
            self.titles.setdefault(key, topic["title"])
            if topic.get("intended_area"):
                self.intended[key] = topic["intended_area"]
        by_ref = {(subject_of(t["area_slug"]), t["slug"]): t for t in topics.values()}
        logical: dict[str, Ref] = {}
        for item_id in self.item_ids:
            topic = topics.get(self.before.get(item_id) or "")
            if topic is None:
                continue
            ref = parse_ref(self.sections.get(item_id)) if is_general_page(topic) else None
            if is_general_page(topic) and ref is None:
                continue
            ref = ref or (subject_of(topic["area_slug"]), topic["slug"])
            logical[item_id] = ref
            subject = by_ref.get(ref)
            if subject is not None:
                self.subjects[item_id] = subject["id"]
        return logical

    def _structure(self, logical: dict[str, Ref]) -> list[dict]:
        rows = []
        for key, n in sorted(Counter(logical.values()).items()):
            row = {
                "area": key[0],
                "area_title": self.area_titles.get(key[0], humanize(key[0])),
                "topic": key[1],
                "topic_title": self.titles.get(key, humanize(key[1])),
                "items": n,
            }
            if key[0] == GENERAL_AREA and key in self.intended:
                row["intended_area"] = self.intended[key]
            row["item_titles"] = sorted(
                str(self.items[i].get("title") or "") for i, ref in logical.items() if ref == key and i in self.items
            )
            rows.append(row)
        return rows

    def _area_title(self, subject: str) -> str:
        if subject == GENERAL_AREA:
            return GENERAL_TITLE
        return self.model_area_titles.get(subject) or humanize(subject)

    def _topic_title(self, key: Ref, existing: dict[tuple[str, str], dict]) -> str:
        source = self.carry.get(key)
        if source is not None and source[1] == key[1]:
            row = existing.get((area_slug(source[0], self.audience), source[1]))
            if row is not None:
                return str(row["title"])
        return self.model_titles.get(key) or humanize(key[1])

    def _small(self, logical: dict[str, Ref]) -> set[Ref]:
        held: dict[Ref, list[dict]] = {}
        for item_id, ref in logical.items():
            held.setdefault(ref, []).append(self.items[item_id])
        return {ref for ref, items in held.items() if not has_enough_items(items)}

    def _area(self, areas: dict[str, dict], subject: str) -> str:
        where = area_slug(subject, self.audience)
        row = areas.get(where)
        if row is None or row.get("retired_at"):
            areas[where] = self.repo.upsert_area(
                slug=where, title=self._area_title(subject), audience_key=self.audience.key
            )
        return where

    def _general(self, existing: dict[tuple[str, str], dict], areas: dict[str, dict]) -> dict:
        where = self._area(areas, GENERAL_AREA)
        topic = existing.get((where, GENERAL_PAGE_SLUG))
        if topic is None:
            topic = self.repo.upsert_topic(area_slug=where, slug=GENERAL_PAGE_SLUG, title=GENERAL_TITLE)
            existing[(where, GENERAL_PAGE_SLUG)] = topic
        return topic

    def _write(self, logical: dict[str, Ref]) -> dict[str, str]:
        existing = {(t["area_slug"], t["slug"]): t for t in self.repo.topics()}
        areas = {a["slug"]: a for a in self.repo.areas()}
        small = self._small(logical)
        final: dict[str, str] = {}
        for item_id, (subject, slug) in sorted(logical.items()):
            where = self._area(areas, subject)
            key = (subject, slug)
            intended = self.intended.get(key) if subject == GENERAL_AREA else None
            topic = existing.get((where, slug))
            if topic is None or topic.get("intended_area") != intended:
                title = topic["title"] if topic is not None else self._topic_title(key, existing)
                topic = self.repo.upsert_topic(area_slug=where, slug=slug, title=title, intended_area=intended)
                existing[(where, slug)] = topic
            if topic.get("moved_to_topic_id"):
                self.repo.set_topic_moved(topic["id"], None)
                topic["moved_to_topic_id"] = None
            shown, section = (self._general(existing, areas), f"{subject}/{slug}") if key in small else (topic, item_id)
            if self.before.get(item_id) != shown["id"] or self.sections.get(item_id, item_id) != section:
                self.repo.assign(item_id, shown["id"], section)
            final[item_id] = topic["id"]
        return final
