from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from scripts.bench_memory import agnes, locomo, longmemeval, retrieval, scoring
from scripts.bench_memory import answer as answerer
from scripts.bench_memory.budget import BudgetExceeded, Unlimited
from scripts.bench_memory.items import Item, Question, Session
from scripts.bench_memory.refusal import ProviderRefused, map_until_refused, raise_if_refused

CAPTURE_ARM = "b2"
CAPTURE_DATASETS = ("locomo",)
NOTEBOOK_ARMS = ("b1", "b1i", CAPTURE_ARM)
INGEST_ORDER = (CAPTURE_ARM, "b1", "b1i")
CONTEXT_ARMS = ("a0", "a1", "a2", "b1", "b1i", CAPTURE_ARM)
E2E_ARMS = {"b1e2e": "b1", "b2e2e": CAPTURE_ARM}
ALL_ARMS = (*CONTEXT_ARMS, *E2E_ARMS)
ARM_NAMES = {
    "a0": "A0 no memory",
    "a1": "A1 full context",
    "a2": "A2 raw-turn RAG (lexical, k=10)",
    "b1": "B1 Memory Notes, neutral relay",
    "b1i": "B1 Memory Notes, instructed relay (diagnostic)",
    "b1e2e": "B1 end-to-end agent answer (secondary)",
    "b2": "B2 Memory Notes, automatic capture",
    "b2e2e": "B2 end-to-end agent answer (secondary)",
}
A2_TOP_K = 10
RELAY_BACKOFF_S = (30, 60, 0)
TIERS_FILE = Path(__file__).with_name("tiers.yaml")
SUPERSEDED = "superseded"
_write_lock = threading.Lock()
_session_tokens: dict[str, str] = {}


@dataclass
class Settings:
    tier: str
    data_dir: Path
    run_dir: Path
    instance_dir: Path
    base_url: str
    admin_token: str
    answerer_model: str
    judge_model: str
    workers: int
    pool_size: int
    relay_timeout_s: float
    arms: tuple[str, ...]
    rejudge: bool = False
    b2_capture: str = "inprocess"
    tier_config: dict = field(default_factory=dict)
    budget: Any = field(default_factory=Unlimited)


def tier_config(name: str) -> dict:
    tiers = yaml.safe_load(TIERS_FILE.read_text())
    if name not in tiers:
        raise SystemExit(f"unknown tier {name!r}; known: {sorted(tiers)}")
    return tiers[name]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def verdict_key(row: dict[str, Any]) -> str:
    return f"{row['j']['label']}|{row.get('notebook_id') or ''}|{row['response']}"


def latest(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list({row["question_id"]: row for row in rows}.values())


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            handle.write(json.dumps(row, default=str) + "\n")


def load_items(settings: Settings) -> list[Item]:
    config = settings.tier_config
    if "manifest" in config:
        from scripts.bench_memory import dev

        return dev.load_items(settings.data_dir, Path(__file__).with_name(config["manifest"]))
    items: list[Item] = []
    if "locomo" in config:
        all_locomo = locomo.load(locomo.download(settings.data_dir))
        items += locomo.select(all_locomo, config["locomo"]["conversations"])
    if "longmemeval" in config:
        spec = config["longmemeval"]
        all_lme = longmemeval.load(longmemeval.download(settings.data_dir, spec["variant"]))
        if spec["per_type"] == "all":
            items += all_lme
        else:
            items += longmemeval.stratified(
                all_lme,
                per_type=int(spec["per_type"]),
                seed=int(spec["seed"]),
                abstentions=bool(spec.get("abstentions", True)),
            )
    return items


def _extractor(model: str) -> Any:
    from connectors.llm.factory import create_extractor_from_env_or_config

    return create_extractor_from_env_or_config(None, model=model)


_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9_.-]")


def _segment(value: str) -> str:
    cleaned = _SAFE_SEGMENT.sub("_", value).strip(".")
    if not cleaned:
        raise ValueError(f"unusable path segment {value!r}")
    return cleaned


def _item_dir(settings: Settings, arm: str, item: Item) -> Path:
    root = (settings.run_dir / arm / "items").resolve()
    directory = (root / _segment(item.dataset) / _segment(item.item_id)).resolve()
    if not directory.is_relative_to(root):
        raise ValueError(f"item directory {directory} escapes {root}")
    return directory


