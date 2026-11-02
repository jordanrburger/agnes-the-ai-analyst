from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import httpx

from scripts.bench_memory import agnes, cost, locomo, longmemeval, scoring
from scripts.bench_memory.items import Item
from scripts.bench_memory.run import (
    ALL_ARMS,
    ARM_NAMES,
    CAPTURE_ARM,
    CAPTURE_DATASETS,
    E2E_ARMS,
    NOTEBOOK_ARMS,
    Settings,
    _answer_row,
    _e2e_questions,
    _item_dir,
    _segment,
    current_for,
    latest,
    read_jsonl,
    spend_records,
    verdict_key,
)


KEYWORD_SEARCH_ARM = "a2"
SEARCH_TOOL = "past_conversations_search"
NOTES_ARMS = (*NOTEBOOK_ARMS, *E2E_ARMS)


def _judged(rows: list[dict], key: str) -> list[dict]:
    return [r for r in rows if r.get(key) and (key == "j" or r[key]["label"] != "ERROR")]


def _accuracy(rows: list[dict], key: str = "j") -> float | None:
    rows = _judged(rows, key)
    return round(100 * sum(1 for r in rows if r[key]["correct"]) / len(rows), 1) if rows else None


def _interval(rows: list[dict], resamples: int = 1000, key: str = "j") -> list[float] | None:
    rows = _judged(rows, key)
    if len(rows) < 2:
        return None
    clusters: dict[Any, list[int]] = defaultdict(list)
    for row in rows:
        clusters[row.get("item_id")].append(1 if row[key]["correct"] else 0)
    groups = list(clusters.values()) if len(clusters) > 1 else [[outcome] for outcome in next(iter(clusters.values()))]
    rng = random.Random(0)
    means = []
    for _ in range(resamples):
        drawn = rng.choices(groups, k=len(groups))
        means.append(sum(map(sum, drawn)) / sum(map(len, drawn)))
    means.sort()
    return [round(100 * means[int(0.025 * resamples)], 1), round(100 * means[int(0.975 * resamples) - 1], 1)]


def _score(rows: list[dict]) -> dict[str, Any]:
    f1s = [r["f1"] for r in rows if r.get("f1") is not None]
    contexts = [r["context_chars"] for r in rows if r.get("context_chars") is not None]
    errored = sum(1 for r in rows if r.get("error") or r["j"]["label"] == "ERROR")
    strict_errored = sum(1 for r in rows if (r.get("strict") or {}).get("label") == "ERROR")
    strict_incomplete = errored + strict_errored if any(r.get("strict") for r in rows) else 0
    return {
        "n": len(rows),
        "j": None if errored else _accuracy(rows),
        "ci95": None if errored else _interval(rows),
        "incomplete": errored,
        "strict_n": len(_judged(rows, "strict")),
        "strict": None if strict_incomplete else _accuracy(rows, "strict"),
        "strict_ci95": None if strict_incomplete else _interval(rows, key="strict"),
        "strict_incomplete": strict_incomplete,
        "f1": round(100 * sum(f1s) / len(f1s), 1) if f1s else None,
        "judge_errors": sum(1 for r in rows if r["j"]["label"] == "ERROR"),
        "strict_errors": sum(1 for r in rows if (r.get("strict") or {}).get("label") == "ERROR"),
        "answer_errors": sum(1 for r in rows if r.get("error")),
        "mean_context_chars": round(sum(contexts) / len(contexts)) if contexts else None,
    }


def _subject(row: dict, owners: dict[str, tuple[str, str]]) -> str:
    owner, partner = owners[row["item_id"]]
    text = row["question"].lower()
    has_owner, has_partner = owner.lower() in text, partner.lower() in text
    if has_owner and not has_partner:
        return "about the notebook owner"
    if has_partner and not has_owner:
        return "about the conversation partner"
    return "about both or neither"


