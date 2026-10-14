from __future__ import annotations

import hashlib
import json
import math
import random
import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import yaml

from scripts.eval.prompts import Prompt

NEAR_THRESHOLD = 0.6
NEAR_MISS_FLOOR = 0.4
FOLLOW_UP = re.compile(r"^(and|also|what about|same|now|ok|okay|then)\b", re.IGNORECASE)
MIN_WORDS = 4
EXCLUDED = "exclude"
PROBE = "probe"
PROBE_STRATUM = "access-probe"
MAX_SINCE_MINUTES = 525600
PAGE_SIZE = 200
MAX_OFFSET = 50000
_WORD = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Candidate:
    id: str
    session_ref: str
    asker: str
    asked_at: str
    text: str
    stratum: str = ""


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def similarity(a: str, b: str) -> float:
    mine, theirs = _words(a), _words(b)
    union = mine | theirs
    return len(mine & theirs) / len(union) if union else 0.0


def closest(text: str, others: Iterable[str]) -> tuple[float, str | None]:
    best: tuple[float, str | None] = (0.0, None)
    for other in others:
        score = similarity(text, other)
        if score > best[0]:
            best = (score, other)
    return best


def is_near(text: str, exclusions: Iterable[str], threshold: float = NEAR_THRESHOLD) -> bool:
    return closest(text, exclusions)[0] >= threshold


def _asker_ref(username: str) -> str:
    return hashlib.sha256(username.encode()).hexdigest()[:12]


def _parse(ts: str) -> datetime:
    parsed = datetime.fromisoformat(ts)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def build_pool(
    sessions: Sequence[dict],
    *,
    after: datetime,
    exclusions: Sequence[str],
    exclude_users: set[str],
    stats: dict[str, Any] | None = None,
) -> list[Candidate]:
    dropped = {"excluded_user": 0, "before_freeze": 0, "no_question": 0, "too_short_or_follow_up": 0}
    dropped |= {"near_exclusion": 0, "near_duplicate": 0}
    near_misses: list[dict[str, Any]] = []
    kept: list[Candidate] = []
    seen: list[str] = []
    for row in sorted(sessions, key=lambda r: r["started_at"]):
        text = (row.get("question") or "").strip()
        if row["username"] in exclude_users:
            dropped["excluded_user"] += 1
            continue
        if _parse(row["started_at"]) <= after:
            dropped["before_freeze"] += 1
            continue
        if not text:
            dropped["no_question"] += 1
            continue
        if len(text.split()) < MIN_WORDS or FOLLOW_UP.match(text):
            dropped["too_short_or_follow_up"] += 1
            continue
        score, match = closest(text, exclusions)
        if score >= NEAR_THRESHOLD:
            dropped["near_exclusion"] += 1
            continue
        if is_near(text, seen):
            dropped["near_duplicate"] += 1
            continue
        seen.append(text)
        kept.append(
            Candidate(
                id=f"C{len(kept) + 1:03d}",
                session_ref=row["session_file"],
                asker=_asker_ref(row["username"]),
                asked_at=row["started_at"],
                text=text,
            )
        )
        if score >= NEAR_MISS_FLOOR:
            near_misses.append({"id": kept[-1].id, "similarity": round(score, 3), "closest_exclusion": match})
    if stats is not None:
        stats["dropped"] = dropped
        stats["kept"] = len(kept)
        stats["near_misses"] = near_misses
    return kept


def draw(pool: Sequence[Candidate], *, n: int, min_per_stratum: int, seed: int) -> list[Candidate]:
    rng = random.Random(seed)
    by_stratum: dict[str, list[Candidate]] = {}
    for c in pool:
        if not c.stratum:
            raise ValueError(f"{c.id} has no stratum; label every pool entry before drawing")
        if c.stratum in (EXCLUDED, PROBE):
            continue
        by_stratum.setdefault(c.stratum, []).append(c)
    if min_per_stratum * len(by_stratum) > n:
        raise ValueError(f"{len(by_stratum)} strata x {min_per_stratum} each exceeds n={n}")
    picked: list[Candidate] = []
    for stratum in sorted(by_stratum):
        members = sorted(by_stratum[stratum], key=lambda c: c.id)
        if len(members) < min_per_stratum:
            raise ValueError(f"stratum {stratum!r} has {len(members)} candidates, needs {min_per_stratum}")
        picked += rng.sample(members, min_per_stratum)
    rest = sorted((c for group in by_stratum.values() for c in group if c not in picked), key=lambda c: c.id)
    if len(rest) < n - len(picked):
        raise ValueError(f"pool has {len(picked) + len(rest)} drawable candidates, needs {n}")
    picked += rng.sample(rest, n - len(picked))
    return [replace(c, id=f"H{i + 1:02d}") for i, c in enumerate(sorted(picked, key=lambda c: c.id))]