def _supersede(directory: Path, names: tuple[str, ...]) -> None:
    present = [name for name in names if (directory / name).exists()]
    if not present:
        return
    kept = directory / SUPERSEDED / uuid.uuid4().hex
    kept.mkdir(parents=True)
    for name in present:
        (directory / name).rename(kept / name)


def spend_records(directory: Path) -> list[Path]:
    return [directory, *sorted((directory / SUPERSEDED).glob("*"))]


def _e2e_questions(settings: Settings, item: Item) -> list[Question]:
    limit = int(settings.tier_config.get("e2e_questions_per_item", {}).get(item.dataset, 0))
    return [q for q in item.questions if not q.abstention][:limit]


def e2e_arm_for(settings: Settings, arm: str) -> str | None:
    return next((e2e for e2e, base in E2E_ARMS.items() if base == arm and e2e in settings.arms), None)


def _e2e_missing(settings: Settings, arm: str, item: Item) -> bool:
    e2e_arm = e2e_arm_for(settings, arm)
    if e2e_arm is None:
        return False
    current = _notebook_id(settings, arm, item)
    answered = {
        r["question_id"]
        for r in read_jsonl(settings.run_dir / e2e_arm / "answers.jsonl")
        if not r.get("error") and r.get("notebook_id") == current
    }
    return any(q.question_id not in answered for q in _e2e_questions(settings, item))


def _web_relay_with_retry(chat: agnes.WebChat, send: Callable[[agnes.WebChat], dict[str, Any]]) -> dict[str, Any]:
    for attempt, pause in enumerate(RELAY_BACKOFF_S):
        try:
            return send(chat)
        except Exception as exc:
            raise_if_refused(exc)
            if attempt == len(RELAY_BACKOFF_S) - 1:
                raise
            time.sleep(pause)
    raise RuntimeError("unreachable")


def _signed_in_chat(settings: Settings, admin: agnes.Admin, user: agnes.BenchUser) -> agnes.WebChat:
    with _write_lock:
        token = _session_tokens.get(user.user_id)
    if token is None:
        token = admin.sign_in(user.user_id, user.email)
        with _write_lock:
            _session_tokens[user.user_id] = token
    chat = agnes.WebChat(settings.base_url, token)
    chat.archive_history()
    return chat


def _ingest_item(settings: Settings, admin: agnes.Admin, user: agnes.BenchUser, arm: str, item: Item) -> None:
    directory = _item_dir(settings, arm, item)
    if (directory / "notebook.json").exists() and not _e2e_missing(settings, arm, item):
        return
    directory.mkdir(parents=True, exist_ok=True)
    _supersede(directory, ("ingest.jsonl",))
    (directory / "failed.json").unlink(missing_ok=True)
    ingest_id = uuid.uuid4().hex
    agnes.reset_notebook(user.agent_id)
    agnes.read_notebook(user)
    chat = _signed_in_chat(settings, admin, user)
    for session in item.sessions:
        estimate = settings.budget.reserve("relay")
        before_costs = admin.user_costs()
        before_ids = agnes.note_ids(user.agent_id)
        before_notes = agnes.active_note_count(user.agent_id)
        prompt = item.relay(session, instructed=arm == "b1i")
        try:
            result = _web_relay_with_retry(
                chat, lambda c, p=prompt: c.conversation([p], timeout_s=settings.relay_timeout_s)
            )
            status, error = "ok", None
        except ProviderRefused:
            raise
        except Exception as exc:  # noqa: BLE001
            result, status, error = {}, "error", str(exc)[:500]
        row: dict[str, Any] = {
            "session_index": session.index,
            "session_date": session.date_text,
            "status": status,
            "error": error,
            "seconds": result.get("seconds"),
            "chat_session_id": result.get("session_id"),
            "notes_before": before_notes,
            "notes_after": agnes.active_note_count(user.agent_id),
            "notes_backdated": agnes.backdate_notes(agnes.note_ids(user.agent_id) - before_ids, session.date),
            "cost": agnes.cost_delta(before_costs, admin.user_costs(), user.user_id),
        }
        settings.budget.settle("relay", estimate, row["cost"]["cost_usd"])
        append_jsonl(directory / "ingest.jsonl", row)
        if status != "ok":
            (directory / "failed.json").write_text(json.dumps(row))
            return
    _freeze_notebook(directory, user, arm, item, ingest_id)
    _ask_e2e(settings, admin, user, chat, arm, item, ingest_id, directory)


