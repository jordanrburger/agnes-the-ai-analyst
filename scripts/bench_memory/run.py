from __future__ import annotations

import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.bench_memory import answer as answerer
from scripts.bench_memory import cost, locomo, scoring
from scripts.bench_memory.agnes import AgnesInstance, read_notebook

ARMS = ("a0", "a1", "b1", "b1i")
NOTEBOOK_ARMS = ("b1", "b1i")
ARM_NAMES = {
    "a0": "A0 no memory",
    "a1": "A1 full context",
    "b1": "B1 Memory Notes (neutral relay)",
    "b1i": "B1 Memory Notes (instructed relay, diagnostic)",
}
INSTRUCTED_SUFFIX = "\n\nKeep anything worth remembering about me."


@dataclass
class Settings:
    data_dir: Path
    run_dir: Path
    base_url: str
    token: str
    conversation: str
    answerer_model: str
    judge_model: str
    workers: int
    relay_timeout_s: float
    reset_notebook: bool = False


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(row, default=str) + "\n")


def _conversation(settings: Settings) -> locomo.Conversation:
    path = locomo.download(settings.data_dir)
    for conversation in locomo.load(path):
        if conversation.sample_id == settings.conversation:
            return conversation
    raise SystemExit(f"no LoCoMo conversation {settings.conversation!r}")


def _extractor(model: str) -> Any:
    from connectors.llm.factory import create_extractor_from_env_or_config

    return create_extractor_from_env_or_config(None, model=model)


def ingest(settings: Settings, arm: str) -> dict[str, Any]:
    conversation = _conversation(settings)
    instance = AgnesInstance(settings.base_url, settings.token)
    agent = instance.default_agent()
    if agent.get("memory_write_mode") != "auto":
        raise SystemExit("the bench user's default agent must have memory_write_mode=auto")
    log = settings.run_dir / arm / "ingest.jsonl"
    done = {row["session_index"] for row in _read_jsonl(log) if row.get("status") == "ok"}
    if not done and read_notebook(agent["id"]).active_notes:
        if not settings.reset_notebook:
            raise SystemExit("the bench notebook is not empty; pass --reset-notebook to clear it before this ingest")
        from src.repositories import agent_memories_repo

        agent_memories_repo().delete_for_agent(agent["id"])
    for session in conversation.sessions:
        if session.index in done:
            continue
        before_cost = cost.instance_cost(settings.base_url, settings.token)
        before_notes = read_notebook(agent["id"]).active_notes
        prompt = locomo.render_relay(conversation, session)
        if arm == "b1i":
            prompt += INSTRUCTED_SUFFIX
        try:
            result = instance.relay(prompt, timeout_s=settings.relay_timeout_s)
            status, error = "ok", None
        except Exception as exc:  # noqa: BLE001
            result, status, error = {"answer": None, "seconds": None, "session_id": None}, "error", str(exc)[:500]
        after_notes = read_notebook(agent["id"]).active_notes
        delta = cost.instance_cost_delta(before_cost, cost.instance_cost(settings.base_url, settings.token))
        row = {
            "session_index": session.index,
            "session_date": session.date_text,
            "status": status,
            "error": error,
            "seconds": result.get("seconds"),
            "chat_session_id": result.get("session_id"),
            "reply_chars": len(result.get("answer") or ""),
            "notes_before": before_notes,
            "notes_after": after_notes,
            "cost": delta,
        }
        _append_jsonl(log, row)
        print(
            f"session {session.index:>2} {session.date_text}: {status} "
            f"{row['seconds']}s notes {before_notes}->{after_notes} ${delta['cost_usd']:.3f}",
            flush=True,
        )
        if status != "ok":
            raise SystemExit(f"relay of session {session.index} failed: {error}")
    notebook = read_notebook(agent["id"])
    (settings.run_dir / arm / "notebook.md").write_text(notebook.text)
    (settings.run_dir / arm / "notebook.json").write_text(
        json.dumps({k: v for k, v in notebook.__dict__.items() if k != "text"})
    )
    return {"agent_id": agent["id"], "notebook": notebook.__dict__ | {"text": None}}


def _context(arm: str, conversation: locomo.Conversation, settings: Settings) -> dict[str, Any]:
    if arm == "a0":
        return {"text": "", "chars": 0}
    if arm == "a1":
        text = locomo.render_full_history(conversation)
        return {"text": text, "chars": len(text)}
    frozen = settings.run_dir / arm / "notebook.md"
    if not frozen.exists():
        raise SystemExit(f"{arm}: no frozen notebook at {frozen}; run its ingest first")
    text = frozen.read_text()
    diagnostics = json.loads((settings.run_dir / arm / "notebook.json").read_text())
    return {"text": text, "chars": len(text)} | diagnostics


