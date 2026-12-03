from __future__ import annotations

import re
from urllib.parse import quote

from src.anonymization import redact_contact_details
from src.audit_helpers import log_safe
from src.brain_score import access, run_service
from src.brain_score.service import BrainScoreRefusal
from src.brain_score.types import Checks
from src.corporate_memory.improvement_decision import within_ceiling
from src.corporate_memory.policy import SCOPE_HELD_KEY
from src.corporate_memory.scope import ALL, SUGGESTED_SCOPE_KEY
from src.repositories import brain_score_repo, improvement_proposals_repo, users_repo
from src.repositories.improvement_proposals_pg import PROPOSAL_ACTIONS, TARGET_KIND_MEMORY

FIGURE = "[figure]"
PERSON = "this person"
HELD_REASON = (
    "Brain Score found this answering as one person, so it is suggested for that person only and an admin decides "
    "whether more people get it."
)
SUBJECT_MAX = 200
TITLE_MAX = 120
_NUMBER = re.compile(r"\d+(?:[.,'   ]\d+)*")

_EN_UNITS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
_EN_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_EN_SCALES = "hundred hundreds thousand thousands million millions billion billions".split()
_CS_UNITS = (
    "nula nuly nule jeden jedna jedno jednu jednoho jedné dva dvě dvou dvěma tři tří třem třemi čtyři čtyř "
    "čtyřem čtyřmi pět pěti šest šesti sedm sedmi osm osmi devět devíti deset deseti jedenáct jedenácti "
    "dvanáct dvanácti třináct třinácti čtrnáct čtrnácti patnáct patnácti šestnáct šestnácti sedmnáct "
    "sedmnácti osmnáct osmnácti devatenáct devatenácti"
).split()
_CS_TENS = "dvacet třicet čtyřicet padesát šedesát sedmdesát osmdesát devadesát".split()
_CS_TENS_DECLINED = "dvaceti třiceti čtyřiceti padesáti šedesáti sedmdesáti osmdesáti devadesáti".split()
_CS_INVERTED = [f"{unit}a{tens}" for unit in "jedna dva tři čtyři pět šest sedm osm devět".split() for tens in _CS_TENS]
_CS_SCALES = "sto sta stě tisíc tisíce tisících milion miliony milionů milionu miliarda miliardy miliard".split()
_NUMBER_WORDS = sorted(
    {*_EN_UNITS, *_EN_TENS, *_EN_SCALES, *_CS_UNITS, *_CS_TENS, *_CS_TENS_DECLINED, *_CS_INVERTED, *_CS_SCALES},
    key=len,
    reverse=True,
)
_NUMBER_WORD = "(?:" + "|".join(re.escape(w) for w in _NUMBER_WORDS) + ")"
_JOIN = r"(?:[\s-]+(?:(?:and|a)[\s-]+)?)"
_SPELLED = re.compile(rf"(?<!\w){_NUMBER_WORD}(?:{_JOIN}(?:{_NUMBER_WORD}|set(?!\w)))*(?!\w)", re.IGNORECASE)
_PRONOUNS = frozenset({"one", "jeden", "jedna", "jedno"})
_PERCENT_AFTER = re.compile(r"\s*(?:%|per\s?cent|procent)", re.IGNORECASE)
_RUN = re.compile(rf"{re.escape(FIGURE)}(?:[\s-]+{re.escape(FIGURE)})+")


def _spelled(match: re.Match[str]) -> str:
    alone = match.group().lower() in _PRONOUNS
    if alone and not _PERCENT_AFTER.match(match.string, match.end()):
        return match.group()
    return FIGURE


def _figures_out(text: str, forbidden: list[str]) -> str:
    for value in sorted({v.strip() for v in forbidden if v and v.strip()}, key=len, reverse=True):
        text = re.sub(re.escape(value), FIGURE, text, flags=re.IGNORECASE)
    return _RUN.sub(FIGURE, _NUMBER.sub(FIGURE, _SPELLED.sub(_spelled, text)))


def _persona_names(persona_id: str, user_id: str) -> list[str]:
    persona = brain_score_repo().get_persona(persona_id) or {}
    user = users_repo().get_by_id(user_id) or {}
    name = str(user.get("name") or "")
    names = [str(persona.get("label") or ""), name, str(user.get("email") or ""), user_id]
    return [*names, *(part for part in name.split() if len(part) >= 3)]


