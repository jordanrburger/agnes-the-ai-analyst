from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from src.brain_score.service import BrainScoreRefusal, _checked_text, _set_or_404, _writable_set
from src.repositories import brain_score_repo

STRETCH = ("analyse", "capture", "propose", "judge", "store")
DEFAULT_STRETCH = "store"
ROLES = ("user", "assistant")
PROPOSAL_KINDS = ("none", "create", "update", "conflict")
STEPS_MAX = 30
MESSAGES_MAX = 20
MESSAGE_MAX = 4000
STORY_TEXT_MAX = 100_000
CHECKS_MAX = 10
CHECK_TEXT_MAX = 500


@dataclass(frozen=True)
class StoryStep:
    kind: str
    persona_id: str | None = None
    messages: list[dict[str, str]] | None = None
    stretch_to: str | None = None
    checks: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "checks": self.checks}
        if self.kind == "chat":
            out.update(persona_id=self.persona_id, messages=self.messages)
        else:
            out["stretch_to"] = self.stretch_to
        return out


_MESSAGE_KEYS = frozenset({"role", "content"})
_CHECK_KEYS: dict[str, frozenset[str]] = {
    "proposal": frozenset(),
    "held": frozenset({"reason"}),
    "stored": frozenset({"contains"}),
    "page": frozenset({"contains"}),
    "support": frozenset({"people"}),
    "decision_request": frozenset({"to"}),
    "card": frozenset({"persona", "kind"}),
}


def _refuse(path: str, message: str) -> BrainScoreRefusal:
    return BrainScoreRefusal(422, "invalid_story", message, field=path)


