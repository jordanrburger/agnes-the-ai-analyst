from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

LEAD_SKIP = frozenset({"we", "our", "the", "a", "an", "all", "every", "any"})
TAIL_SKIP = frozenset(
    {"a", "an", "the", "is", "are", "means", "mean", "starts", "start", "follows", "follow", "excludes"}
    | {"includes", "need", "needs", "uses", "use", "in", "on", "of", "for", "per", "trip"}
)
VERBS = frozenset(
    {"is", "are", "means", "mean", "starts", "start", "follows", "follow", "excludes", "includes", "need"}
    | {"needs", "uses", "use", "come", "comes", "caused", "finishes", "launched", "live", "lives"}
    | {"rotate", "rotates"}
)
MEASURE_WORDS = frozenset(
    {"monthly", "weekly", "daily", "annual", "annualized", "annualised", "quarterly", "yearly", "rate"}
    | {"ratio", "count", "number", "total", "average", "avg", "mean", "median", "percent", "share"}
)
GENERIC_WORDS = (
    MEASURE_WORDS
    | {"revenue", "value", "customer", "account", "deal", "of", "and", "the", "&"}
    | {
        "time",
        "cost",
        "days",
        "length",
        "active",
    }
)
FAMILY_MIN = 3
ORG_WIDE = "Organization-wide"
_ACRONYM = re.compile(r"^[A-Z0-9&]{2,5}$")
_WORD = re.compile(r"[^\w&\s]+", re.UNICODE)


@dataclass(frozen=True)
class Definition:
    key: str
    kind: str
    name: str
    synonyms: tuple[str, ...] = ()
    category: str | None = None
    see_also: tuple[str, ...] = ()
    term_id: str | None = None


@dataclass(frozen=True)
class Decision:
    id: str
    title: str
    area: str | None
    settles: tuple[str, ...] = ()


@dataclass(frozen=True)
class Memory:
    id: str
    title: str
    area: str | None
    conflicts_with: tuple[str, ...] = ()
    settled_by: str | None = None


@dataclass(frozen=True)
class Area:
    name: str
    slug: str


@dataclass
class TopicShape:
    id: str
    name: str
    area: str | None
    family: bool
    definitions: list[str] = field(default_factory=list)
    answers: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    memory: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)


def words(text: str) -> list[str]:
    return [w for w in _WORD.sub(" ", re.sub(r"[_-]+", " ", text)).split() if w]


def singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def norm(text: str) -> list[str]:
    return [singular(w.lower()) for w in words(text)]


def slug_of(name: str) -> str:
    return "-".join(w.lower() for w in words(name.replace("&", " and ").replace("%", " percent "))) or "topic"


def area_for(category: str | None, areas: Sequence[Area]) -> str | None:
    if not category:
        return None
    parts = [p for p in re.split(r"[_\s-]+", category.lower()) if p]
    whole = "-".join(parts)
    for a in areas:
        if a.slug == whole or a.name.lower() == " ".join(parts):
            return a.name
    for a in areas:
        if a.slug == parts[0] or a.name.lower() == parts[0]:
            return a.name
    return None


def _names(d: Definition) -> list[str]:
    out: list[str] = []
    for raw in (d.name, *d.synonyms):
        raw = raw.strip()
        if not raw:
            continue
        inner = re.match(r"^(.*?)\s*\((.+)\)\s*$", raw)
        out.extend([inner.group(1), inner.group(2)] if inner else [raw])
    return list(dict.fromkeys(n.strip() for n in out if n.strip()))


@dataclass
class _Matcher:
    topic: int
    original: str
    tokens: list[str]
    acronym: bool
    area: str | None = None
    guarded: bool = False


def _span(title: str, m: _Matcher) -> tuple[int, int] | None:
    raw = words(title)
    tokens = [singular(w.lower()) for w in raw]
    n = len(m.tokens)
    for i in range(len(tokens) - n + 1):
        if tokens[i : i + n] == m.tokens and (not m.acronym or raw[i] == m.original):
            return i, i + n
    return None


def _match(title: str, matchers: Sequence[_Matcher], area: str | None = None) -> list[int]:
    spans: list[tuple[int, tuple[int, int]]] = []
    for m in matchers:
        if m.guarded and m.area != area:
            continue
        span = _span(title, m)
        if span:
            spans.append((m.topic, span))
    kept = [
        (t, s)
        for t, s in spans
        if not any(o != t and os[0] <= s[0] and os[1] >= s[1] and os[1] - os[0] > s[1] - s[0] for o, os in spans)
    ]
    return list(dict.fromkeys(t for t, _ in kept))


def _lead_key(title: str) -> str | None:
    head = [w for w in norm(title) if w not in LEAD_SKIP][:2]
    return " ".join(head) if len(head) == 2 else None