def _ask_e2e(
    settings: Settings,
    admin: agnes.Admin,
    user: agnes.BenchUser,
    chat: agnes.WebChat,
    arm: str,
    item: Item,
    ingest_id: str,
    directory: Path,
) -> None:
    e2e_arm = e2e_arm_for(settings, arm)
    if e2e_arm is not None and not _e2e_item(settings, admin, user, chat, e2e_arm, item, ingest_id):
        (directory / "failed.json").write_text(json.dumps({"reason": "an end-to-end question failed"}))


def _freeze_notebook(directory: Path, user: agnes.BenchUser, arm: str, item: Item, ingest_id: str) -> None:
    notebook = agnes.read_notebook(user)
    (directory / "notebook.md").write_text(notebook.text)
    (directory / "notebook_all.md").write_text(notebook.all_notes_text)
    meta = {k: v for k, v in notebook.__dict__.items() if not k.endswith("text")}
    (directory / "notebook.json").write_text(json.dumps(meta | {"notebook_id": ingest_id}))
    print(
        f"{arm} {item.dataset}/{item.item_id}: {len(item.sessions)} sessions, {notebook.active_notes} notes", flush=True
    )


class CaptureRelayRefused(ValueError):
    pass


def capture_turns(item: Item, session: Session) -> list[str]:
    from src.corporate_memory.personal_signal_pass import typed_text

    turns = item.owner_turns(session)
    for text in turns:
        owner_line = text.rsplit("\n\n", 1)[-1]
        if owner_line not in typed_text(text):
            raise CaptureRelayRefused(
                f"{item.item_id} session {session.index}: the personal signal pass would drop this owner line, so "
                f"B2 would score capture on text it never reads: {owner_line[:120]!r}"
            )
    return turns


def _metered_turns(
    settings: Settings, admin: agnes.Admin, user: agnes.BenchUser, spent: list[dict]
) -> Callable[[Callable[[], None]], None]:
    def metered(send: Callable[[], None]) -> None:
        estimate = settings.budget.reserve("turn")
        before = admin.user_costs()
        try:
            send()
        finally:
            delta = agnes.cost_delta(before, admin.user_costs(), user.user_id)
            settings.budget.settle("turn", estimate, delta["cost_usd"])
            spent.append(delta)

    return metered


def _converse_with_retry(
    settings: Settings, chat: agnes.WebChat, turns: list[str], metered: Callable[[Callable[[], None]], None]
) -> dict[str, Any]:
    for attempt, pause in enumerate(RELAY_BACKOFF_S, start=1):
        try:
            return chat.conversation(turns, timeout_s=settings.relay_timeout_s, metered=metered) | {"attempts": attempt}
        except BudgetExceeded:
            raise
        except Exception as exc:
            raise_if_refused(exc)
            if attempt == len(RELAY_BACKOFF_S):
                raise
            time.sleep(pause)
    raise RuntimeError("unreachable")


def _capture_mode(directory: Path) -> str:
    capture = directory / "capture.json"
    return str(json.loads(capture.read_text()).get("mode", "jobs")) if capture.exists() else ""