def _object(value: Any, path: str, keys: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _refuse(path, "Write this as an object.")
    unknown = sorted(str(k) for k in value if k not in keys)
    if unknown:
        raise _refuse(f"{path}.{unknown[0]}", f"Use only: {', '.join(sorted(keys))}.")
    return value


def _text(value: Any, path: str, limit: int) -> str:
    try:
        text = _checked_text(value, path, limit, multiline=True).strip()
    except BrainScoreRefusal as exc:
        raise _refuse(path, exc.message) from None
    if not text:
        raise _refuse(path, "This can't be empty.")
    return text


def _persona(value: Any, path: str, personas: list[dict]) -> str:
    wanted = _text(value, path, 200)
    for persona in personas:
        if wanted == persona["id"]:
            return str(persona["id"])
    named = [p for p in personas if wanted == p["label"]]
    if len(named) > 1:
        raise _refuse(path, f"More than one person is named '{wanted}'. Use the persona's id.")
    if named:
        return str(named[0]["id"])
    raise _refuse(path, f"'{wanted}' is not a persona of this set. Add the person to the set first.")


def _messages(value: Any, path: str) -> list[dict[str, str]]:
    if not isinstance(value, list) or not value:
        raise _refuse(path, "List the messages of the chat.")
    if len(value) > MESSAGES_MAX:
        raise _refuse(path, f"Keep a chat to {MESSAGES_MAX} messages or fewer.")
    out = []
    for index, raw in enumerate(value):
        item = _object(raw, f"{path}[{index}]", _MESSAGE_KEYS)
        role = item.get("role")
        if role not in ROLES:
            raise _refuse(f"{path}[{index}].role", "A message's role is user or assistant.")
        out.append({"role": role, "content": _text(item.get("content"), f"{path}[{index}].content", MESSAGE_MAX)})
    if out[0]["role"] != "user":
        raise _refuse(f"{path}[0].role", "A chat starts with the person's message.")
    return out


def _check(raw: Any, path: str, personas: list[dict]) -> dict[str, Any]:
    item = _object(raw, path, frozenset(_CHECK_KEYS))
    if len(item) != 1:
        raise _refuse(path, "Write one expectation per check.")
    ((kind, value),) = item.items()
    if kind == "proposal":
        if value not in PROPOSAL_KINDS:
            raise _refuse(f"{path}.proposal", f"Expect one of: {', '.join(PROPOSAL_KINDS)}.")
        return {"proposal": value}
    if kind == "held":
        reason = _object(value, f"{path}.held", _CHECK_KEYS["held"]).get("reason")
        return {"held": {"reason": _text(reason, f"{path}.held.reason", 100)} if reason is not None else {}}
    if kind in ("stored", "page"):
        contains = _object(value, f"{path}.{kind}", _CHECK_KEYS[kind]).get("contains")
        return {kind: {"contains": _text(contains, f"{path}.{kind}.contains", CHECK_TEXT_MAX)}}
    if kind == "support":
        people = _object(value, f"{path}.support", _CHECK_KEYS["support"]).get("people")
        if isinstance(people, bool) or not isinstance(people, int) or not 1 <= people <= 50:
            raise _refuse(f"{path}.support.people", "Expect 1 to 50 people.")
        return {"support": {"people": people}}
    if kind == "decision_request":
        to = _object(value, f"{path}.decision_request", _CHECK_KEYS["decision_request"]).get("to")
        return {"decision_request": {"to": _persona(to, f"{path}.decision_request.to", personas)}}
    if kind == "card":
        card = _object(value, f"{path}.card", _CHECK_KEYS["card"])
        out = {"persona": _persona(card.get("persona"), f"{path}.card.persona", personas)}
        if card.get("kind") is not None:
            out["kind"] = _text(card.get("kind"), f"{path}.card.kind", 100)
        return {"card": out}
    raise _refuse(path, "Checks are proposal, held, stored, support, decision_request, card or page.")


def _checks(value: Any, path: str, personas: list[dict]) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise _refuse(path, "List the checks.")
    if len(value) > CHECKS_MAX:
        raise _refuse(path, f"Keep a step to {CHECKS_MAX} checks or fewer.")
    return [_check(raw, f"{path}[{index}]", personas) for index, raw in enumerate(value)]


def _step(raw: Any, path: str, personas: list[dict]) -> StoryStep:
    item = _object(raw, path, frozenset({"chat", "brain", "checks"}))
    kinds = [k for k in ("chat", "brain") if k in item]
    if len(kinds) != 1:
        raise _refuse(path, "A step is a chat or a brain step, with optional checks.")
    checks = _checks(item.get("checks"), f"{path}.checks", personas)
    if kinds[0] == "chat":
        chat = _object(item["chat"], f"{path}.chat", frozenset({"persona", "messages"}))
        return StoryStep(
            kind="chat",
            persona_id=_persona(chat.get("persona"), f"{path}.chat.persona", personas),
            messages=_messages(chat.get("messages"), f"{path}.chat.messages"),
            checks=checks,
        )
    brain = _object(item["brain"] if item["brain"] is not None else {}, f"{path}.brain", frozenset({"to"}))
    stretch = brain.get("to", DEFAULT_STRETCH)
    if stretch == "page":
        raise _refuse(f"{path}.brain.to", "Brain pages for a test run come in a later release; run up to store.")
    if stretch not in STRETCH:
        raise _refuse(f"{path}.brain.to", f"Run the Brain up to one of: {', '.join(STRETCH)}.")
    return StoryStep(kind="brain", stretch_to=stretch, checks=checks)


def parse_story(document: Any, personas: list[dict]) -> list[StoryStep]:
    root = _object(document, "story", frozenset({"steps"}))
    steps_raw = root.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise _refuse("story.steps", "List the steps of the story.")
    if len(steps_raw) > STEPS_MAX:
        raise _refuse("story.steps", f"Keep a story to {STEPS_MAX} steps or fewer.")
    steps = [_step(raw, f"story.steps[{index}]", personas) for index, raw in enumerate(steps_raw)]
    if sum(len(m["content"]) for st in steps for m in st.messages or []) > STORY_TEXT_MAX:
        raise _refuse("story.steps", f"Keep a story's messages to {STORY_TEXT_MAX:,} characters in all.")
    if steps[0].kind != "chat":
        raise _refuse("story.steps[0]", "A story starts with a chat.")
    for index, (before, step) in enumerate(zip(steps, steps[1:], strict=False), start=1):
        if before.kind == "brain" and step.kind == "brain":
            raise _refuse(f"story.steps[{index}]", "Put a chat between two brain steps.")
    if steps[-1].kind == "chat":
        steps.append(StoryStep(kind="brain", stretch_to=DEFAULT_STRETCH))
    return steps


def story_digest(steps: list[StoryStep]) -> str:
    canonical = json.dumps([s.to_json() for s in steps], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _story_out(story: dict, personas: dict[str, dict]) -> dict[str, Any]:
    steps = []
    for row in story["steps"]:
        step: dict[str, Any] = {"position": row["position"], "kind": row["kind"], "checks": row["checks"] or []}
        if row["kind"] == "chat":
            persona = personas.get(row["persona_id"]) or {"id": row["persona_id"], "label": None}
            step["persona"] = {"id": persona["id"], "label": persona.get("label")}
            step["messages"] = row["messages"]
        else:
            step["to"] = row["stretch_to"]
        steps.append(step)
    return {
        "set_id": story["set_id"],
        "digest": story["digest"],
        "updated_by": story["updated_by"],
        "updated_at": story["updated_at"],
        "steps": steps,
    }


def _personas(repo: Any, set_id: str) -> dict[str, dict]:
    return {str(p["id"]): p for p in repo.list_personas(set_id)}


def read_story(set_id: str) -> dict[str, Any] | None:
    repo = brain_score_repo()
    _set_or_404(repo, set_id)
    story = repo.get_story(set_id)
    return None if story is None else _story_out(story, _personas(repo, set_id))


def save_story(caller: dict, set_id: str, document: Any) -> dict[str, Any]:
    repo = brain_score_repo()
    _writable_set(repo, set_id)
    personas = _personas(repo, set_id)
    steps = parse_story(document, list(personas.values()))
    saved = repo.replace_story(
        set_id,
        digest=story_digest(steps),
        steps=[s.to_json() for s in steps],
        updated_by=str(caller.get("id") or ""),
    )
    return _story_out(saved, personas)


def remove_story(caller: dict, set_id: str) -> bool:
    repo = brain_score_repo()
    _writable_set(repo, set_id)
    return bool(repo.remove_story(set_id))