def _ingest_summary(settings: Settings, items: list[Item], arm: str) -> dict[str, Any]:
    by_dataset: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for item in items:
        directory = _item_dir(settings, arm, item)
        rows = read_jsonl(directory / "ingest.jsonl")
        if not rows:
            continue
        summary = by_dataset[item.dataset]
        summary["items"] += 1
        summary["frozen"] += 1 if (directory / "notebook.json").exists() else 0
        summary["failed_items"] += 1 if (directory / "failed.json").exists() else 0
        summary["sessions_ok"] += sum(1 for r in rows if r["status"] == "ok")
        summary["seconds"] += sum(r["seconds"] or 0 for r in rows)
        summary["cost_usd"] += sum(r["cost"]["cost_usd"] for r in rows) + _capture(directory).get("cost_usd", 0.0)
        if (directory / "notebook.json").exists():
            meta = json.loads((directory / "notebook.json").read_text())
            summary["notes"] += meta["active_notes"]
            summary["shadowed_notes"] += meta["shadowed_notes"]
        else:
            summary["notes"] += rows[-1]["notes_after"]
        for key, value in _capture(directory).items():
            if key != "cost_usd" and isinstance(value, int | float):
                summary[f"capture_{key}"] += value
    return {d: {k: round(v, 4) for k, v in s.items()} for d, s in by_dataset.items()}


def _capture(directory: Path) -> dict[str, Any]:
    path = directory / "capture.json"
    return json.loads(path.read_text()) if path.exists() else {}


def persist_cost(settings: Settings, ledger: cost.GenerationLedger | None) -> None:
    if ledger is None:
        return
    snapshot = ledger.drain()
    if not snapshot:
        return
    log = settings.run_dir / "harness_cost.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as handle:
        handle.write(json.dumps(snapshot) + "\n")


def _harness_cost(settings: Settings, ledger: cost.GenerationLedger | None) -> dict[str, dict[str, float]]:
    log = settings.run_dir / "harness_cost.jsonl"
    persist_cost(settings, ledger)
    totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for snapshot in read_jsonl(log):
        for purpose, row in snapshot.items():
            for key, value in row.items():
                totals[purpose][key] += value
    return {purpose: dict(row) for purpose, row in totals.items()}


def engine_models(settings: Settings, items: list[Item]) -> dict[str, int]:
    by_id = {item.item_id: item for item in items}
    rows = [
        r
        for path in sorted(settings.run_dir.glob("b*/items/*/*/ingest.jsonl"))
        if path.parent.name in {_segment(item_id) for item_id in by_id}
        for r in read_jsonl(path)
    ]
    rows += [
        r
        for arm in E2E_ARMS
        for r in latest(read_jsonl(settings.run_dir / arm / "answers.jsonl"))
        if r.get("item_id") in by_id and current_for(settings, arm, by_id[r["item_id"]], r)
    ]
    admin = agnes.Admin(settings.base_url, settings.admin_token) if settings.admin_token else None
    seen: Counter = Counter()
    for row in rows:
        seen.update(row.get("engine_models") or _session_models(admin, row.get("chat_session_id")))
    return dict(seen)


def _session_models(admin: agnes.Admin | None, session_id: str | None) -> list[str]:
    if admin is None or not session_id:
        return ["unrecorded"]
    try:
        calls = admin.session_calls(str(session_id))
    except httpx.HTTPError:
        return ["unrecorded"]
    if agnes.turn_failure(calls):
        return ["did not complete"]
    return agnes.turn_models(calls) or ["unrecorded"]