def _ingest_captured(settings: Settings, admin: agnes.Admin, user: agnes.BenchUser, item: Item) -> None:
    directory = _item_dir(settings, CAPTURE_ARM, item)
    if (
        (directory / "notebook.json").exists()
        and not _e2e_missing(settings, CAPTURE_ARM, item)
        and _capture_mode(directory) == settings.b2_capture
    ):
        return
    directory.mkdir(parents=True, exist_ok=True)
    _supersede(directory, ("ingest.jsonl", "capture.json"))
    (directory / "failed.json").unlink(missing_ok=True)
    ingest_id = uuid.uuid4().hex
    agnes.require_capture(user)
    agnes.reset_notebook(user.agent_id)
    agnes.retire_unrouted_signals(user)
    agnes.read_notebook(user)
    chat = _signed_in_chat(settings, admin, user)
    before_ids = agnes.note_ids(user.agent_id)
    conversations: dict[str, Session] = {}
    for session in item.sessions:
        turns = capture_turns(item, session)
        spent: list[dict] = []
        try:
            result = _converse_with_retry(settings, chat, turns, _metered_turns(settings, admin, user, spent))
            status, error = "ok", None
        except (ProviderRefused, BudgetExceeded):
            raise
        except Exception as exc:  # noqa: BLE001
            result, status, error = {}, "error", str(exc)[:500]
        row: dict[str, Any] = {
            "session_index": session.index,
            "session_date": session.date_text,
            "status": status,
            "error": error,
            "turns": len(turns),
            "attempts": result.get("attempts"),
            "seconds": result.get("seconds"),
            "chat_session_id": result.get("session_id"),
            "notes_after": agnes.active_note_count(user.agent_id),
            "cost": {k: round(sum(d[k] for d in spent), 6) for k in agnes.TOKEN_KINDS},
        }
        if status == "ok" and settings.b2_capture == "inprocess":
            row["messages_backdated"] = agnes.backdate_conversation(str(result["session_id"]), session.date)
        append_jsonl(directory / "ingest.jsonl", row)
        if status != "ok":
            (directory / "failed.json").write_text(json.dumps(row))
            return
        conversations[str(result["session_id"])] = session
    estimate = settings.budget.reserve("capture")
    try:
        if settings.b2_capture == "inprocess":
            drained = agnes.capture_in_process(user, list(conversations))
            drained["harness_cost_usd"] = round(admin.job_cost(drained["capture_label"]), 6)
        else:
            drained = agnes.drain_capture(
                admin, user, list(conversations), settled_at=time.time(), job_timeout_s=settings.relay_timeout_s
            )
    except agnes.CaptureFailed as exc:
        settings.budget.settle("capture", estimate)
        (directory / "failed.json").write_text(json.dumps({"reason": str(exc)[:500]}))
        return
    settings.budget.settle("capture", estimate, drained.get("cost_usd"))
    written = agnes.notes_with_ids(user, agnes.note_ids(user.agent_id) - before_ids)
    foreign = {
        str(n["id"]) for n in written if n.get("captured_signal_id") and n.get("source_session_id") not in conversations
    }
    agnes.erase_notes(user, foreign)
    written = [n for n in written if str(n["id"]) not in foreign]
    backdated = 0
    for session_id, session in conversations.items():
        ids = {str(n["id"]) for n in written if n.get("source_session_id") == session_id}
        backdated += agnes.backdate_notes(ids, session.date)
    summary = drained | {
        "conversations": len(conversations),
        "turns": sum(len(item.owner_turns(s)) for s in conversations.values()),
        "notes_written": len(written),
        "captured_active": sum(1 for n in written if n.get("captured_signal_id") and n.get("status") == "active"),
        "captured_waiting": sum(1 for n in written if n.get("captured_signal_id") and n.get("status") == "pending"),
        "saved_by_agent": sum(1 for n in written if not n.get("captured_signal_id")),
        "notes_backdated": backdated,
        "notes_unattributed": len(written) - backdated,
        "notes_from_other_conversations_erased": len(foreign),
    }
    (directory / "capture.json").write_text(json.dumps(summary))
    _freeze_notebook(directory, user, CAPTURE_ARM, item, ingest_id)
    _ask_e2e(settings, admin, user, chat, CAPTURE_ARM, item, ingest_id, directory)


