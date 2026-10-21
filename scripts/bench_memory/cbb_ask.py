from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import hashlib
import json
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from scripts.bench_memory import agnes
from scripts.bench_memory.cbb_agnes import Driver, Person, baseline_email
from scripts.bench_memory.cbb_corpus import IN_AUDIENCE, Question, Tier
from scripts.bench_memory.run import append_jsonl, read_jsonl

A0 = "a0"
A1 = "a1"
M3 = "m3"
ARMS = (A0, A1, M3)
BASELINE_ARMS = (A0, A1)
ARM_NAMES = {
    A0: "A0 corporate memory off",
    A1: "A1 approved true lessons pasted in",
    M3: "M3 delivery with knowledge_search",
}
RETRY_PAUSES_S = (30, 60, 0)
RESULT_CHARS = 6000
KNOWLEDGE_SEARCH = "knowledge_search"


class WrongModel(SystemExit):
    pass


def prompt(arm: str, tier: Tier, question: Question) -> str:
    asked = f"On {question.asked_at.date().isoformat()}: {question.text}"
    if arm != A1:
        return asked
    lessons = tier.known_lessons(question)
    if not lessons:
        return asked
    facts = "\n".join(f"- {lesson.statement}" for lesson in lessons)
    return f"What our company has established, which you may rely on:\n{facts}\n\n{asked}"


def prompt_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def reusable_baselines(
    tier: Tier, arms: Sequence[str], rows: Iterable[Mapping], answer_model: str
) -> tuple[list[dict], list[str]]:
    needed = {(arm, q.id): q for arm in arms for q in questions_for(arm, tier.questions)}
    latest = {
        (r["arm"], r["question_id"]): dict(r)
        for r in rows
        if not r.get("error") and (r.get("arm"), r.get("question_id")) in needed
    }
    problems = []
    for (arm, question_id), question in sorted(needed.items()):
        text = prompt(arm, tier, question)
        row = latest.get((arm, question_id))
        if row is None:
            problems.append(f"{arm} {question_id}: no answer")
        elif row.get("prompt_chars") != len(text) or row.get("prompt_sha", prompt_sha(text)) != prompt_sha(text):
            problems.append(f"{arm} {question_id}: asked with a different prompt")
        elif not row.get("models") or not all(agnes.is_model(m, answer_model) for m in row["models"]):
            problems.append(f"{arm} {question_id}: answered by {row.get('models') or 'an unrecorded model'}")
    return list(latest.values()), problems


def questions_for(arm: str, questions: Iterable[Question]) -> list[Question]:
    return [q for q in questions if arm == M3 or q.kind == IN_AUDIENCE]


def asker_for(arm: str, question: Question) -> str:
    return question.asker if arm == M3 else baseline_email(question.asker)


def knowledge_refs(tool_results: Sequence[Mapping]) -> list[list]:
    refs: dict[tuple[str, int | None], None] = {}
    for result in tool_results:
        if KNOWLEDGE_SEARCH not in str(result.get("tool") or ""):
            continue
        for hit in _hits(result.get("result")):
            if hit.get("type") == "knowledge" and hit.get("id"):
                refs[(str(hit["id"]), hit.get("revision"))] = None
    return [list(ref) for ref in refs]


def _hits(raw: Any) -> list[dict]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if isinstance(raw, list):
        return [h for item in raw for h in _hits(item)]
    if not isinstance(raw, dict):
        return []
    if raw.get("type") == "knowledge":
        return [raw]
    found: list[dict] = []
    for key in ("results", "hits", "structuredContent"):
        if key in raw:
            found += _hits(raw[key])
    for block in raw.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            found += _hits(block.get("text"))
    return found


def _usage(session_id: str | None) -> dict[str, list[list]]:
    if not session_id:
        return {}
    try:
        from src.repositories import memory_item_usage_repo

        rows = memory_item_usage_repo().list_for_thread("chat", session_id, reader=MemoryReader.organisation())
    except Exception as exc:  # noqa: BLE001
        return {"error": [[str(exc)[:200]]]}
    out: dict[str, list[list]] = defaultdict(list)
    for row in rows:
        out[str(row["kind"])].append([str(row["item_id"]), int(row["revision"])])
    return dict(out)


def _relay(base_url: str, person: Person, text: str, timeout_s: float) -> dict:
    user = agnes.BenchUser(email=person.email, user_id=person.user_id, agent_id=person.agent_id, pat=person.pat)
    for attempt, pause in enumerate(RETRY_PAUSES_S):
        try:
            return agnes.relay(base_url, user, text, timeout_s=timeout_s)
        except Exception:
            if attempt == len(RETRY_PAUSES_S) - 1:
                raise
            time.sleep(pause)
    raise RuntimeError("unreachable")