def build(settings: Settings, items: list[Item], ledger: cost.GenerationLedger | None) -> dict[str, Any]:
    owners = {item.item_id: (item.owner, item.partner) for item in items if item.dataset == "locomo"}
    item_ids = {item.item_id for item in items}
    current_rows: dict[str, list[dict]] = {}
    result: dict[str, Any] = {
        "tier": settings.tier,
        "answerer_model": settings.answerer_model,
        "judge_model": settings.judge_model,
        "engine_models": engine_models(settings, items),
        "judges": {
            "locomo_j": scoring.J_JUDGE_SOURCE,
            "locomo_strict": scoring.LME_JUDGE_SOURCE,
            "locomo_f1": scoring.F1_SOURCE,
            "longmemeval": scoring.LME_JUDGE_SOURCE,
        },
        "datasets": {
            "locomo": {"url": locomo.LOCOMO_URL, "sha256": locomo.LOCOMO_SHA256},
            "longmemeval": {"revision": longmemeval.REVISION, "variants": longmemeval.VARIANTS},
        },
        "items": Counter(item.dataset for item in items),
        "arms": {},
        "ingest": {},
        "e2e_cost_usd": {},
        "e2e_searched": {},
    }
    for arm in ALL_ARMS:
        by_id = {item.item_id: item for item in items}
        judged = latest(
            [
                r
                for r in read_jsonl(settings.run_dir / arm / "judged.jsonl")
                if r["item_id"] in by_id and current_for(settings, arm, by_id[r["item_id"]], r)
            ]
        )
        if not judged:
            continue
        judged += _unjudged(settings, items, arm, {r["question_id"] for r in judged})
        keys = {r["question_id"]: verdict_key(r) for r in judged}
        diagnosis = {
            r["question_id"]: r["outcome"]
            for r in read_jsonl(settings.run_dir / arm / "diagnosis.jsonl")
            if r.get("verdict_key") == keys.get(r["question_id"])
        }
        arm_result: dict[str, Any] = {}
        for dataset in ("locomo", "longmemeval"):
            rows = [r for r in judged if r["dataset"] == dataset]
            if not rows:
                continue
            headline = [r for r in rows if not (dataset == "locomo" and r["abstention"])]
            kinds: dict[str, list[dict]] = defaultdict(list)
            for row in rows:
                kinds[row["kind"]].append(row)
            entry: dict[str, Any] = {
                "headline": _score(headline),
                "by_kind": {kind: _score(group) for kind, group in sorted(kinds.items())},
            }
            if dataset == "locomo":
                subjects: dict[str, list[dict]] = defaultdict(list)
                for row in headline:
                    subjects[_subject(row, owners)].append(row)
                entry["by_subject"] = {s: _score(group) for s, group in sorted(subjects.items())}
                recalls = [r["evidence_recall"] for r in rows if r.get("evidence_recall") is not None]
                if recalls:
                    entry["evidence_recall_at_k"] = round(sum(recalls) / len(recalls), 3)
            outcomes = Counter(diagnosis[r["question_id"]] for r in headline if r["question_id"] in diagnosis)
            if outcomes:
                entry["outcomes"] = dict(outcomes)
            arm_result[dataset] = entry
        result["arms"][arm] = arm_result
        current_rows[arm] = judged
    for arm in NOTEBOOK_ARMS:
        summary = _ingest_summary(settings, items, arm)
        if summary:
            result["ingest"][arm] = summary
    by_id = {item.item_id: item for item in items}
    for arm in E2E_ARMS:
        e2e = [r for r in read_jsonl(settings.run_dir / arm / "answers.jsonl") if r["item_id"] in item_ids]
        if not e2e:
            continue
        result["e2e_cost_usd"][arm] = round(sum((r.get("cost") or {}).get("cost_usd", 0) for r in e2e), 4)
        observed = [
            r for r in latest(e2e) if r.get("tools") is not None and current_for(settings, arm, by_id[r["item_id"]], r)
        ]
        result["e2e_searched"][arm] = {
            "answers": len(observed),
            "searched": sum(1 for r in observed if any(SEARCH_TOOL in str(t) for t in r["tools"])),
        }
    result["vs_keyword_search"] = vs_keyword_search(current_rows)
    result["harness_llm_cost"] = _harness_cost(settings, ledger)
    result["spend"] = measured_spend(settings, items)
    if settings.tier == "dev":
        result["vs_previous"] = _vs_previous(settings, current_rows)
    result["cost_per_correct"] = _cost_per_correct(settings, items, result)
    result["capture_bar"] = capture_bar(result)
    return result