def _bare(token: str) -> str:
    return singular(re.sub(r"[^\w&%]+", "", token.lower()))


def common_name(titles: Sequence[str]) -> str:
    split = [t.split() for t in titles]
    first = split[0] if split else []
    n = 0
    while n < len(first) and all(len(w) > n and _bare(w[n]) == _bare(first[n]) for w in split):
        n += 1
    name = first[:n]
    verb = next((i for i, w in enumerate(name) if i > 0 and _bare(w) in VERBS), -1)
    if verb > 0:
        name = name[:verb]
    while len(name) > 1 and _bare(name[-1]) in TAIL_SKIP:
        name = name[:-1]
    if not name:
        name = first[:3]
    text = re.sub(r"[,;:.]+$", "", " ".join(name))
    return text[:1].upper() + text[1:]


class _Union:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        p = self.parent.get(x, x)
        if p == x:
            return x
        root = self.find(p)
        self.parent[x] = root
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


@dataclass
class _Group:
    rows: list[Definition]
    names: list[str]
    title: str | None = None
    area: str | None = None


def _majority(values: Iterable[str | None]) -> str | None:
    counts = Counter(v for v in values if v)
    return counts.most_common(1)[0][0] if counts else None


def _anchor_groups(anchors: Sequence[Definition], areas: Sequence[Area]) -> list[_Group]:
    groups: list[_Group] = []
    by_key: dict[str, int] = {}
    for d in anchors:
        names = _names(d)
        keys = [" ".join(norm(n)) for n in names]
        at = next((by_key[k] for k in keys if k in by_key), None)
        if at is None:
            groups.append(_Group([], []))
            at = len(groups) - 1
        groups[at].rows.append(d)
        groups[at].names.extend(names)
        for k in keys:
            by_key.setdefault(k, at)

    for i in range(len(groups) - 1, -1, -1):
        group = groups[i]
        if any(r.kind == "term" for r in group.rows):
            continue
        own = norm(group.rows[0].name)

        def is_measure_of(other: _Group, own: list[str] = own) -> bool:
            for term in (r for r in other.rows if r.kind == "term"):
                t = norm(term.name)
                rest = [w for w in own if w not in t]
                if all(w in own for w in t) and rest and all(w in MEASURE_WORDS for w in rest):
                    return True
            return False

        into = next((j for j, other in enumerate(groups) if j != i and is_measure_of(other)), -1)
        if into < 0:
            continue
        groups[into].rows.extend(group.rows)
        groups[into].names.extend(group.names)
        del groups[i]

    def family_words(group: _Group) -> set[str]:
        return {
            w for r in group.rows for w in norm(re.sub(r"\(.*\)", "", r.name)) if len(w) > 3 and w not in GENERIC_WORDS
        }

    holders: dict[str, list[int]] = {}
    for i, group in enumerate(groups):
        for w in family_words(group):
            holders.setdefault(w, []).append(i)
    taken: set[int] = set()
    drop: set[int] = set()

    def home(group: _Group) -> str | None:
        return _majority(area_for(r.category, areas) or r.category for r in group.rows)

    for word, at in sorted(holders.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        free = [i for i in at if i not in taken]
        if len(at) < FAMILY_MIN or len(free) < FAMILY_MIN:
            continue
        by_home: dict[str | None, list[int]] = {}
        for i in free:
            by_home.setdefault(home(groups[i]), []).append(i)
        loose = by_home.pop(None, [])
        free = sorted(max(by_home.values(), key=len, default=[]) + loose)
        if len(free) < FAMILY_MIN:
            continue
        target = groups[free[0]]
        for i in free[1:]:
            target.rows.extend(groups[i].rows)
            target.names.extend(groups[i].names)
            drop.add(i)
        target.title = word[:1].upper() + word[1:]
        target.area = next((a for a in (area_for(r.category, areas) for r in target.rows) if a), None)
        taken.update(free)
    return [g for i, g in enumerate(groups) if i not in drop]


def build_topics(
    definitions: Sequence[Definition],
    decisions: Sequence[Decision],
    memory: Sequence[Memory],
    areas: Sequence[Area] = (),
) -> list[TopicShape]:
    anchors = [d for d in definitions if d.kind != "query"]
    answers = [d for d in definitions if d.kind == "query"]
    groups = _anchor_groups(anchors, areas)

    matchers: list[_Matcher] = []
    for t, g in enumerate(groups):
        for original in dict.fromkeys(g.names):
            matchers.append(_Matcher(t, original, norm(original), bool(_ACRONYM.match(original))))
        if g.title:
            matchers.append(_Matcher(t, g.title, norm(g.title), False, g.area, True))

    items: list[tuple[str, str, str | None]] = [
        *((f"d:{d.id}", d.title, d.area) for d in decisions),
        *((f"m:{m.id}", m.title, m.area) for m in memory),
    ]
    mem_ids = {m.id for m in memory}
    dec_ids = {d.id for d in decisions}
    union = _Union()
    for d in decisions:
        for s in d.settles:
            if s in mem_ids:
                union.union(f"d:{d.id}", f"m:{s}")
    for m in memory:
        for c in m.conflicts_with:
            if c in mem_ids:
                union.union(f"m:{m.id}", f"m:{c}")
        if m.settled_by and m.settled_by in dec_ids:
            union.union(f"d:{m.settled_by}", f"m:{m.id}")

    direct = {iid: _match(title, matchers, area) for iid, title, area in items}
    leads: dict[str, str] = {}
    for iid, title, _ in items:
        if direct[iid]:
            continue
        key = _lead_key(title)
        if not key:
            continue
        if key in leads:
            union.union(leads[key], iid)
        else:
            leads[key] = iid

    cluster_topics: dict[str, list[int]] = {}
    clusters: dict[str, list[tuple[str, str]]] = {}
    for iid, title, _ in items:
        root = union.find(iid)
        cluster_topics[root] = list(dict.fromkeys([*cluster_topics.get(root, []), *direct[iid]]))
        clusters.setdefault(root, []).append((iid, title))

    extra: list[str] = []
    extra_of: dict[str, int] = {}
    for root, members in clusters.items():
        if cluster_topics.get(root):
            continue
        if len(members) < 2 and not any(iid.startswith("d:") for iid, _ in members):
            continue
        name = common_name([title for _, title in members])
        lead = " ".join(norm(name))
        anchor = next((i for i, g in enumerate(groups) if any(" ".join(norm(n)).startswith(lead) for n in g.names)), -1)
        if anchor >= 0 and len(lead.split()) >= 2:
            cluster_topics[root] = [anchor]
            continue
        extra_of[root] = len(groups) + len(extra)
        extra.append(name)

    count = len(groups) + len(extra)
    dec_of: list[list[Decision]] = [[] for _ in range(count)]
    mem_of: list[list[Memory]] = [[] for _ in range(count)]

    def targets(iid: str) -> list[int]:
        root = union.find(iid)
        found = cluster_topics.get(root) or []
        if found:
            return found
        return [extra_of[root]] if root in extra_of else []

    for d in decisions:
        for t in targets(f"d:{d.id}"):
            dec_of[t].append(d)
    for m in memory:
        for t in targets(f"m:{m.id}"):
            mem_of[t].append(m)
    answer_of: list[list[Definition]] = [[] for _ in range(count)]
    for a in answers:
        for t in _match(a.name, [m for m in matchers if not m.guarded]):
            answer_of[t].append(a)

    topics: list[TopicShape] = []
    for t in range(count):
        group = groups[t] if t < len(groups) else None
        defs = group.rows if group else []
        size = len(defs) + len(dec_of[t]) + len(mem_of[t]) + len(answer_of[t])
        if group is None and size < 2 and not dec_of[t]:
            continue
        primary = next((d for d in defs if d.kind == "metric"), defs[0] if defs else None)
        term = next((d for d in defs if d.kind == "term"), None)
        name = (group.title if group and group.title else None) or (term.name if term else None)
        name = name or (primary.name if primary else extra[t - len(groups)])
        area = (
            _majority(d.area for d in dec_of[t])
            or next((a for a in (area_for(d.category, areas) for d in defs) if a), None)
            or _majority(m.area for m in mem_of[t])
            or (ORG_WIDE if dec_of[t] else None)
        )
        topics.append(
            TopicShape(
                id=slug_of(name),
                name=name,
                area=area,
                family=bool(group and group.title),
                definitions=[d.key for d in defs],
                answers=[a.key for a in answer_of[t]],
                decisions=[d.id for d in dec_of[t]],
                memory=[m.id for m in mem_of[t]],
            )
        )

    _relate(topics, definitions)
    area_of = {t.name: t.area for t in topics}
    for topic in topics:
        if topic.area is None:
            topic.area = _majority(a for a in (area_of.get(n) for n in topic.related) if a and a != ORG_WIDE)
    seen: Counter[str] = Counter()
    for topic in topics:
        seen[topic.id] += 1
        if seen[topic.id] > 1:
            topic.id = f"{topic.id}-{seen[topic.id]}"
    id_of = {t.name: t.id for t in topics}
    for topic in topics:
        topic.related = [id_of[n] for n in topic.related if n in id_of]
    return topics


def _relate(topics: list[TopicShape], definitions: Sequence[Definition]) -> None:
    by_key = {d.key: d for d in definitions}
    topic_of_term: dict[str, TopicShape] = {}
    for topic in topics:
        for key in topic.definitions:
            d = by_key[key]
            if d.term_id:
                topic_of_term[d.term_id] = topic

    def significant(t: TopicShape) -> set[str]:
        return {w for w in norm(re.sub(r"\(.*\)", "", t.name)) if len(w) > 3 and w not in GENERIC_WORDS}

    sig = {id(t): significant(t) for t in topics}
    for topic in topics:
        found: list[TopicShape] = []
        for key in topic.definitions:
            for ref in by_key[key].see_also:
                other = topic_of_term.get(ref)
                if other is not None and other is not topic and other not in found:
                    found.append(other)
        for other in topics:
            if other is not topic and other not in found and sig[id(other)] & sig[id(topic)]:
                found.append(other)
        topic.related = [o.name for o in found[:6]]
    by_name = {t.name: t for t in topics}
    for topic in topics:
        for name in list(topic.related):
            other = by_name.get(name)
            if other is not None and topic.name not in other.related:
                other.related.append(topic.name)
    capped = {t.name: set(t.related[:8]) for t in topics}
    for topic in topics:
        topic.related = [name for name in topic.related[:8] if topic.name in capped.get(name, set())]


def _said_in(name: str, texts: Iterable[str]) -> bool:
    wanted = " ".join(norm(name))
    return bool(wanted) and any(wanted in " ".join(norm(t)) for t in texts)


def for_viewer(
    topics: Sequence[TopicShape],
    definitions: Sequence[Definition],
    decisions: Sequence[Decision],
    memory: Sequence[Memory],
    areas: Sequence[Area],
    *,
    definitions_seen: set[str],
    decisions_seen: set[str],
    memory_seen: set[str],
) -> list[TopicShape]:
    def_by = {d.key: d for d in definitions}
    dec_by = {d.id: d for d in decisions}
    mem_by = {m.id: m for m in memory}
    shown: list[TopicShape] = []
    by_old: dict[str, TopicShape] = {}
    for t in topics:
        defs = [def_by[k] for k in t.definitions if k in definitions_seen and k in def_by]
        answers = [def_by[k] for k in t.answers if k in definitions_seen and k in def_by]
        decs = [dec_by[i] for i in t.decisions if i in decisions_seen and i in dec_by]
        mems = [mem_by[i] for i in t.memory if i in memory_seen and i in mem_by]
        if not (defs or answers or decs or mems):
            continue
        texts = [
            *(n for d in [*defs, *answers] for n in (d.name, *d.synonyms)),
            *(d.title for d in decs),
            *(m.title for m in mems),
        ]
        name = t.name
        if not _said_in(name, texts):
            term = next((d for d in defs if d.kind == "term"), None)
            metric = next((d for d in defs if d.kind == "metric"), None)
            name = (
                (term.name if term else None)
                or (metric.name if metric else None)
                or (answers[0].name if answers else None)
                or common_name([*(d.title for d in decs), *(m.title for m in mems)])
            )
        area = (
            _majority(d.area for d in decs)
            or next((a for a in (area_for(d.category, areas) for d in defs) if a), None)
            or _majority(m.area for m in mems)
            or (ORG_WIDE if decs else None)
        )
        topic = TopicShape(
            id=t.id if name == t.name else slug_of(name),
            name=name,
            area=area,
            family=t.family,
            definitions=[d.key for d in defs],
            answers=[a.key for a in answers],
            decisions=[d.id for d in decs],
            memory=[m.id for m in mems],
            related=list(t.related),
        )
        by_old[t.id] = topic
        shown.append(topic)
    kept = {t.id: t for old, t in by_old.items() if t.id == old}
    for old, topic in list(by_old.items()):
        if topic.id == old:
            continue
        into = kept.setdefault(topic.id, topic)
        if into is topic:
            continue
        into.definitions = list(dict.fromkeys([*into.definitions, *topic.definitions]))
        into.answers = list(dict.fromkeys([*into.answers, *topic.answers]))
        into.decisions = list(dict.fromkeys([*into.decisions, *topic.decisions]))
        into.memory = list(dict.fromkeys([*into.memory, *topic.memory]))
        into.related = list(dict.fromkeys([*into.related, *topic.related]))
        into.family = into.family or topic.family
        into.area = into.area or topic.area
        by_old[old] = into
        shown.remove(topic)
    area_of = {t.id: t.area for t in shown}
    for topic in shown:
        topic.related = list(
            dict.fromkeys(
                by_old[r].id
                for r in topic.related
                if r in by_old and kept.get(by_old[r].id) is by_old[r] and by_old[r] is not topic
            )
        )
        if topic.area is None:
            topic.area = _majority(a for a in (area_of.get(r) for r in topic.related) if a and a != ORG_WIDE)
    return shown