def _persona_out(text: str, names: list[str]) -> str:
    for name in sorted({n.strip() for n in names if n and n.strip()}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", PERSON, text, flags=re.IGNORECASE)
    return text


_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def _title(text: str) -> str:
    first = _SENTENCE_END.split(text.strip(), maxsplit=1)[0].strip().rstrip(".")
    if len(first) <= TITLE_MAX:
        return first
    cut = first[: TITLE_MAX - 1]
    head = cut.rpartition(" ")[0]
    return (head or cut).rstrip(" ,;:") + "…"


def _forbidden(attempt: dict) -> list[str]:
    expectation = run_service.graded_expectation(attempt)
    if not expectation:
        return []
    return list(Checks.from_json(expectation["checks"]).forbidden)


def proposal_url(proposal_id: str) -> str:
    return f"/admin/improvement/proposals/{quote(proposal_id, safe='')}"


def _existing(attempt_id: str) -> str | None:
    found = (brain_score_repo().get_attempt(attempt_id) or {}).get("review_proposal_id")
    return str(found) if found else None


def send_to_review(attempt_id: str, *, user: dict) -> str:
    repo = brain_score_repo()
    attempt = run_service.attempt_or_404(attempt_id)
    persona_user_id = run_service.persona_user_id(attempt["persona_id"])
    if persona_user_id is None or not access.visible_fields(user["id"], persona_user_id):
        raise BrainScoreRefusal(
            403,
            "content_hidden",
            "You may not view as this person, so you can't send their answer to review.",
        )
    diagnosis = attempt["diagnosis"]
    if not isinstance(diagnosis, dict) or not str(diagnosis.get("suggested_fix") or "").strip():
        raise BrainScoreRefusal(404, "no_diagnosis", "This answer has no diagnosis to send to review.")
    if diagnosis.get("target") == "set":
        raise BrainScoreRefusal(
            409,
            "diagnosis_targets_set",
            "The diagnosis says the Brain Score set needs the fix, not the Brain: correct the expected answer or the "
            "question instead of sending it to review.",
        )
    if attempt["review_proposal_id"]:
        return str(attempt["review_proposal_id"])
    forbidden = _forbidden(attempt)
    question = repo.get_question(attempt["question_id"]) or {}
    names = _persona_names(attempt["persona_id"], persona_user_id)
    fix = within_ceiling(
        redact_contact_details(_figures_out(_persona_out(str(diagnosis["suggested_fix"]).strip(), names), forbidden))
    )
    explanation = within_ceiling(
        redact_contact_details(_figures_out(_persona_out(str(diagnosis.get("explanation") or ""), names), forbidden))
    )
    asked = _figures_out(str(question.get("question") or ""), forbidden)
    when = attempt.get("finished_at") or (repo.get_run(attempt["run_id"]) or {}).get("finished_at")
    reason = f"{explanation} {HELD_REASON}".strip()
    with repo.transaction() as conn:
        if not repo.claim_review(attempt_id, conn=conn):
            found = _existing(attempt_id)
            if found:
                return found
            raise BrainScoreRefusal(409, "review_in_progress", "This answer is already being sent to review.")
        proposal = improvement_proposals_repo().create(
            action=PROPOSAL_ACTIONS[0],
            subject=asked[:SUBJECT_MAX],
            target_kind=TARGET_KIND_MEMORY,
            created_by=user["id"],
            payload={
                "title": _title(fix),
                "statement": fix,
                "reason": reason,
                "scope": ALL,
                SCOPE_HELD_KEY: True,
                SUGGESTED_SCOPE_KEY: f"user:{persona_user_id}",
                "admin_only": True,
                "domain_ids": [],
                "brain_score": {
                    "run_id": attempt["run_id"],
                    "attempt_id": attempt_id,
                    "persona_user_id": persona_user_id,
                    "gap_kind": diagnosis.get("gap_kind"),
                    "confidence": diagnosis.get("confidence"),
                },
            },
            evidence=[
                {
                    "evidence_kind": "reviewer",
                    "source": "brain_score",
                    "thread_id": attempt_id,
                    "user_id": user["id"],
                    "statement": redact_contact_details(asked),
                    "evidence_quote": "",
                    "conversation_end": when,
                }
            ],
            conn=conn,
        )
        proposal_id = str(proposal["id"])
        repo.set_review_proposal(attempt_id, proposal_id, conn=conn)
    log_safe(
        user_id=user["id"],
        action="brain_score.review.send",
        resource=f"brain_score_attempt:{attempt_id}",
        params={"attempt_id": attempt_id, "proposal_id": proposal_id},
        result="success",
    )
    return proposal_id