def answer(settings: Settings, arm: str) -> None:
    from src.observability.llm_context import llm_context

    conversation = _conversation(settings)
    context = _context(arm, conversation, settings)
    (settings.run_dir / arm).mkdir(parents=True, exist_ok=True)
    (settings.run_dir / arm / "context.json").write_text(json.dumps({k: v for k, v in context.items() if k != "text"}))
    path = settings.run_dir / arm / "answers.jsonl"
    done = {row["question_id"] for row in _read_jsonl(path)}
    questions = [q for q in conversation.questions if q.category != 5 and q.question_id not in done]
    extractor = _extractor(settings.answerer_model)
    today = conversation.reference_date.strftime("%d %B %Y")

    def one(question: locomo.Question) -> dict[str, Any]:
        started = time.monotonic()
        with llm_context(workload="memory_benchmark", purpose=f"answer:{arm}"):
            try:
                response, error = (
                    answerer.answer(extractor, context=context["text"], today=today, question=question.question),
                    None,
                )
            except Exception as exc:  # noqa: BLE001
                response, error = "", str(exc)[:300]
        return {
            "question_id": question.question_id,
            "category": question.category,
            "category_name": question.category_name,
            "question": question.question,
            "gold": question.answer,
            "response": response,
            "error": error,
            "seconds": round(time.monotonic() - started, 2),
        }

    with ThreadPoolExecutor(max_workers=settings.workers) as pool:
        for row in pool.map(one, questions):
            _append_jsonl(path, row)
    print(f"{arm}: answered {len(questions)} questions ({len(done)} already done)", flush=True)


def judge(settings: Settings, arm: str) -> None:
    from src.observability.llm_context import llm_context

    answers = _read_jsonl(settings.run_dir / arm / "answers.jsonl")
    path = settings.run_dir / arm / "judged.jsonl"
    done = {row["question_id"] for row in _read_jsonl(path)}
    pending = [row for row in answers if row["question_id"] not in done]
    extractor = _extractor(settings.judge_model)

    def one(row: dict[str, Any]) -> dict[str, Any]:
        with llm_context(workload="memory_benchmark", purpose=f"judge:{arm}"):
            try:
                verdict = scoring.j_judge(
                    extractor, question=row["question"], gold_answer=row["gold"], response=row["response"]
                )
            except Exception as exc:  # noqa: BLE001
                verdict = {"correct": False, "label": "ERROR", "reasoning": str(exc)[:300]}
        return row | {"f1": scoring.locomo_f1(row["response"], row["gold"], row["category"]), "j": verdict}

    with ThreadPoolExecutor(max_workers=settings.workers) as pool:
        for row in pool.map(one, pending):
            _append_jsonl(path, row)
    print(f"{arm}: judged {len(pending)} answers ({len(done)} already done)", flush=True)


def _subject(question: str, owner: str, partner: str) -> str:
    mentions_owner = owner.lower() in question.lower()
    mentions_partner = partner.lower() in question.lower()
    if mentions_owner and not mentions_partner:
        return "about the notebook owner"
    if mentions_partner and not mentions_owner:
        return "about the conversation partner"
    return "about both or neither"


def _summary(rows: list[dict[str, Any]], owner: str, partner: str) -> dict[str, Any]:
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_subject: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_category[row["category_name"]].append(row)
        by_subject[_subject(row["question"], owner, partner)].append(row)

    def score(items: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "n": len(items),
            "j": round(100 * sum(1 for r in items if r["j"]["correct"]) / len(items), 1) if items else None,
            "f1": round(100 * sum(r["f1"] for r in items) / len(items), 1) if items else None,
            "judge_errors": sum(1 for r in items if r["j"]["label"] == "ERROR"),
            "answer_errors": sum(1 for r in items if r.get("error")),
        }

    return {
        "overall": score(rows),
        "by_category": {name: score(items) for name, items in sorted(by_category.items())},
        "by_subject": {name: score(items) for name, items in sorted(by_subject.items())},
    }