def _e2e_item(
    settings: Settings,
    admin: agnes.Admin,
    user: agnes.BenchUser,
    chat: agnes.WebChat,
    e2e_arm: str,
    item: Item,
    ingest_id: str,
) -> bool:
    path = settings.run_dir / e2e_arm / "answers.jsonl"
    done = {r["question_id"] for r in read_jsonl(path) if not r.get("error") and r.get("notebook_id") == ingest_id}
    ok = True
    for question in _e2e_questions(settings, item):
        if question.question_id in done:
            continue
        estimate = settings.budget.reserve("relay")
        before_costs = admin.user_costs()
        prompt = f"On {question.today}: {question.question}"
        result: dict[str, Any] = {}
        try:
            result = _web_relay_with_retry(chat, lambda c, p=prompt: c.ask(p, timeout_s=settings.relay_timeout_s))
            response, error = str(result.get("answer") or "").strip(), None
        except ProviderRefused:
            raise
        except Exception as exc:  # noqa: BLE001
            response, error = "", str(exc)[:300]
            ok = False
        spent = agnes.cost_delta(before_costs, admin.user_costs(), user.user_id)
        settings.budget.settle("relay", estimate, spent["cost_usd"])
        append_jsonl(
            path,
            _answer_row(item, question, response, error, 0)
            | {
                "cost": spent,
                "notebook_id": ingest_id,
                "chat_session_id": result.get("session_id") if error is None else None,
                "tools": result.get("tools") if error is None else None,
            },
        )
    return ok


def _reap_until(stop: threading.Event, max_age_s: float) -> None:
    while not stop.wait(120):
        try:
            removed = agnes.reap_stale_sandboxes(max_age_s)
        except Exception as exc:  # noqa: BLE001
            print(f"sandbox reaper failed: {exc}", flush=True)
            continue
        if removed:
            print(f"reaped {removed} stale sandboxes", flush=True)


def ingest(settings: Settings, items: list[Item]) -> None:
    admin = agnes.Admin(settings.base_url, settings.admin_token)
    pool = agnes.provision_pool(admin, settings.instance_dir, settings.pool_size)
    stop = threading.Event()
    reaper = threading.Thread(target=_reap_until, args=(stop, settings.relay_timeout_s + 120), daemon=True)
    reaper.start()
    try:
        _ingest_arms(settings, admin, pool, items)
    finally:
        stop.set()


def _ingest_arms(settings: Settings, admin: agnes.Admin, pool: list[agnes.BenchUser], items: list[Item]) -> None:
    for arm in INGEST_ORDER:
        if arm not in settings.arms:
            continue
        if arm == CAPTURE_ARM:
            admin.configure(agnes.CAPTURE_SECTIONS)
        work: queue.Queue[Item] = queue.Queue()
        for item in items:
            if arm != CAPTURE_ARM or item.dataset in CAPTURE_DATASETS:
                work.put(item)
        refused = threading.Event()

        def worker(
            user: agnes.BenchUser, arm: str = arm, work: queue.Queue[Item] = work, refused: threading.Event = refused
        ) -> None:
            while not refused.is_set():
                try:
                    item = work.get_nowait()
                except queue.Empty:
                    return
                try:
                    if arm == CAPTURE_ARM:
                        _ingest_captured(settings, admin, user, item)
                    else:
                        _ingest_item(settings, admin, user, arm, item)
                except ProviderRefused:
                    refused.set()
                    raise

        with ThreadPoolExecutor(max_workers=len(pool)) as executor:
            list(executor.map(worker, pool))


def _answer_row(item: Item, question: Question, response: str, error: str | None, context_chars: int) -> dict:
    return {
        "dataset": item.dataset,
        "item_id": item.item_id,
        "question_id": question.question_id,
        "kind": question.kind,
        "category_code": question.category_code,
        "abstention": question.abstention,
        "question": question.question,
        "gold": question.answer,
        "response": response,
        "error": error,
        "context_chars": context_chars,
    }


def _context(settings: Settings, arm: str, item: Item, question: Question) -> tuple[str, dict] | None:
    if arm == "a0":
        return "", {}
    if arm == "a1":
        return item.history(), {}
    if arm == "a2":
        turns = retrieval.top_turns(item, question.question, k=A2_TOP_K)
        retrieved = [t["turn_id"] for t in turns if t["turn_id"]]
        recall = None
        if question.evidence and item.dataset == "locomo":
            recall = round(sum(1 for e in question.evidence if e in retrieved) / len(question.evidence), 3)
        return retrieval.render(turns), {"evidence_recall": recall}
    directory = _item_dir(settings, arm, item)
    if not (directory / "notebook.json").exists():
        return None
    return (directory / "notebook.md").read_text(), {"notebook_id": _notebook_id(settings, arm, item)}


