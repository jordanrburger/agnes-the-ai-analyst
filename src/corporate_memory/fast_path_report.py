from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from src.corporate_memory.fast_path import load_head

LEARNING_KINDS = ("user_corrected", "user_taught")
MATCH_OVERLAP = 0.6
SAME_PASS = timedelta(seconds=90)


def _words(text: Any) -> set[str]:
    return {w for w in str(text or "").lower().split() if len(w) > 2}


def _same(a: dict, b: dict) -> bool:
    if a.get("kind") != b.get("kind"):
        return False
    left, right = _words(a.get("subject")), _words(b.get("subject"))
    if not left or not right:
        return left == right
    return len(left & right) / len(left | right) >= MATCH_OVERLAP


def compare(fast: list[dict], normal: list[dict]) -> dict[str, int]:
    unmatched = list(normal)
    both = 0
    for signal in fast:
        hit = next((n for n in unmatched if _same(signal, n)), None)
        if hit is not None:
            unmatched.remove(hit)
            both += 1
    return {"both": both, "fast_only": len(fast) - both, "normal_only": len(unmatched)}


def _later_full_analysis(analysed_at: datetime, extracted: datetime | None, fast_passes: list[dict]) -> bool:
    if not isinstance(extracted, datetime) or extracted <= analysed_at + SAME_PASS:
        return False
    return not any(
        isinstance(p.get("analysed_at"), datetime) and abs(extracted - p["analysed_at"]) <= SAME_PASS
        for p in fast_passes
    )


def _minutes(start: Any, end: Any) -> float | None:
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return None
    return round(max(0.0, (end - start).total_seconds()) / 60, 1)