def report(settings: Settings, ledger: cost.GenerationLedger | None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "conversation": settings.conversation,
        "answerer_model": settings.answerer_model,
        "judge_model": settings.judge_model,
        "judges": {"j": scoring.J_JUDGE_SOURCE, "f1": scoring.F1_SOURCE},
        "dataset": {"url": locomo.LOCOMO_URL, "sha256": locomo.LOCOMO_SHA256},
        "arms": {},
    }
    conversation = _conversation(settings)
    result["owner"] = conversation.speaker_a
    result["partner"] = conversation.speaker_b
    for arm in ARMS:
        rows = _read_jsonl(settings.run_dir / arm / "judged.jsonl")
        if not rows:
            continue
        context_path = settings.run_dir / arm / "context.json"
        result["arms"][arm] = _summary(rows, conversation.speaker_a, conversation.speaker_b) | {
            "context": json.loads(context_path.read_text()) if context_path.exists() else None
        }
    result["ingest"] = {}
    for arm in NOTEBOOK_ARMS:
        ingest_rows = _read_jsonl(settings.run_dir / arm / "ingest.jsonl")
        if not ingest_rows:
            continue
        result["ingest"][arm] = {
            "sessions": sum(1 for r in ingest_rows if r["status"] == "ok"),
            "attempts": len(ingest_rows),
            "seconds": round(sum(r["seconds"] or 0 for r in ingest_rows), 1),
            "cost_usd": round(sum(r["cost"]["cost_usd"] for r in ingest_rows), 4),
            "llm_calls": int(sum(r["cost"]["calls"] for r in ingest_rows)),
            "notes_written": ingest_rows[-1]["notes_after"] - ingest_rows[0]["notes_before"],
        }
    cost_log = settings.run_dir / "harness_cost.jsonl"
    if ledger is not None and ledger.snapshot():
        _append_jsonl(cost_log, ledger.snapshot())
        ledger.by_purpose.clear()
    totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for snapshot in _read_jsonl(cost_log):
        for purpose, row in snapshot.items():
            for key, value in row.items():
                totals[purpose][key] += value
    result["harness_llm_cost"] = {purpose: dict(row) for purpose, row in totals.items()}
    (settings.run_dir / "bench.json").write_text(json.dumps(result, indent=2))
    (settings.run_dir / "bench.md").write_text(_markdown(result))
    return result


def _markdown(result: dict[str, Any]) -> str:
    lines = [
        f"# LoCoMo {result['conversation']} — memory benchmark spike",
        "",
        f"Answerer `{result['answerer_model']}`, judge `{result['judge_model']}` (J prompt: `{result['judges']['j']}`).",
        "Categories 1–4 only. J = LLM-judged accuracy, F1 = official LoCoMo token F1.",
        "",
    ]
    categories = sorted({c for arm in result["arms"].values() for c in arm["by_category"]})
    header = (
        "| Arm | Overall J | Overall F1 | " + " | ".join(f"{c} J / F1 (n)" for c in categories) + " | Context chars |"
    )
    lines += [header, "|" + "---|" * (4 + len(categories))]
    for arm, data in result["arms"].items():
        cells = []
        for c in categories:
            s = data["by_category"].get(c)
            cells.append(f"{s['j']} / {s['f1']} ({s['n']})" if s else "—")
        context = (data.get("context") or {}).get("chars")
        lines.append(
            f"| {ARM_NAMES[arm]} | {data['overall']['j']} | {data['overall']['f1']} | "
            + " | ".join(cells)
            + f" | {context} |"
        )
    subjects = sorted({c for arm in result["arms"].values() for c in arm["by_subject"]})
    lines += [
        "",
        f"By question subject (notebook owner = {result['owner']}, partner = {result['partner']}), J accuracy:",
        "",
        "| Arm | " + " | ".join(f"{c} (n)" for c in subjects) + " |",
        "|" + "---|" * (1 + len(subjects)),
    ]
    for arm, data in result["arms"].items():
        cells = [f"{data['by_subject'][c]['j']} ({data['by_subject'][c]['n']})" for c in subjects]
        lines.append(f"| {ARM_NAMES[arm]} | " + " | ".join(cells) + " |")
    for arm, i in result.get("ingest", {}).items():
        lines += [
            "",
            (
                f"{ARM_NAMES[arm]} ingest: {i['sessions']} relayed sessions ({i['attempts']} attempts), "
                f"{i['notes_written']} notes written, "
                f"{i['llm_calls']} instance LLM calls, ${i['cost_usd']}, {i['seconds']} s."
            ),
        ]
    if result.get("harness_llm_cost"):
        lines += ["", "| Harness purpose | Calls | Cost (USD) |", "|---|---|---|"]
        for purpose, row in sorted(result["harness_llm_cost"].items()):
            lines.append(f"| {purpose} | {int(row['calls'])} | {row['cost_usd']:.4f} |")
    return "\n".join(lines) + "\n"