def _notebook_id(settings: Settings, arm: str, item: Item) -> str | None:
    meta = _item_dir(settings, arm, item) / "notebook.json"
    return json.loads(meta.read_text()).get("notebook_id") if meta.exists() else None


def current_for(settings: Settings, arm: str, item: Item, row: dict) -> bool:
    if arm in NOTEBOOK_ARMS:
        return row.get("notebook_id") == _notebook_id(settings, arm, item)
    if arm in E2E_ARMS:
        return row.get("notebook_id") == _notebook_id(settings, E2E_ARMS[arm], item)
    return True


def _still_valid(settings: Settings, arm: str, item: Item, row: dict) -> bool:
    return not row.get("error") and current_for(settings, arm, item, row)


def answer(settings: Settings, items: list[Item], arm: str) -> None:
    from src.observability.llm_context import llm_context

    path = settings.run_dir / arm / "answers.jsonl"
    by_id = {item.item_id: item for item in items}
    done = {
        row["question_id"]
        for row in latest(read_jsonl(path))
        if row["item_id"] in by_id and _still_valid(settings, arm, by_id[row["item_id"]], row)
    }
    extractor = _extractor(settings.answerer_model)
    pending = [(item, q) for item in items for q in item.questions if q.question_id not in done]

    def one(pair: tuple[Item, Question]) -> dict | None:
        item, question = pair
        context = _context(settings, arm, item, question)
        if context is None:
            return None
        text, extra = context
        estimate = settings.budget.reserve("answer")
        with llm_context(workload="memory_benchmark", purpose=f"answer:{arm}"):
            try:
                response = answerer.answer(extractor, context=text, today=question.today, question=question.question)
                error = None
            except Exception as exc:  # noqa: BLE001
                raise_if_refused(exc)
                response, error = "", str(exc)[:300]
        settings.budget.settle("answer", estimate)
        return _answer_row(item, question, response, error, len(text)) | extra

    for row in map_until_refused(settings.workers, one, pending):
        if row is not None:
            append_jsonl(path, row)
    print(f"{arm}: answered {len(pending)} questions", flush=True)


def _judge_error(exc: Exception) -> dict:
    return {"correct": False, "label": "ERROR", "reasoning": str(exc)[:300]}


def _unanswered(row: dict) -> dict:
    return {"correct": False, "label": "ERROR", "reasoning": f"not judged, the answer errored: {row['error']}"[:300]}


def _judge_row(extractor: Any, row: dict, reuse_j: dict | None = None) -> dict:
    if row["dataset"] == "longmemeval":
        verdict = scoring.lme_judge(
            extractor,
            kind=row["kind"],
            abstention=row["abstention"],
            question=row["question"],
            answer=row["gold"],
            response=row["response"],
        )
        return row | {"j": verdict, "f1": None}
    f1 = scoring.locomo_f1(row["response"], row["gold"], row["category_code"])
    if row["abstention"]:
        verdict = scoring.lme_judge(
            extractor, kind=row["kind"], abstention=True, question=row["question"], answer="", response=row["response"]
        )
        return row | {"j": verdict, "f1": f1}
    return row | locomo_verdicts(extractor, row, reuse_j) | {"f1": f1}


def locomo_verdicts(extractor: Any, row: dict, reuse_j: dict | None = None) -> dict:
    verdict = reuse_j or scoring.j_judge(
        extractor, question=row["question"], gold_answer=row["gold"], response=row["response"]
    )
    try:
        strict = scoring.strict_judge(extractor, question=row["question"], answer=row["gold"], response=row["response"])
    except Exception as exc:  # noqa: BLE001
        raise_if_refused(exc)
        strict = _judge_error(exc)
    return {"j": verdict, "strict": strict}


def judge_key(judge_model: str, epoch: str = "") -> str:
    material = judge_model + "\n" + Path(scoring.__file__).read_text() + (f"\n{epoch}" if epoch else "")
    return hashlib.sha256(material.encode()).hexdigest()[:12]


def _judge_epoch(settings: Settings, arm: str) -> str:
    path = settings.run_dir / arm / "judge_epoch"
    if settings.rejudge:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(uuid.uuid4().hex)
    return path.read_text().strip() if path.exists() else ""


