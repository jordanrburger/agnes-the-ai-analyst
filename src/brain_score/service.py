from __future__ import annotations

import enum
import logging
import re
import time
from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.api.certified_queries import readable_certified_query, readable_query_ids
from app.api.metric_catalog import readable_metric, readable_metric_ids
from app.auth.access import is_user_admin
from app.auth.super_admin import group_display_name, holds_full_data_access, super_admin_mode
from app.auth.view_as import viewer_still_permitted
from app.instance_config import get_brain_score_settings
from src.brain_score import plan as planning
from src.brain_score.access import may_use_persona, visible_fields
from src.brain_score.checks import AmbiguousFigure, DeriveTooSlow, NoCheckableClaim, derive_checks
from src.brain_score.types import DerivedChecks
from src.repositories import (
    brain_score_repo,
    certified_queries_repo,
    metric_repo,
    user_group_members_repo,
    users_repo,
)
from src.repositories.brain_score_pg import StaleExpectation
from src.service_accounts import is_person

logger = logging.getLogger(__name__)

TITLE_MAX = 200
LABEL_MAX = 200
QUESTION_MAX = 2000
EXPECTED_MAX = 16000
REPEATS_MIN = 1
REPEATS_MAX = 5
MAX_PERSONAS = 20
MAX_QUESTIONS = 200
MAX_SETS = 500
PEOPLE_READ = 50
PEOPLE_SHOWN = 20
RUNS_SHOWN = 20
FULL_DATA_NOTE = "Full data access"
CHECKS_UNAVAILABLE_MESSAGE = "The assistant could not read the expected answer right now. Nothing was saved; try again."
AUTHORING_DEADLINE_S = 210.0
CHECKS_TOO_SLOW_MESSAGE = (
    "Reading the expected answers took too long. Nothing was saved; save fewer different answers at once."
)
RESTRICTED_DEFINITION = "A definition you cannot read"

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")
_LINE_BREAK = re.compile(r"[\t\n\r]")
_PATH_KEYS = {"certified_query": "certified_query_id", "metric": "metric_id"}
QUERY_MAX = 200


class Unset(enum.Enum):
    UNSET = "unset"


UNSET = Unset.UNSET