def probes(pool: Sequence[Candidate]) -> list[Candidate]:
    marked = sorted((c for c in pool if c.stratum == PROBE), key=lambda c: c.id)
    return [replace(c, id=f"P{i + 1:02d}", stratum=PROBE_STRATUM) for i, c in enumerate(marked)]


def write_forms(drawn: Sequence[Candidate], out_dir: Path) -> None:
    forms = out_dir / "forms"
    forms.mkdir(parents=True, exist_ok=True)
    for c in drawn:
        form = {
            "id": c.id,
            "stratum": c.stratum,
            "question": c.text,
            "must_contain": [],
            "must_not_contain": [],
            "notes": "",
        }
        (forms / f"{c.id}.yaml").write_text(yaml.safe_dump(form, sort_keys=False, allow_unicode=True))
    (out_dir / "questions.yaml").write_text(
        yaml.safe_dump(
            [{"id": c.id, "stratum": c.stratum, "question": c.text} for c in drawn], sort_keys=False, allow_unicode=True
        )
    )


def write_pool(pool: Sequence[Candidate], out_dir: Path, log: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pool.yaml").write_text(yaml.safe_dump([asdict(c) for c in pool], sort_keys=False, allow_unicode=True))
    (out_dir / "sampling_log.json").write_text(json.dumps(log, indent=2, sort_keys=True))


def read_pool(path: Path) -> list[Candidate]:
    rows = yaml.safe_load(path.read_text()) or []
    return [Candidate(**{k: ("" if v is None else str(v)) for k, v in row.items()}) for row in rows]


def load_exclusions(path: Path) -> list[str]:
    data = yaml.safe_load(path.read_text())
    if isinstance(data, dict):
        data = next((v for v in data.values() if isinstance(v, list)), [])
    out: list[str] = []
    for item in data or []:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            text = item.get("prompt") or item.get("question") or item.get("text")
            if isinstance(text, str):
                out.append(text)
    return out


def first_user_question(events: Sequence[dict]) -> str | None:
    for event in events:
        if event.get("kind") != "text" or event.get("role") != "user" or event.get("is_meta"):
            continue
        text = event.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
    return None


def since_minutes(after: datetime, now: datetime) -> int:
    minutes = math.ceil((now - after).total_seconds() / 60) + 1
    if minutes > MAX_SINCE_MINUTES:
        raise ValueError(f"--after {after.date()} is more than a year back; the sessions API reads one year at most")
    return max(minutes, 1)


def _segments(row: dict) -> tuple[str, str]:
    session_file = str(row.get("session_file") or "")
    directory, _, name = session_file.rpartition("/")
    return (row.get("session_dir") or directory or row["username"]), name


def fetch_sessions(client: httpx.Client, *, after: datetime, now: datetime, stats: dict[str, Any]) -> list[dict]:
    params: dict[str, Any] = {
        "source": "chat",
        "since_minutes": since_minutes(after, now),
        "anchor": "started",
        "sort": "started_at:asc",
        "limit": PAGE_SIZE,
    }
    rows: list[dict] = []
    offset: int | None = 0
    while offset is not None:
        resp = client.get("/api/admin/sessions/list", params=params | {"offset": offset})
        resp.raise_for_status()
        body = resp.json()
        rows += body.get("rows") or []
        offset = body.get("next_offset")
        if offset is not None and offset > MAX_OFFSET:
            stats["list_truncated_at"] = len(rows)
            offset = None
    sessions: list[dict] = []
    unreadable: list[str] = []
    for row in rows:
        if not row.get("started_at") or not row.get("session_file"):
            unreadable.append(str(row.get("session_file") or ""))
            continue
        directory, name = _segments(row)
        resp = client.get(f"/api/admin/sessions/{quote(directory, safe='')}/{quote(name, safe='')}/transcript")
        if resp.status_code != 200:
            unreadable.append(f"{directory}/{name}: HTTP {resp.status_code}")
            continue
        question = first_user_question(resp.json().get("events") or [])
        sessions.append(
            {
                "username": row.get("username") or directory,
                "session_file": row["session_file"],
                "started_at": row["started_at"],
                "question": question,
            }
        )
    stats["sessions_listed"] = len(rows)
    stats["sessions_read"] = len(sessions)
    stats["unreadable"] = unreadable
    return sessions


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_heldout_prompts(path: Path) -> list[Prompt]:
    rows = yaml.safe_load(path.read_text()) or []
    prompts = [
        Prompt(
            id=str(row["id"]),
            category=str(row.get("stratum") or ""),
            service_line="",
            text=str(row["question"]),
            tests="",
            why_baselines_struggle="",
            traps="",
            key_elements="",
            source_ref="",
            gradeable=True,
            built_by="",
            date_built="",
        )
        for row in rows
    ]
    ids = [p.id for p in prompts]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path} repeats a question id")
    return prompts