def ask_one(driver: Driver, person: Person, arm: str, tier: Tier, question: Question, *, timeout_s: float) -> dict:
    from src.tool_call_capture import extract_tool_calls, extract_tool_results

    text = prompt(arm, tier, question)
    bundle = driver.bundle_items(person) if arm == M3 else []
    row: dict[str, Any] = {
        "question_id": question.id,
        "arm": arm,
        "asker": person.email,
        "kind": question.kind,
        "lesson_id": question.lesson_id,
        "asked_at": question.asked_at.isoformat(),
        "prompt_chars": len(text),
        "prompt_sha": prompt_sha(text),
        "bundle": bundle,
    }
    try:
        result = _relay(driver.admin.base_url, person, text, timeout_s)
        row |= {"response": str(result.get("answer") or "").strip(), "error": None}
        row |= {"session_id": result.get("session_id"), "seconds": result.get("seconds")}
    except Exception as exc:  # noqa: BLE001
        row |= {"response": "", "error": str(exc)[:500], "session_id": None}
    calls: list[dict] = []
    results: list[dict] = []
    if row["session_id"]:
        try:
            messages = driver.messages(person, row["session_id"])
            calls = [{"name": c.name, "arguments": c.arguments} for c in extract_tool_calls(messages)]
            results = [
                {"tool": r["tool"], "result": json.dumps(r["result"], default=str)[:RESULT_CHARS]}
                for r in extract_tool_results(messages)
            ]
        except Exception as exc:  # noqa: BLE001
            row["transcript_error"] = str(exc)[:300]
    row["tool_calls"] = calls
    row["tool_results"] = results
    row["retrieved"] = knowledge_refs(results)
    row["usage"] = _usage(row["session_id"]) if arm == M3 else {}
    missing = row.get("transcript_error") or (row["usage"].get("error") and str(row["usage"]["error"]))
    if arm == M3 and not row.get("error") and missing:
        row["error"] = f"no delivery evidence: {str(missing)[:300]}"
    return row


def answered(path: Path) -> set[tuple[str, str]]:
    latest = {(r["arm"], r["question_id"]): r for r in read_jsonl(path)}
    return {key for key, row in latest.items() if not row.get("error") and row.get("models")}


def ask_batch(
    driver: Driver,
    people: Mapping[str, Person],
    tier: Tier,
    arm: str,
    questions: Sequence[Question],
    path: Path,
    *,
    workers: int,
    timeout_s: float,
    budget: Any,
    answer_model: str,
) -> list[dict]:
    done = answered(path)
    pending = [q for q in questions_for(arm, questions) if (arm, q.id) not in done]
    by_asker: dict[str, list[Question]] = defaultdict(list)
    for question in pending:
        by_asker[asker_for(arm, question)].append(question)
    lock = threading.Lock()
    rows: list[dict] = []

    def work(email: str) -> None:
        for question in by_asker[email]:
            estimate = budget.reserve("relay")
            row = ask_one(driver, people[email], arm, tier, question, timeout_s=timeout_s)
            with lock:
                append_jsonl(path, row)
                rows.append(row)
                reserved[(arm, question.id)] = estimate
                finished[0] = time.monotonic()

    finished = [time.monotonic()]
    reserved: dict[tuple[str, str], float] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        list(executor.map(work, sorted(by_asker)))
    return verify_models(driver, rows, answer_model, path, finished_at=finished[0], budget=budget, reserved=reserved)


def verify_models(
    driver: Driver,
    rows: Sequence[dict],
    answer_model: str,
    path: Path,
    *,
    finished_at: float,
    budget: Any,
    reserved: Mapping[tuple[str, str], float],
) -> list[dict]:
    with_session = [r for r in rows if r.get("session_id")]
    if with_session:
        time.sleep(max(0.0, agnes.LEDGER_FLUSH_S - (time.monotonic() - finished_at)))
    verified = []
    for row in rows:
        estimate = reserved.get((row["arm"], row["question_id"]), 0.0)
        if not row.get("session_id"):
            budget.settle("relay", estimate)
            verified.append(row)
            continue
        session = driver.admin.session_rows(row["session_id"])
        spent = round(sum(float(c.get("cost_usd") or 0) for c in session), 6)
        budget.settle("relay", estimate, spent)
        checked = row | {"cost": {"cost_usd": spent, "calls": len(session)}}
        if not row.get("error"):
            calls = [c for c in session if c.get("workload") not in agnes.SIDE_WORKLOADS]
            models = agnes.turn_models(calls)
            wrong = [m for m in models if not agnes.is_model(m, answer_model)]
            if wrong:
                raise WrongModel(
                    f"{row['question_id']} ({row['arm']}) was answered by {', '.join(wrong)}, not {answer_model}; "
                    "restart the stack with stack.sh up --engine-model <id> or pass the matching --answer-model"
                )
            checked["models"] = models
            failure = agnes.turn_failure(calls)
            if failure:
                checked["error"] = f"the session's last model call did not complete ({failure})"
            elif not models:
                checked["error"] = "no llm_calls rows for the session after the ledger's flush window; model unknown"
        append_jsonl(path, checked)
        verified.append(checked)
    return verified