class BrainScoreRefusal(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        field: str | None = None,
        persona_id: str | None = None,
        run_id: str | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.field = field
        self.persona_id = persona_id
        self.run_id = run_id


def _invalid(field: str, message: str) -> BrainScoreRefusal:
    return BrainScoreRefusal(422, "invalid_text", message, field=field)


def _checked_text(value: Any, field: str, limit: int, *, multiline: bool) -> str:
    if not isinstance(value, str):
        raise _invalid(field, "Write this as text.")
    if len(value) > limit:
        raise _invalid(field, f"Keep this to {limit:,} characters or fewer.")
    if _CONTROL.search(value):
        raise _invalid(field, "Remove the control or text-direction characters.")
    if not multiline and _LINE_BREAK.search(value):
        raise _invalid(field, "Keep this on one line.")
    return value


def _line(value: Any, field: str, limit: int) -> str:
    text = _checked_text(value, field, limit, multiline=False).strip()
    if not text:
        raise _invalid(field, "This can't be empty.")
    return text


def _question_text(value: Any) -> str:
    text = _checked_text(value, "question", QUESTION_MAX, multiline=True)
    if not text.strip():
        raise _invalid("question", "Write the question.")
    return text


def _answer_texts(expected_text: str | None, per_persona: dict[str, str]) -> None:
    if expected_text is not None:
        _checked_text(expected_text, "expected_text", EXPECTED_MAX, multiline=True)
    for persona_id, text in per_persona.items():
        _checked_text(text, f"per_persona.{persona_id}", EXPECTED_MAX, multiline=True)


def _checked_repeats(repeats: Any) -> int:
    if isinstance(repeats, bool) or not isinstance(repeats, int) or not REPEATS_MIN <= repeats <= REPEATS_MAX:
        raise BrainScoreRefusal(
            422,
            "invalid_repeats",
            f"Ask a question {REPEATS_MIN} to {REPEATS_MAX} times.",
            field="repeats",
        )
    return repeats


def _set_or_404(repo: Any, set_id: str) -> dict:
    found = repo.get_set(set_id)
    if found is None:
        raise BrainScoreRefusal(404, "set_not_found", "There is no Brain Score set with this id.")
    return found


def _archived() -> BrainScoreRefusal:
    return BrainScoreRefusal(409, "set_archived", "This set is archived. Unarchive it to change it.")


def _refuse_archived(found: dict) -> None:
    if found["archived_at"] is not None:
        raise _archived()


def _writable_set(repo: Any, set_id: str) -> dict:
    found = _set_or_404(repo, set_id)
    _refuse_archived(found)
    return found


def _question_or_404(repo: Any, question_id: str) -> dict:
    found = repo.get_question(question_id)
    if found is None or found["archived_at"] is not None:
        raise BrainScoreRefusal(404, "question_not_found", "There is no question with this id.")
    return found


def _not_permitted(persona_id: str | None) -> BrainScoreRefusal:
    return BrainScoreRefusal(
        403,
        "persona_not_permitted",
        "You may not view as this person, so you can't use them as a persona.",
        persona_id=persona_id,
    )


def _display_name(user: dict | None) -> str | None:
    if not user:
        return None
    return user.get("name") or user.get("email")


def _usd(value: Any) -> float | None:
    return None if value is None else float(Decimal(value))


def _set_out(row: dict) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "pinned": bool(row["pinned"]),
        "archived_at": row["archived_at"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _persona_out(row: dict, may_view: bool, run_blocked_reason: str | None) -> dict:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "label": row["label"],
        "reach_note": row["reach_note"],
        "may_view": may_view,
        "run_blocked_reason": run_blocked_reason,
    }


def _readable_definition(caller: dict, kind: str, ident: str) -> dict | None:
    if kind == "certified_query":
        return readable_certified_query(ident, caller, None)
    return readable_metric(ident, caller, None)


def _definition_name(kind: str, found: dict | None) -> str | None:
    if not found:
        return None
    if kind == "certified_query":
        return found.get("title")
    return found.get("display_name") or found.get("name")


def _sent_path(trusted_path: dict) -> dict | None:
    kind = trusted_path.get("kind")
    ident = trusted_path.get("id")
    key = _PATH_KEYS.get(kind) if isinstance(kind, str) else None
    if key is None or not isinstance(ident, str) or not ident:
        return None
    return {key: ident}


def _stored_path(caller: dict, trusted_path: dict | None) -> dict | None:
    if trusted_path is None:
        return None
    kind = trusted_path.get("kind")
    ident = trusted_path.get("id")
    key = _PATH_KEYS.get(kind) if isinstance(kind, str) else None
    if key is None or not isinstance(ident, str) or not ident or _readable_definition(caller, str(kind), ident) is None:
        raise BrainScoreRefusal(
            422,
            "unknown_definition",
            "Pick a certified query or metric that exists.",
            field="trusted_path",
        )
    return {key: ident}


def _stored_ref(stored: dict | None) -> tuple[str, str] | None:
    if not stored:
        return None
    for kind, key in _PATH_KEYS.items():
        ident = stored.get(key)
        if ident:
            return kind, str(ident)
    return None


def _path_names(caller: dict, rows: list[dict]) -> dict[tuple[str, str], str]:
    refs = {ref for ref in (_stored_ref(row["trusted_path"]) for row in rows) if ref is not None}
    queries = certified_queries_repo().get_many(sorted(ident for kind, ident in refs if kind == "certified_query"))
    metrics = {
        ident: found
        for ident in sorted(ident for kind, ident in refs if kind == "metric")
        if (found := metric_repo().get(ident)) is not None
    }
    readable = {
        "certified_query": readable_query_ids(queries.values(), caller, None),
        "metric": readable_metric_ids(list(metrics.values()), caller, None),
    }
    names: dict[tuple[str, str], str] = {}
    for kind, ident in refs:
        found = queries.get(ident) if kind == "certified_query" else metrics.get(ident)
        if found is None:
            names[(kind, ident)] = ident
            continue
        shown = _definition_name(kind, found) if ident in readable[kind] else None
        names[(kind, ident)] = shown or RESTRICTED_DEFINITION
    return names


def _path_out(stored: dict | None, names: dict[tuple[str, str], str]) -> dict | None:
    ref = _stored_ref(stored)
    if ref is None:
        return None
    return {"kind": ref[0], "id": ref[1], "name": names[ref]}


def _expectation_out(row: dict, visible: bool) -> dict:
    item: dict[str, Any] = {"persona_id": row["persona_id"], "version": row["version"]}
    if visible:
        item["expected_text"] = row["expected_text"]
        item["checks_summary"] = row["checks_summary"]
    else:
        item["content_hidden"] = True
    return item


def _question_out(
    row: dict,
    expectations: list[dict],
    visible: dict[str, bool],
    names: dict[tuple[str, str], str],
) -> dict:
    return {
        "id": row["id"],
        "position": row["position"],
        "question": row["question"],
        "repeats": row["repeats"],
        "trusted_path": _path_out(row["trusted_path"], names),
        "expectations": [_expectation_out(e, visible.get(e["persona_id"], False)) for e in expectations],
    }


def _saved_question_out(repo: Any, caller: dict, saved: dict, visible: dict[str, bool]) -> dict:
    expectations = [e for e in repo.list_expectations(saved["set_id"]) if e["question_id"] == saved["id"]]
    return _question_out(saved, expectations, visible, _path_names(caller, [saved]))


def _breakdown(run: dict | None) -> dict:
    if not run:
        return {}
    found = run.get("breakdown")
    return found if isinstance(found, dict) else {}


def _access(run: dict | None) -> list[int] | None:
    access = _breakdown(run).get("access")
    if isinstance(access, (list, tuple)) and len(access) == 2 and (access[1] or 0) > 0:
        return [int(access[0]), int(access[1])]
    return None


def _leaks(run: dict | None) -> int:
    return int(_breakdown(run).get("leaks") or 0)


def _finished(run: dict | None) -> bool:
    return run is not None and run["status"] == "finished"


def _coverage(run: dict) -> dict:
    found = run.get("coverage")
    coverage = found if isinstance(found, dict) else {}
    return {
        "done": int(coverage.get("done") or 0),
        "ended": int(coverage.get("ended") or 0),
        "planned": int(coverage.get("planned") or 0),
    }


def _run_out(run: dict, open_drifts: int, started_by_name: str | None) -> dict:
    finished = _finished(run)
    return {
        "id": run["id"],
        "set_id": run["set_id"],
        "status": run["status"],
        "stop_reason": run.get("stop_reason"),
        "score": run["score"] if finished else None,
        "change": _breakdown(run).get("change"),
        "complete": finished,
        "coverage": _coverage(run),
        "leaks": _leaks(run),
        "open_drifts": open_drifts,
        "cost_usd": _usd(run["cost_usd"]),
        "budget_usd": _usd(run["budget_usd"]),
        "estimate_usd": _usd(run["estimate_usd"]),
        "started_at": run["started_at"],
        "finished_at": run["finished_at"],
        "started_by": run["started_by"],
        "started_by_name": started_by_name,
    }


def run_rows(runs: list[dict]) -> list[dict]:
    drifts = brain_score_repo().open_drift_counts([r["id"] for r in runs])
    people = users_repo().get_info_by_ids(list({r["started_by"] for r in runs}))
    return [_run_out(r, drifts.get(r["id"], 0), _display_name(people.get(r["started_by"]))) for r in runs]


def run_row(run: dict) -> dict:
    return run_rows([run])[0]


def _set_row(row: dict) -> dict:
    run = row.get("last_run")
    finished = _finished(run)
    return {
        "id": row["id"],
        "title": row["title"],
        "question_count": int(row["question_count"]),
        "persona_count": int(row["persona_count"]),
        "score": run["score"] if run and finished else None,
        "change": _breakdown(run).get("change"),
        "complete": finished,
        "access": _access(run),
        "needs_attention": {
            "leaks": _leaks(run),
            "open_drifts": int(row["open_drifts"]),
            "incomplete": bool(run) and not finished and run["status"] not in ("queued", "running"),
        },
        "last_run_at": run["started_at"] if run else None,
        "last_run_cost_usd": _usd(run["cost_usd"]) if run else None,
        "pinned": bool(row["pinned"]),
        "archived_at": row["archived_at"],
    }


def create_set(caller: dict, title: str) -> dict:
    clean = _line(title, "title", TITLE_MAX)
    repo = brain_score_repo()
    if repo.count_sets() >= MAX_SETS:
        raise BrainScoreRefusal(
            409, "too_many_sets", f"This instance already has {MAX_SETS} sets. Delete or reuse one first."
        )
    return _set_out(repo.create_set(clean, caller["id"]))


def get_set(caller: dict, set_id: str) -> dict:
    return _set_out(_set_or_404(brain_score_repo(), set_id))


def get_writable_set(caller: dict, set_id: str) -> dict:
    return _set_out(_writable_set(brain_score_repo(), set_id))


def rename_set(caller: dict, set_id: str, title: str) -> dict:
    clean = _line(title, "title", TITLE_MAX)
    repo = brain_score_repo()
    _writable_set(repo, set_id)
    try:
        return _set_out(repo.update_set(set_id, title=clean))
    except ValueError:
        raise BrainScoreRefusal(404, "set_not_found", "There is no Brain Score set with this id.") from None


def archive_set(caller: dict, set_id: str) -> dict:
    repo = brain_score_repo()
    _set_or_404(repo, set_id)
    repo.archive_set(set_id)
    return _set_out(_set_or_404(repo, set_id))


def unarchive_set(caller: dict, set_id: str) -> dict:
    repo = brain_score_repo()
    _set_or_404(repo, set_id)
    repo.unarchive_set(set_id)
    return _set_out(_set_or_404(repo, set_id))


def pin_set(caller: dict, set_id: str) -> dict:
    repo = brain_score_repo()
    _writable_set(repo, set_id)
    try:
        repo.pin_set(set_id)
    except ValueError as exc:
        if str(exc) == "set_archived":
            raise _archived() from None
        raise BrainScoreRefusal(404, "set_not_found", "There is no Brain Score set with this id.") from None
    return _set_out(_set_or_404(repo, set_id))


def list_sets(caller: dict, *, archived: bool = False) -> list[dict]:
    return [_set_row(row) for row in brain_score_repo().list_sets(archived=archived)]


def summary(caller: dict) -> dict | None:
    repo = brain_score_repo()
    headline = repo.headline_set()
    if headline is None:
        return None
    row = next((s for s in repo.list_sets() if s["id"] == headline["id"]), None)
    if row is None:
        return None
    out = _set_row(row)
    scored = row.get("last_run") if _finished(row.get("last_run")) else repo.latest_finished_run(out["id"])
    return {
        "set_id": out["id"],
        "title": out["title"],
        "score": scored["score"] if scored else None,
        "change": _breakdown(scored).get("change"),
        "needs_attention": {
            "leaks": out["needs_attention"]["leaks"],
            "open_drifts": out["needs_attention"]["open_drifts"],
        },
    }


def set_detail(caller: dict, set_id: str) -> dict:
    repo = brain_score_repo()
    found = _set_or_404(repo, set_id)
    rows = planning.SetRows.load(set_id)
    personas = rows.personas
    visible = {p["id"]: visible_fields(caller["id"], p["user_id"]) for p in personas}
    by_question: dict[str, list[dict]] = defaultdict(list)
    for expectation in rows.expectations:
        by_question[expectation["question_id"]].append(expectation)
    names = _path_names(caller, rows.questions)
    questions = [_question_out(q, by_question[q["id"]], visible, names) for q in rows.questions]
    runs = repo.list_runs(set_id, limit=RUNS_SHOWN)
    settings = get_brain_score_settings()
    chosen = planning.select_pairs(set_id, caller_user_id=caller["id"], persona_ids=None, rows=rows, may_use=visible)
    per_answer, estimate = planning.estimate_plan(set_id, len(chosen.slots))
    blocked = {b["persona_id"]: b["reason"] for b in chosen.blocked_personas}
    return {
        "set": _set_out(found),
        "questions": questions,
        "personas": [_persona_out(p, visible[p["id"]], blocked.get(p["id"])) for p in personas],
        "cost": {
            "next_estimate_usd": _usd(estimate),
            "next_answers": len(chosen.slots),
            "per_answer_usd": _usd(per_answer),
            "budget_usd": settings.default_budget_usd,
            "last_run_usd": _usd(runs[0]["cost_usd"]) if runs else None,
            "month_usd": _usd(repo.month_cost_usd()),
        },
        "runs": run_rows(runs),
    }


def _asked_by(persona_ids: list[str], personas: dict[str, dict]) -> list[str]:
    asked = list(dict.fromkeys(persona_ids))
    if not asked:
        raise BrainScoreRefusal(
            422, "unknown_persona", "Choose at least one person who asks this question.", field="persona_ids"
        )
    if len(asked) > MAX_PERSONAS:
        raise BrainScoreRefusal(
            422, "unknown_persona", f"At most {MAX_PERSONAS} people can ask one question.", field="persona_ids"
        )
    if any(pid not in personas for pid in asked):
        raise BrainScoreRefusal(
            422, "unknown_persona", "Choose people who are personas of this set.", field="persona_ids"
        )
    return asked


def _refuse_stray_answers(per_persona: dict[str, str], asked: list[str]) -> None:
    if any(pid not in asked for pid in per_persona):
        raise BrainScoreRefusal(
            422,
            "unknown_persona",
            "Give a separate answer only for people who ask this question.",
            field="per_persona",
        )


def _usable(caller_id: str, persona_ids: set[str], personas: dict[str, dict]) -> dict[str, bool]:
    return {pid: may_use_persona(caller_id, personas[pid]["user_id"]) for pid in persona_ids if pid in personas}


def _answer_for(persona_id: str, expected_text: str | None, per_persona: dict[str, str]) -> tuple[str, str]:
    if persona_id in per_persona:
        return per_persona[persona_id], f"per_persona.{persona_id}"
    if expected_text is None:
        raise BrainScoreRefusal(
            422, "missing_expected_text", "Write the expected answer for everyone who asks.", field="expected_text"
        )
    return expected_text, "expected_text"


def _derive(question: str, texts: list[tuple[str, str]]) -> dict[str, DerivedChecks]:
    derived: dict[str, DerivedChecks] = {}
    deadline = time.monotonic() + AUTHORING_DEADLINE_S
    for text, field in texts:
        if text in derived:
            continue
        try:
            derived[text] = derive_checks(question, text, deadline)
        except DeriveTooSlow:
            raise BrainScoreRefusal(503, "checks_unavailable", CHECKS_TOO_SLOW_MESSAGE) from None
        except NoCheckableClaim as exc:
            raise BrainScoreRefusal(422, "no_checkable_claim", exc.message, field=field) from None
        except AmbiguousFigure as exc:
            raise BrainScoreRefusal(422, "ambiguous_figure", exc.message, field=field) from None
        except Exception:
            logger.exception("Brain Score could not derive checks from an expected answer")
            raise BrainScoreRefusal(503, "checks_unavailable", CHECKS_UNAVAILABLE_MESSAGE) from None
    return derived


def _expectation_write(persona_id: str, text: str, derived: DerivedChecks, version: int | None) -> dict:
    return {
        "persona_id": persona_id,
        "expected_text": text,
        "checks": derived.checks.to_json(),
        "checks_summary": derived.summary,
        "expected_version": version,
    }


def _save(
    repo: Any,
    set_id: str,
    question_id: str | None,
    fields: dict,
    expectations: list[dict],
    removed: list[str],
    changed_by: str,
) -> dict:
    try:
        saved: dict = repo.save_question(set_id, question_id, fields, expectations, removed, changed_by)
    except StaleExpectation as exc:
        raise BrainScoreRefusal(
            409,
            "expectation_changed",
            "Someone changed this expected answer while you edited it. Reload to see their version.",
            persona_id=exc.persona_id,
        ) from None
    except ValueError as exc:
        if str(exc) == "question_not_found":
            raise BrainScoreRefusal(404, "question_not_found", "There is no question with this id.") from None
        if str(exc) == "set_not_found":
            raise BrainScoreRefusal(404, "set_not_found", "There is no Brain Score set with this id.") from None
        raise
    return saved


def add_question(
    caller: dict,
    set_id: str,
    *,
    question: str,
    expected_text: str | None,
    per_persona: dict[str, str],
    persona_ids: list[str],
    trusted_path: dict | None,
    repeats: int = 1,
) -> dict:
    question = _question_text(question)
    _answer_texts(expected_text, per_persona)
    repeats = _checked_repeats(repeats)
    repo = brain_score_repo()
    _writable_set(repo, set_id)
    if len(repo.list_questions(set_id)) >= MAX_QUESTIONS:
        raise BrainScoreRefusal(
            409, "too_many_questions", f"A set holds at most {MAX_QUESTIONS} questions. Remove one first."
        )
    personas = {p["id"]: p for p in repo.list_personas(set_id)}
    asked = _asked_by(persona_ids, personas)
    usable = _usable(caller["id"], {*asked, *per_persona}, personas)
    for pid in [*asked, *per_persona]:
        if not usable.get(pid, True):
            raise _not_permitted(pid)
    _refuse_stray_answers(per_persona, asked)
    answers = {pid: _answer_for(pid, expected_text, per_persona) for pid in asked}
    stored_path = _stored_path(caller, trusted_path)
    derived = _derive(question, [answers[pid] for pid in asked])
    expectations = [_expectation_write(pid, answers[pid][0], derived[answers[pid][0]], None) for pid in asked]
    fields = {"question": question, "trusted_path": stored_path, "repeats": repeats}
    saved = _save(repo, set_id, None, fields, expectations, [], caller["id"])
    return _saved_question_out(repo, caller, saved, dict.fromkeys(asked, True))


def _edited_path(caller: dict, trusted_path: dict | None | Unset, stored: dict | None) -> dict | None | Unset:
    if trusted_path is UNSET:
        return UNSET
    if trusted_path is None:
        return None if stored is not None else UNSET
    if _sent_path(trusted_path) == stored:
        return UNSET
    return _stored_path(caller, trusted_path)


def _refuse_bad_removals(removals: list[str], asked: list[str], personas: dict[str, dict]) -> None:
    if any(pid not in personas for pid in removals):
        raise BrainScoreRefusal(
            422, "unknown_persona", "Remove only people who are personas of this set.", field="remove_persona_ids"
        )
    if any(pid in asked for pid in removals):
        raise BrainScoreRefusal(
            422,
            "unknown_persona",
            "A person can't both ask this question and be removed from it.",
            field="remove_persona_ids",
        )


def edit_question(
    caller: dict,
    question_id: str,
    *,
    question: str,
    expected_text: str | None,
    per_persona: dict[str, str],
    persona_ids: list[str],
    trusted_path: dict | None | Unset = UNSET,
    repeats: int | None,
    versions: dict[str, int],
    remove_persona_ids: list[str] | None = None,
) -> dict:
    question = _question_text(question)
    _answer_texts(expected_text, per_persona)
    if repeats is not None:
        repeats = _checked_repeats(repeats)
    repo = brain_score_repo()
    current = _question_or_404(repo, question_id)
    set_id = current["set_id"]
    _writable_set(repo, set_id)
    personas = {p["id"]: p for p in repo.list_personas(set_id)}
    asked = _asked_by(persona_ids, personas)
    removals = list(dict.fromkeys(remove_persona_ids or []))
    _refuse_bad_removals(removals, asked, personas)
    existing = {e["persona_id"]: e for e in repo.list_expectations(set_id) if e["question_id"] == question_id}
    usable = _usable(caller["id"], {*asked, *existing, *per_persona, *removals}, personas)
    for pid in [*asked, *per_persona]:
        if not usable.get(pid, True) and (pid in per_persona or pid not in existing):
            raise _not_permitted(pid)
    for pid in removals:
        if not usable[pid]:
            raise _not_permitted(pid)
    _refuse_stray_answers(per_persona, asked)
    question_changed = question != current["question"]
    hidden = [pid for pid in existing if not usable[pid]]
    if question_changed and hidden:
        raise BrainScoreRefusal(
            403,
            "hidden_expectations",
            "Someone you may not view as has an expected answer to this question, so you can't reword it. "
            "Ask an admin who may view as them.",
            persona_id=hidden[0],
        )
    changes: list[tuple[str, tuple[str, str], int | None]] = []
    for pid in asked:
        if not usable[pid]:
            continue
        answer = _answer_for(pid, expected_text, per_persona)
        old = existing.get(pid)
        if old is None:
            changes.append((pid, answer, None))
        elif old["expected_text"] != answer[0]:
            if pid not in versions:
                raise BrainScoreRefusal(
                    422,
                    "version_required",
                    "Send the version of each expected answer you change.",
                    field="versions",
                    persona_id=pid,
                )
            changes.append((pid, answer, versions[pid]))
        elif question_changed:
            changes.append((pid, answer, old["version"]))
    removed = [pid for pid in removals if pid in existing]
    if question_changed:
        listed = {pid for pid, _, _ in changes}
        for pid, old in existing.items():
            if pid not in listed and pid not in removed:
                changes.append((pid, (old["expected_text"], f"per_persona.{pid}"), old["version"]))
    path = _edited_path(caller, trusted_path, current["trusted_path"])
    fields: dict[str, Any] = {}
    if question_changed:
        fields["question"] = question
    if path is not UNSET:
        fields["trusted_path"] = path
    if repeats is not None and repeats != current["repeats"]:
        fields["repeats"] = repeats
    derived = _derive(question, [answer for _, answer, _ in changes])
    expectations = [_expectation_write(pid, answer[0], derived[answer[0]], version) for pid, answer, version in changes]
    saved = _save(repo, set_id, question_id, fields, expectations, removed, caller["id"])
    return _saved_question_out(repo, caller, saved, usable)


def remove_question(caller: dict, question_id: str) -> None:
    repo = brain_score_repo()
    found = repo.get_question(question_id)
    if found is None:
        raise BrainScoreRefusal(404, "question_not_found", "There is no question with this id.")
    _writable_set(repo, found["set_id"])
    if found["archived_at"] is None:
        repo.archive_question(question_id)


def reorder_questions(caller: dict, set_id: str, ids: list[str]) -> None:
    repo = brain_score_repo()
    _writable_set(repo, set_id)
    try:
        repo.reorder_questions(set_id, list(ids))
    except ValueError:
        raise BrainScoreRefusal(
            422, "ids_mismatch", "List every question of the set exactly once, in the new order.", field="ids"
        ) from None


def _reach_note(user_id: str) -> str:
    if super_admin_mode() and holds_full_data_access(user_id):
        return FULL_DATA_NOTE
    groups = user_group_members_repo().list_groups_with_meta_for_user(user_id)
    names = [group_display_name(g) for g in groups]
    return "Groups: " + (", ".join(names) if names else "none")


def add_persona(caller: dict, set_id: str, user_id: str, label: str | None) -> dict:
    clean_label = None if label is None else _line(label, "label", LABEL_MAX)
    repo = brain_score_repo()
    found = _set_or_404(repo, set_id)
    user = users_repo().get_by_id(user_id)
    if user is None:
        raise BrainScoreRefusal(404, "user_not_found", "There is no user with this id.")
    _refuse_archived(found)
    active = repo.list_personas(set_id)
    if any(p["user_id"] == user_id for p in active):
        raise BrainScoreRefusal(409, "persona_exists", "This person is already a persona of the set.")
    if len(active) >= MAX_PERSONAS:
        raise BrainScoreRefusal(
            409, "too_many_personas", f"A set holds at most {MAX_PERSONAS} personas. Remove one first."
        )
    if not bool(user.get("active", True)):
        raise BrainScoreRefusal(
            422,
            "persona_inactive",
            "This account is deactivated, so the assistant can't answer as them.",
            field="user_id",
        )
    if not is_person(user):
        raise BrainScoreRefusal(
            422,
            "persona_not_a_person",
            "Choose a person's account, not a service account or a system identity.",
            field="user_id",
        )
    if not may_use_persona(caller["id"], user_id):
        raise _not_permitted(None)
    try:
        row = repo.add_persona(set_id, user_id, clean_label or _display_name(user), _reach_note(user_id), caller["id"])
    except ValueError as exc:
        if str(exc) == "persona_exists":
            raise BrainScoreRefusal(409, "persona_exists", "This person is already a persona of the set.") from None
        raise BrainScoreRefusal(404, "set_not_found", "There is no Brain Score set with this id.") from None
    return _persona_out(row, True, planning.persona_agent_blocked(user_id, label=row["label"]))


def remove_persona(caller: dict, persona_id: str) -> None:
    repo = brain_score_repo()
    found = repo.get_persona(persona_id)
    if found is None:
        raise BrainScoreRefusal(404, "persona_not_found", "There is no persona with this id.")
    _writable_set(repo, found["set_id"])
    if not is_user_admin(caller["id"]) or not viewer_still_permitted(caller["id"], found["user_id"]):
        raise _not_permitted(persona_id)
    if found["archived_at"] is None:
        repo.remove_persona(persona_id)


def find_people(caller: dict, q: str) -> tuple[list[dict], bool]:
    query = _checked_text(q, "q", QUERY_MAX, multiline=False)
    if not is_user_admin(caller["id"]):
        return [], False
    rows = users_repo().search_people(query, exclude_user_id="", limit=PEOPLE_READ)
    kept = [
        r for r in rows if is_person({"email": r.get("email")}) and viewer_still_permitted(caller["id"], r["user_id"])
    ]
    kept.sort(key=lambda r: ((r.get("name") or r.get("email") or "").casefold(), r.get("email") or ""))
    shown = [{"user_id": r["user_id"], "name": r.get("name"), "email": r.get("email")} for r in kept[:PEOPLE_SHOWN]]
    return shown, len(kept) > PEOPLE_SHOWN