def _median(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return round(median(present), 1) if present else None


def _percentile(values: list[int], share: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def _rate(hit: int, total: int) -> float | None:
    return round(hit / total, 3) if total else None


def _catch(threads: dict, positives: set) -> dict[str, Any]:
    seen = positives & {key for key, thread in threads.items() if thread["best"] is not None}
    caught = sum(1 for key in seen if threads[key]["flagged"])
    return {"conversations_with_learning": len(seen), "caught": caught, "catch_rate": _rate(caught, len(seen))}


def _proposal_outcomes(ids: list[str]) -> dict[str, Any]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    repo = improvement_proposals_repo()
    statuses: Counter[str] = Counter()
    for proposal_id in ids:
        row = repo.get(proposal_id, reader=MemoryReader.organisation())
        if row is not None:
            statuses[str(row.get("status"))] += 1
    return dict(statuses)


def build(
    decisions: list[dict],
    learning: list[dict],
    *,
    cutoffs: dict[float, float],
    cost_usd: float,
    proposal_statuses: dict[str, int],
    extracted_at: dict[tuple[str, str], datetime] | None = None,
    head_version: str | None = None,
) -> dict[str, Any]:
    threads: dict[tuple[str, str], dict[str, Any]] = {}
    skipped: Counter[str] = Counter()
    latencies: list[int] = []
    for row in decisions:
        key = (row["source"], row["thread_id"])
        thread = threads.setdefault(
            key,
            {
                "flagged": False,
                "best": None,
                "best_current": None,
                "languages": Counter(),
                "analysed": [],
                "first": row["decided_at"],
            },
        )
        if row.get("skipped_reason"):
            skipped[row["skipped_reason"]] += 1
        if row.get("latency_ms") is not None:
            latencies.append(int(row["latency_ms"]))
        if row.get("language"):
            thread["languages"][row["language"]] += 1
        if row.get("score") is not None:
            thread["best"] = max(thread["best"] or 0.0, float(row["score"]))
            if head_version is None or row.get("head_version") == head_version:
                thread["best_current"] = max(thread["best_current"] or 0.0, float(row["score"]))
        if row.get("flagged"):
            thread["flagged"] = True
        if row.get("analysed_at") is not None and row.get("analysis_status") != "covered":
            thread["analysed"].append(row)
    signals_by_thread: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for signal in learning:
        signals_by_thread[(signal["source"], signal["thread_id"])].append(signal)
    positives = set(signals_by_thread)

    by_source: dict[str, dict] = defaultdict(dict)
    by_language: dict[str, dict] = defaultdict(dict)
    for key, thread in threads.items():
        by_source[key[0]][key] = thread
        language = thread["languages"].most_common(1)[0][0] if thread["languages"] else "unknown"
        by_language[language][key] = thread

    comparison = Counter({"both": 0, "fast_only": 0, "normal_only": 0, "no_later_analysis": 0})
    flagged_analysed = useful = 0
    to_analysed: list[float | None] = []
    to_proposal: list[float | None] = []
    for key, thread in threads.items():
        for row in thread["analysed"]:
            flagged_analysed += 1
            fast = [s for s in (row.get("fast_signals") or []) if s.get("kind") in LEARNING_KINDS]
            useful += bool(fast)
            to_analysed.append(_minutes(row["decided_at"], row["analysed_at"]))
            to_proposal.append(_minutes(row["decided_at"], row.get("improved_at")))
            if not _later_full_analysis(row["analysed_at"], (extracted_at or {}).get(key), thread["analysed"]):
                comparison["no_later_analysis"] += 1
                continue
            later = [
                {"kind": s["signal_kind"], "subject": s.get("subject")}
                for s in signals_by_thread.get(key, [])
                if isinstance(s.get("created_at"), datetime) and s["created_at"] > row["analysed_at"]
            ]
            comparison.update(compare(fast, later))

    scored = [t for t in threads.values() if t["best_current"] is not None]
    seen = positives & {key for key, thread in threads.items() if thread["best_current"] is not None}
    what_if = []
    for target, cutoff in sorted(cutoffs.items()):
        flagged = {k for k, t in threads.items() if t["best_current"] is not None and t["best_current"] >= cutoff}
        what_if.append(
            {
                "catch_target": target,
                "conversations_analysed_early": _rate(len(flagged), len(scored)),
                "catch_rate": _rate(len(seen & flagged), len(seen)),
            }
        )

    return {
        "turns_scored": sum(1 for r in decisions if r.get("score") is not None),
        "turns_flagged": sum(1 for r in decisions if r.get("flagged")),
        "turns_skipped": dict(skipped),
        "conversations_scored": len(scored),
        "conversations_flagged": sum(1 for t in threads.values() if t["flagged"]),
        **_catch(threads, positives),
        "catch_by_source": {source: _catch(group, positives) for source, group in sorted(by_source.items())},
        "catch_by_language": {lang: _catch(group, positives) for lang, group in sorted(by_language.items())},
        "early_analyses": flagged_analysed,
        "early_analyses_with_learning": useful,
        "precision": _rate(useful, flagged_analysed),
        "comparison": dict(comparison),
        "median_minutes_to_analysis": _median(to_analysed),
        "median_minutes_to_proposal": _median(to_proposal),
        "proposal_statuses": proposal_statuses,
        "cost_usd": round(cost_usd, 4),
        "latency_ms_p50": _percentile(latencies, 0.5),
        "latency_ms_p95": _percentile(latencies, 0.95),
        "what_if": what_if,
    }


def fast_path_report(*, days: int, now: datetime) -> dict[str, Any] | None:
    from app.switches import switch_value
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import fast_path_decisions_repo, llm_calls_repo, memory_signals_repo

    since = now - timedelta(days=days)
    decisions = fast_path_decisions_repo().since(since)
    on = bool(switch_value("brain_fast_path"))
    if not decisions and not on:
        return None
    learning = memory_signals_repo().analysis_signals_since(
        since=since, kinds=LEARNING_KINDS, reader=MemoryReader.organisation()
    )
    job_ids = sorted({str(r["job_id"]) for r in decisions if r.get("job_id")})
    proposal_ids = sorted({str(p) for r in decisions for p in (r.get("proposal_ids") or [])})
    from src.ingest.embeddings import builtin_model_name

    head = load_head(builtin_model_name())
    report = build(
        decisions,
        learning,
        cutoffs=head.cutoffs if head is not None else {},
        cost_usd=sum(llm_calls_repo().cost_usd_by_job(job_ids, since=since).values()),
        proposal_statuses=_proposal_outcomes(proposal_ids),
        extracted_at=_extracted_at({(r["source"], r["thread_id"]) for r in decisions if r.get("analysed_at")}),
        head_version=head.version if head is not None else None,
    )
    return {"enabled": on, "head_version": head.version if head is not None else None, **report}


def _extracted_at(keys: set[tuple[str, str]]) -> dict[tuple[str, str], datetime]:
    from src.repositories import session_facets_repo

    repo = session_facets_repo()
    out: dict[tuple[str, str], datetime] = {}
    for source in {source for source, _ in keys}:
        rows = repo.rows_for_threads(source, [thread for s, thread in keys if s == source])
        for thread, row in rows.items():
            if isinstance(row.get("extracted_at"), datetime):
                out[(source, thread)] = row["extracted_at"]
    return out


def daily_rows(decisions: list[dict], learning: list[dict], cost_by_job: dict[str, float]) -> list[dict[str, Any]]:
    groups: dict[tuple[Any, str, str], list[dict]] = defaultdict(list)
    for row in decisions:
        day = row["decided_at"].date()
        groups[(day, row["source"], row.get("language") or "unknown")].append(row)
    rows = []
    for (day, source, language), group in sorted(groups.items()):
        summary = build(group, learning, cutoffs={}, cost_usd=0.0, proposal_statuses={})
        cost = sum(
            cost_by_job.get(str(r.get("job_id")), 0.0)
            for r in group
            if r.get("analysed_at") is not None and r.get("analysis_status") != "covered"
        )
        rows.append(
            {
                "day": day.isoformat(),
                "source": source,
                "language": language,
                "turns_scored": summary["turns_scored"],
                "turns_flagged": summary["turns_flagged"],
                "conversations_scored": summary["conversations_scored"],
                "conversations_flagged": summary["conversations_flagged"],
                "conversations_with_learning": summary["conversations_with_learning"],
                "caught": summary["caught"],
                "early_analyses": summary["early_analyses"],
                "early_analyses_with_learning": summary["early_analyses_with_learning"],
                "cost_micro_usd": round(cost * 1_000_000),
                "median_seconds_to_analysis": (
                    None
                    if summary["median_minutes_to_analysis"] is None
                    else round(summary["median_minutes_to_analysis"] * 60)
                ),
            }
        )
    return rows


def fast_path_daily(*, since: datetime) -> list[dict[str, Any]]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import fast_path_decisions_repo, llm_calls_repo, memory_signals_repo

    decisions = fast_path_decisions_repo().since(since)
    if not decisions:
        return []
    learning = memory_signals_repo().analysis_signals_since(
        since=since, kinds=LEARNING_KINDS, reader=MemoryReader.organisation()
    )
    job_ids = sorted({str(r["job_id"]) for r in decisions if r.get("job_id")})
    return daily_rows(decisions, learning, llm_calls_repo().cost_usd_by_job(job_ids, since=since))