def judge(settings: Settings, arm: str) -> None:
    from src.observability.llm_context import llm_context

    current_judge = judge_key(settings.judge_model, _judge_epoch(settings, arm))

    rows = sorted(read_jsonl(settings.run_dir / arm / "answers.jsonl"), key=lambda r: r.get("error") is None)
    answers = list({r["question_id"]: r for r in rows}.values())
    path = settings.run_dir / arm / "judged.jsonl"
    verdicts = {row["question_id"]: row for row in latest(read_jsonl(path))}

    def kept_j(row: dict) -> dict | None:
        prior = verdicts.get(row["question_id"])
        if (
            prior is None
            or prior["j"]["label"] == "ERROR"
            or prior["response"] != row["response"]
            or prior.get("notebook_id") != row.get("notebook_id")
            or prior.get("judge_key") != current_judge
        ):
            return None
        return prior["j"]

    pending = [
        row
        for row in answers
        if kept_j(row) is None or (verdicts[row["question_id"]].get("strict") or {}).get("label") == "ERROR"
    ]
    extractor = _extractor(settings.judge_model)

    def one(row: dict) -> dict:
        if row.get("error"):
            return row | {"j": _unanswered(row), "f1": None, "judge_key": current_judge}
        estimate = settings.budget.reserve("judge")
        with llm_context(workload="memory_benchmark", purpose=f"judge:{arm}"):
            try:
                judged = _judge_row(extractor, row, kept_j(row)) | {"judge_key": current_judge}
            except Exception as exc:  # noqa: BLE001
                raise_if_refused(exc)
                judged = row | {"j": _judge_error(exc), "f1": None}
        settings.budget.settle("judge", estimate)
        return judged

    for row in map_until_refused(settings.workers, one, pending):
        append_jsonl(path, row)
    print(f"{arm}: judged {len(pending)} answers", flush=True)


def _classify(extractor: Any, row: dict, directory: Path) -> str:
    meta = json.loads((directory / "notebook.json").read_text())
    delivered = (directory / "notebook.md").read_text()
    if scoring.notes_contain(extractor, notes=delivered, question=row["question"], answer=row["gold"]):
        return "written, not used"
    all_notes = (directory / "notebook_all.md").read_text()
    if meta["shadowed_notes"] and scoring.notes_contain(
        extractor, notes=all_notes, question=row["question"], answer=row["gold"]
    ):
        return "shadowed by the budget"
    return "never written"


def diagnose(settings: Settings, items: list[Item], arm: str) -> None:
    from src.observability.llm_context import llm_context

    by_id = {item.item_id: item for item in items}
    judged = latest(read_jsonl(settings.run_dir / arm / "judged.jsonl"))
    path = settings.run_dir / arm / "diagnosis.jsonl"
    done = {
        row["question_id"]: row.get("verdict_key")
        for row in latest(read_jsonl(path))
        if not row["outcome"].startswith("diagnosis error")
    }
    extractor = _extractor(settings.judge_model)

    def one(row: dict) -> dict:
        key = verdict_key(row)
        if row["j"]["correct"]:
            return {"question_id": row["question_id"], "outcome": "correct", "verdict_key": key}
        if row["j"]["label"] == "ERROR":
            return {"question_id": row["question_id"], "outcome": "not judged", "verdict_key": key}
        if row["abstention"]:
            return {"question_id": row["question_id"], "outcome": "abstention missed", "verdict_key": key}
        directory = _item_dir(settings, arm, by_id[row["item_id"]])
        estimate = settings.budget.reserve("diagnose")
        with llm_context(workload="memory_benchmark", purpose=f"diagnose:{arm}"):
            try:
                outcome = _classify(extractor, row, directory)
            except Exception as exc:  # noqa: BLE001
                raise_if_refused(exc)
                outcome = f"diagnosis error: {str(exc)[:120]}"
        settings.budget.settle("diagnose", estimate)
        return {"question_id": row["question_id"], "outcome": outcome, "verdict_key": key}

    pending = [row for row in judged if row["item_id"] in by_id and done.get(row["question_id"]) != verdict_key(row)]
    for result in map_until_refused(settings.workers, one, pending):
        append_jsonl(path, result)
    print(f"{arm}: diagnosed {len(pending)} answers", flush=True)