def _cost_per_correct(settings: Settings, items: list[Item], result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for arm in NOTEBOOK_ARMS:
        for dataset, entry in result["arms"].get(arm, {}).items():
            headline = entry["headline"]
            spent = (result["ingest"].get(arm) or {}).get(dataset, {}).get("cost_usd")
            if headline["j"] is None or spent is None:
                continue
            correct = round(headline["j"] * headline["n"] / 100)
            out.setdefault(arm, {})[dataset] = {
                "ingest_usd": spent,
                "correct": correct,
                "usd_per_correct": round(spent / correct, 4) if correct else None,
            }
    return out


PARTNER = "about the conversation partner"
TIME = "temporal"
CAPTURE_E2E_ARM = "b2e2e"


def capture_bar(result: dict[str, Any]) -> dict[str, Any] | None:
    arms = {arm: data.get("locomo") for arm, data in result["arms"].items()}
    b2 = arms.get(CAPTURE_ARM)
    if not b2:
        return None
    whole = (arms.get("a1") or {}).get("headline", {}).get("j")
    instructed = (arms.get("b1i") or {}).get("headline", {}).get("j")
    captured = b2["headline"]["j"]

    def share(score: float | None) -> float | None:
        return round(100 * score / whole, 1) if score is not None and whole else None

    partner = (b2.get("by_subject") or {}).get(PARTNER, {}).get("j")
    partner_e2e = ((arms.get(CAPTURE_E2E_ARM) or {}).get("by_subject") or {}).get(PARTNER, {}).get("j")
    time = (b2.get("by_kind") or {}).get(TIME, {}).get("j")
    checks = {
        "share": {
            "b2": share(captured),
            "b1i": share(instructed),
            "met": None if share(captured) is None or share(instructed) is None else share(captured) >= share(instructed),
        },
        "partner": {"b2": partner, "b2e2e": partner_e2e, "met": None if partner_e2e is None else partner_e2e > 0},
        "time": {"b2": time, "met": None if time is None else time > 0},
    }
    verdicts = [check["met"] for check in checks.values()]
    return checks | {"met": None if None in verdicts else all(verdicts)}


def _expected(settings: Settings, arm: str, item: Item) -> list:
    if E2E_ARMS.get(arm, arm) == CAPTURE_ARM and item.dataset not in CAPTURE_DATASETS:
        return []
    return _e2e_questions(settings, item) if arm in E2E_ARMS else list(item.questions)


def _unjudged(settings: Settings, items: list[Item], arm: str, judged_ids: set[str]) -> list[dict]:
    no_verdict = {"correct": False, "label": "ERROR", "reasoning": "no verdict: the run stopped before this question"}
    return [
        _answer_row(item, question, "", "no verdict", 0) | {"context_chars": None, "j": no_verdict, "f1": None}
        for item in items
        for question in _expected(settings, arm, item)
        if question.question_id not in judged_ids
    ]


def measured_spend(settings: Settings, items: list[Item]) -> dict[str, float]:
    item_ids = {item.item_id for item in items}
    instance = 0.0
    for arm in NOTEBOOK_ARMS:
        for item in items:
            for records in spend_records(_item_dir(settings, arm, item)):
                instance += sum(r["cost"]["cost_usd"] for r in read_jsonl(records / "ingest.jsonl"))
                instance += _capture(records).get("cost_usd", 0.0)
    instance += sum(
        (r.get("cost") or {}).get("cost_usd", 0.0)
        for arm in E2E_ARMS
        for r in read_jsonl(settings.run_dir / arm / "answers.jsonl")
        if r["item_id"] in item_ids
    )
    harness = sum(
        row.get("cost_usd", 0.0)
        for snapshot in read_jsonl(settings.run_dir / "harness_cost.jsonl")
        for row in snapshot.values()
    )
    return {
        "instance_usd": round(instance, 4),
        "harness_usd": round(harness, 4),
        "total_usd": round(instance + harness, 4),
    }


def _vs_previous(settings: Settings, current_rows: dict[str, list[dict]]) -> dict[str, Any] | None:
    from scripts.bench_memory import dev

    previous = dev.previous_run(settings.run_dir)
    if previous is None:
        return None
    before = {
        arm: latest([r for r in read_jsonl(previous / arm / "judged.jsonl") if r["j"]["label"] != "ERROR"])
        for arm in NOTEBOOK_ARMS
    }
    now = {
        arm: [r for r in rows if r["j"]["label"] != "ERROR"]
        for arm, rows in current_rows.items()
        if arm in NOTEBOOK_ARMS
    }
    return {"run": previous.name, "arms": dev.deltas(before, now)}


def vs_keyword_search(current_rows: dict[str, list[dict]]) -> dict[str, Any]:
    from scripts.bench_memory import dev

    search = {
        r["question_id"]: r
        for r in _judged(current_rows.get(KEYWORD_SEARCH_ARM, []), "j")
        if r["j"]["label"] != "ERROR" and not (r["dataset"] == "locomo" and r.get("abstention"))
    }
    result: dict[str, Any] = {}
    for arm in NOTES_ARMS:
        pairs: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for row in _judged(current_rows.get(arm, []), "j"):
            baseline = search.get(row["question_id"])
            if baseline is None or row["j"]["label"] == "ERROR":
                continue
            pairs[row["dataset"]].append((int(baseline["j"]["correct"]), int(row["j"]["correct"])))
        for dataset, dataset_pairs in sorted(pairs.items()):
            n = len(dataset_pairs)
            notes = 100 * sum(after for _before, after in dataset_pairs) / n
            keyword = 100 * sum(before for before, _after in dataset_pairs) / n
            interval = dev._paired_interval(dataset_pairs)
            result.setdefault(arm, {})[dataset] = {
                "n": n,
                "notes": round(notes, 1),
                "keyword_search": round(keyword, 1),
                "delta": round(notes - keyword, 1),
                "ci95": interval,
                "beyond_chance": not (interval[0] <= 0 <= interval[1]),
            }
    return result


def _cell(score: dict | None, key: str = "j") -> str:
    errored = (score or {}).get("incomplete" if key == "j" else f"{key}_incomplete")
    if errored:
        return f"incomplete ({errored} of {score['n']} errored)"
    if not score or score.get(key) is None:
        return "—"
    interval = score.get("ci95" if key == "j" else f"{key}_ci95")
    bounds = f" [{interval[0]}–{interval[1]}]" if interval else ""
    n = score["n"] if key == "j" else score[f"{key}_n"]
    return f"{score[key]}{bounds} (n={n})"


def _brief(score: dict | None) -> str:
    if not score:
        return "—"
    if score.get("incomplete"):
        return f"incomplete ({score['incomplete']} of {score['n']} errored)"
    return f"{score['j']} ({score['n']})"


def settings_tier_is_dev(result: dict[str, Any]) -> bool:
    return result.get("tier") == "dev"


def markdown(result: dict[str, Any]) -> str:
    lines = [
        f"# Memory benchmark — tier `{result['tier']}`",
        "",
        f"Answerer `{result['answerer_model']}`; judge `{result['judge_model']}`.",
        (
            "Engine models in relays and end-to-end answers, counted per session (the kai engine's `LLM_MODEL_NAME`, "
            f"read back from each session's `llm_calls` rows when the report is written): "
            f"{json.dumps(result.get('engine_models') or {})}."
        ),
        (
            "LoCoMo headline: categories 1–4, J judge (Mem0-paper prompt) with official token F1; adversarial "
            "(category 5) is scored separately with LongMemEval's abstention prompt. The Strict column judges the "
            'same LoCoMo answers with LongMemEval\'s "contains the correct answer" prompt, so the gap shows how much '
            "the lenient J judge adds. LongMemEval: official per-type prompts. Accuracy in %, 95% bootstrap interval "
            "resampling conversations (questions when the tier has one conversation)."
        ),
    ]
    for dataset in ("locomo", "longmemeval"):
        arms = {arm: data[dataset] for arm, data in result["arms"].items() if dataset in data}
        if not arms:
            continue
        kinds = sorted({k for entry in arms.values() for k in entry["by_kind"]})
        lines += [
            "",
            f"## {dataset}",
            "",
            "| Arm | Headline | Strict | F1 | Mean context chars |",
            "|---|---|---|---|---|",
        ]
        for arm, entry in arms.items():
            h = entry["headline"]
            lines.append(
                f"| {ARM_NAMES[arm]} | {_cell(h)} | {_cell(h, 'strict')} | "
                f"{h['f1'] if h['f1'] is not None else '—'} | {h['mean_context_chars']} |"
            )
        lines += ["", "| Arm | " + " | ".join(kinds) + " |", "|" + "---|" * (len(kinds) + 1)]
        for arm, entry in arms.items():
            cells = [_brief(entry["by_kind"].get(k)) for k in kinds]
            lines.append(f"| {ARM_NAMES[arm]} | " + " | ".join(cells) + " |")
        if dataset == "locomo":
            subjects = sorted({s for entry in arms.values() for s in entry.get("by_subject", {})})
            lines += ["", "| Arm | " + " | ".join(subjects) + " |", "|" + "---|" * (len(subjects) + 1)]
            for arm, entry in arms.items():
                cells = [_brief(entry.get("by_subject", {}).get(s)) for s in subjects]
                lines.append(f"| {ARM_NAMES[arm]} | " + " | ".join(cells) + " |")
            for arm, entry in arms.items():
                if "evidence_recall_at_k" in entry:
                    lines += ["", f"{ARM_NAMES[arm]}: evidence recall at k = {entry['evidence_recall_at_k']}."]
        diagnosed = {arm: entry["outcomes"] for arm, entry in arms.items() if entry.get("outcomes")}
        if diagnosed:
            outcomes = ["correct", "written, not used", "shadowed by the budget", "never written"]
            lines += [
                "",
                "Why notebook answers were wrong (capture vs retrieval):",
                "",
                "| Arm | " + " | ".join(outcomes) + " |",
                "|" + "---|" * (len(outcomes) + 1),
            ]
            for arm, counts in diagnosed.items():
                lines.append(f"| {ARM_NAMES[arm]} | " + " | ".join(str(counts.get(o, 0)) for o in outcomes) + " |")
    if result["ingest"]:
        lines += [
            "",
            "## Ingest (instance-side, per-user ledger deltas)",
            "",
            "| Arm | Dataset | Items | Failed | Sessions | Notes | Shadowed | Seconds | Cost (USD) |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for arm, datasets in result["ingest"].items():
            for dataset, s in datasets.items():
                lines.append(
                    f"| {ARM_NAMES[arm]} | {dataset} | {int(s['items'])} | {int(s['failed_items'])} | "
                    f"{int(s['sessions_ok'])} | {int(s['notes'])} | {int(s.get('shadowed_notes', 0))} | "
                    f"{round(s['seconds'])} | {s['cost_usd']:.2f} |"
                )
    lines += _capture_lines(result)
    for arm, spent in (result.get("e2e_cost_usd") or {}).items():
        lines += ["", f"{ARM_NAMES[arm]}, instance-side: ${spent}."]
        searched = (result.get("e2e_searched") or {}).get(arm)
        if searched and searched["answers"]:
            lines += [
                f"{ARM_NAMES[arm]}, answers that searched past chats: {searched['searched']} of {searched['answers']}."
            ]
    spend = result.get("spend") or {}
    if spend:
        lines += [
            "",
            (
                f"**Measured spend this run: ${spend['total_usd']:.2f}** "
                f"(instance-side ${spend['instance_usd']:.2f}, harness-side ${spend['harness_usd']:.2f})."
            ),
        ]
    against_search = result.get("vs_keyword_search")
    if against_search:
        lines += [
            "",
            f"## Notes against keyword search — {ARM_NAMES[KEYWORD_SEARCH_ARM]}",
            "",
            (
                "Paired over the questions both setups answered, adversarial questions left out. A difference is "
                "clearly bigger than chance only when its 95% paired bootstrap interval excludes zero."
            ),
            "",
            "| Notes setup | Dataset | n | Notes | Keyword search | Difference (points) | 95% interval | Bigger than chance |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for arm, datasets in against_search.items():
            for dataset, d in datasets.items():
                lines.append(
                    f"| {ARM_NAMES[arm]} | {dataset} | {d['n']} | {d['notes']} | {d['keyword_search']} | "
                    f"{d['delta']:+.1f} | {d['ci95'][0]:+.1f} to {d['ci95'][1]:+.1f} | "
                    f"{'yes' if d['beyond_chance'] else 'no'} |"
                )
    comparison = result.get("vs_previous")
    if comparison and comparison["arms"]:
        lines += [
            "",
            f"## Change against the previous dev run ({comparison['run']})",
            "",
            (
                "Paired over the same questions. With this few questions most moves are noise: read a change only "
                "when its 95% interval excludes zero."
            ),
            "",
            "| Arm | Dataset | n | Change (points) | 95% interval | Verdict |",
            "|---|---|---|---|---|---|",
        ]
        for arm, datasets in comparison["arms"].items():
            for dataset, d in datasets.items():
                verdict = "noise" if d["noise"] else ("better" if d["delta"] > 0 else "worse")
                lines.append(
                    f"| {ARM_NAMES[arm]} | {dataset} | {d['n']} | {d['delta']:+.1f} | "
                    f"{d['ci95'][0]:+.1f} to {d['ci95'][1]:+.1f} | {verdict} |"
                )
    elif settings_tier_is_dev(result):
        lines += ["", "No previous dev run to compare with; this run is the baseline for the next one."]
    if result.get("harness_llm_cost"):
        lines += ["", "## Harness LLM cost", "", "| Purpose | Calls | Cost (USD) |", "|---|---|---|"]
        for purpose, row in sorted(result["harness_llm_cost"].items()):
            lines.append(f"| {purpose} | {int(row['calls'])} | {row['cost_usd']:.2f} |")
    return "\n".join(lines) + "\n"


def _verdict(met: bool | None) -> str:
    return "not measured" if met is None else ("met" if met else "not met")


def _capture_lines(result: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for dataset, s in (result["ingest"].get(CAPTURE_ARM) or {}).items():
        lines += [
            "",
            (
                f"{ARM_NAMES[CAPTURE_ARM]}, {dataset}: {int(s.get('capture_conversations', 0))} web conversations, "
                f"{int(s.get('capture_turns', 0))} turns, {int(s.get('capture_jobs', 0))} session-analysis jobs. "
                f"Notes captured and applied: {int(s.get('capture_captured_active', 0))}; captured and waiting for "
                f"the person: {int(s.get('capture_captured_waiting', 0))}; saved by the agent itself: "
                f"{int(s.get('capture_saved_by_agent', 0))}; not attributable to a conversation, so not backdated: "
                f"{int(s.get('capture_notes_unattributed', 0))}; captured from other conversations, erased: "
                f"{int(s.get('capture_notes_from_other_conversations_erased', 0))}."
            ),
        ]
    per_correct = result.get("cost_per_correct") or {}
    if per_correct:
        lines += ["", "| Arm | Dataset | Ingest (USD) | Correct | USD per correct |", "|---|---|---|---|---|"]
        for arm, datasets in per_correct.items():
            for dataset, row in datasets.items():
                lines.append(
                    f"| {ARM_NAMES[arm]} | {dataset} | {row['ingest_usd']:.2f} | {row['correct']} | "
                    f"{row['usd_per_correct'] if row['usd_per_correct'] is not None else '—'} |"
                )
    bar = result.get("capture_bar")
    if bar:
        share = bar["share"]
        lines += [
            "",
            "## Automatic capture against its bar (LoCoMo, #4846 AC-4)",
            "",
            "| Check | B2 | Bar | Verdict |",
            "|---|---|---|---|",
            (
                f"| Share of the whole-history (A1) headline kept | {share['b2'] if share['b2'] is not None else '—'}% | "
                f"at least B1i's {share['b1i'] if share['b1i'] is not None else '—'}% | {_verdict(share['met'])} |"
            ),
            (
                f"| {PARTNER.capitalize()}, notes plus Past Conversation Search (notes alone: "
                f"{_or_dash(bar['partner']['b2'])}) | {_or_dash(bar['partner']['b2e2e'])} | above 0 | "
                f"{_verdict(bar['partner']['met'])} |"
            ),
            f"| Temporal questions | {_or_dash(bar['time']['b2'])} | above 0 | {_verdict(bar['time']['met'])} |",
            "",
            f"**Bar {_verdict(bar['met'])}.** A share needs A1, B1i and B2 in the same run, and the partner check needs b2e2e.",
        ]
    return lines


def _or_dash(value: float | None) -> str:
    return "—" if value is None else str(value)


def write(settings: Settings, items: list[Item], ledger: cost.GenerationLedger | None) -> Path:
    result = build(settings, items, ledger)
    settings.run_dir.mkdir(parents=True, exist_ok=True)
    (settings.run_dir / "bench.json").write_text(json.dumps(result, indent=2, default=str))
    path = settings.run_dir / "bench.md"
    path.write_text(markdown(result))
    return path
