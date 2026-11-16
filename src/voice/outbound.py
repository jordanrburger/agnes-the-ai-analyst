from __future__ import annotations

import json
import logging
import math
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.audit_helpers import log_safe
from src.job_priority import PERSON_WAITING
from src.voice.config import VoiceNotConfigured, outbound_config, require_voice_ready
from src.voice.enrolment import normalize_e164
from src.voice.outbound_prompt import (
    HELLO_PROBE,
    clean_heard,
    compose_instruction,
    language_of,
    opening_turn,
)
from src.voice.prompt import apology_text
from src.voice.twilio import (
    TwilioClient,
    TwilioRefused,
    TwilioUncertain,
    twiml_listen_first,
    twiml_say_hangup,
    twiml_say_then_listen,
    twiml_say_then_stream,
)

logger = logging.getLogger(__name__)

STATUS_PATH = "/api/voice/twilio/status"
STREAM_PATH = "/api/voice/twilio/stream"
OPENING_PATH = "/api/voice/twilio/outbound/opening"
STREAM_KEY_PREFIX = "voice-stream:"
OPENING_KEY_PREFIX = "voice-opening:"
HEARD_KEY_PREFIX = "voice-heard:"
ANSWER_STAGE = "answer"
STREAM_TOKEN_TTL_SECONDS = 180
RINGING_TIMEOUT_S = 30
QUEUE_WAIT_S = 60
HANGUP_GRACE_S = 60
TIME_LIMIT_SLACK_S = 60
MIN_CONVERSATION_S = 120
SUBMIT_GRACE_S = 60
INTENT_STALE_S = 300
POLL_AFTER_S = 60
OBSERVE_POLL_S = 30
POST_PROCESSING_S = 120
COST_BOUND_AFTER = timedelta(hours=24)
UNKNOWN_INVOCATION_PAGES = 10
GEMINI_TOKENS_PER_MINUTE = 3000
SUMMARY_ALLOWANCE_USD = Decimal("0.05")
RESERVATION_KIND = "phone_call"
RESULT_JOB_KIND = "workflow-phone-call-result"
RESULT_JOB_MAX_ATTEMPTS = 10
TWILIO_TERMINAL = ("completed", "busy", "failed", "no-answer", "canceled")
STATE_FOR_STATUS = {
    "queued": "queued",
    "initiated": "queued",
    "ringing": "ringing",
    "in-progress": "in_progress",
    "answered": "in_progress",
}
_CALL_SID = re.compile(r"^CA[0-9a-fA-F]{32}$")


class OutboundRefusal(Exception):
    def __init__(self, code: str, message: str, *, transient: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.transient = transient


@dataclass(frozen=True)
class PlacementRequest:
    root_run_id: str
    run_id: str
    step_run_id: str
    invocation_id: str
    invocation_key: str
    owner_user_id: str
    agent_id: str
    to_e164: str
    brief: str
    questions: list[str]
    language: str
    payload_digest: str
    plan: dict[str, Any]
    remaining_workflow_s: int | None
    affordable_s: int | None
    max_call_seconds: int
    disclosure: str


def _now() -> datetime:
    return datetime.now(UTC)


def _repo() -> Any:
    from src.repositories import voice_outbound_calls_repo

    return voice_outbound_calls_repo()


def _voice_calls() -> Any:
    from src.repositories import voice_calls_repo

    return voice_calls_repo()


def public_base() -> str:
    from app.auth.public_url import pinned_public_base_url
    from app.instance_config import absolute_http_origin, get_public_url

    return pinned_public_base_url() or absolute_http_origin(get_public_url()) or "http://localhost:8000"


def public_url_problem() -> tuple[str, str] | None:
    base = public_base()
    if base.startswith("http://localhost") or not base:
        return "phone_public_url_missing", "the public URL of this instance is not set, so Twilio cannot call back"
    if not base.startswith("https://"):
        return (
            "phone_public_url_not_https",
            "the public URL of this instance is not https, so status callbacks and the call stream would be unencrypted",
        )
    return None


def _ws_base(base: str) -> str:
    return re.sub(r"^http", "ws", base, count=1)


def _twilio(credentials: Any) -> TwilioClient:
    return TwilioClient(str(credentials.twilio_account_sid), str(credentials.twilio_auth_token))


def _client() -> TwilioClient | None:
    from src.voice.config import twilio_credentials

    pair = twilio_credentials()
    return TwilioClient(pair[0], pair[1]) if pair else None


def telephony_minutes(conversation_limit_s: int) -> int:
    return math.ceil((conversation_limit_s + QUEUE_WAIT_S + RINGING_TIMEOUT_S) / 60)


def reservation_bound(model: str, conversation_limit_s: int) -> Decimal:
    from src.voice.pricing import estimate_cost_usd

    minutes = telephony_minutes(conversation_limit_s)
    tokens = GEMINI_TOKENS_PER_MINUTE * minutes
    gemini = Decimal(
        str(
            estimate_cost_usd(
                model, {"input_audio": tokens, "output_audio": tokens, "input_text": 2000, "output_text": 2000}
            )
        )
    )
    telephony = outbound_config().telephony_usd_per_minute * minutes
    return (gemini + telephony + SUMMARY_ALLOWANCE_USD).quantize(Decimal("0.000001"))


def conversation_limit(max_call_seconds: int, remaining_workflow_s: int | None, affordable_s: int | None) -> int:
    limits = [max_call_seconds]
    if remaining_workflow_s is not None:
        limits.append(remaining_workflow_s - QUEUE_WAIT_S - RINGING_TIMEOUT_S - HANGUP_GRACE_S)
    if affordable_s is not None:
        limits.append(affordable_s)
    return min(limits)


def affordable_seconds(
    model: str, cap_usd: Decimal | None, committed_usd: Decimal, max_call_minutes: int
) -> int | None:
    if cap_usd is None:
        return None
    room = cap_usd - committed_usd
    if room <= 0:
        return 0
    best = 0
    for seconds in range(MIN_CONVERSATION_S, max_call_minutes * 60 + 1, 60):
        if reservation_bound(model, seconds) <= room:
            best = seconds
    return best


def approved_cost_ceiling(plan: dict[str, Any]) -> Decimal | None:
    raw = ((plan.get("payload") or {}).get("input") or {}).get("limits", {}).get("max_cost_usd")
    try:
        return Decimal(str(raw)) if raw is not None else None
    except ArithmeticError:
        return None


def pinned_names(row: dict[str, Any], live_owner: str, live_agent: str) -> tuple[str, str]:
    approved = ((row.get("plan") or {}).get("payload") or {}).get("input") or {}
    agent = approved.get("agent_name")
    owner = (approved.get("represented_owner") or {}).get("name")
    return (str(agent) if agent else live_agent, str(owner) if owner else live_owner)


def _people(owner_user_id: str, agent_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    from src.repositories import agents_repo, users_repo

    owner = users_repo().get_by_id(owner_user_id)
    agent = agents_repo().get_by_id(agent_id)
    if owner is None or owner.get("active") is False:
        raise OutboundRefusal("owner_inactive", "the workflow owner is not an active account", transient=False)
    if agent is None or agent.get("deleted_at") is not None:
        raise OutboundRefusal("agent_missing", "the agent is gone", transient=False)
    return dict(owner), dict(agent)


def caller_id_for(agent_id: str, enrolment_from_number: str) -> str:
    from src.repositories import agent_voice_settings_repo

    settings = agent_voice_settings_repo().get(agent_id)
    number = str(settings.get("twilio_number") or "").strip() or enrolment_from_number
    return number


def agent_problem(owner: dict[str, Any], agent: dict[str, Any]) -> tuple[str, str] | None:
    from app.auth.run_identity import agent_run_block
    from src.repositories import agent_voice_settings_repo
    from src.voice.lifecycle import caller_may_run_agent

    if not caller_may_run_agent(owner, agent):
        return "agent_not_accessible", "the workflow owner may not run this agent"
    block = agent_run_block(agent, owner.get("id"))
    if block:
        return str(block), "the agent cannot run right now"
    if not agent_voice_settings_repo().get(str(agent["id"])).get("enabled"):
        return "agent_voice_disabled", "voice calls are not turned on for this agent"
    return None


def place(req: PlacementRequest, budget: Any) -> dict[str, Any]:
    try:
        config, credentials = require_voice_ready(phone=True)
    except VoiceNotConfigured as exc:
        raise OutboundRefusal("voice_not_configured", str(exc), transient=True) from exc
    url_problem = public_url_problem()
    if url_problem is not None:
        raise OutboundRefusal(url_problem[0], url_problem[1], transient=True)
    owner, agent = _people(req.owner_user_id, req.agent_id)
    problem = agent_problem(owner, agent)
    if problem is not None:
        raise OutboundRefusal(problem[0], problem[1], transient=True)
    caller_id = caller_id_for(str(agent["id"]), config.enrolment_from_number)
    if not caller_id:
        raise OutboundRefusal("caller_id_missing", "no caller ID number is configured", transient=True)
    try:
        to = normalize_e164(req.to_e164)
    except ValueError as exc:
        raise OutboundRefusal(
            "invalid_phone_number", "the destination is not an E.164 number", transient=False
        ) from exc
    limit = conversation_limit(
        min(config.max_call_minutes * 60, req.max_call_seconds), req.remaining_workflow_s, req.affordable_s
    )
    if limit < MIN_CONVERSATION_S:
        raise OutboundRefusal("no_time_or_budget", "too little time or budget is left for a call", transient=False)
    ceiling = approved_cost_ceiling(req.plan)
    if ceiling is not None:
        within = affordable_seconds(config.model, ceiling, Decimal(0), math.ceil(limit / 60)) or 0
        if within < MIN_CONVERSATION_S:
            raise OutboundRefusal(
                "cost_ceiling", "the call would cost more than the person approved at current prices", transient=False
            )
        limit = min(limit, within)
    out = outbound_config()
    repo = _repo()
    now = _now()
    reserved = repo.reserve(
        call_id=uuid.uuid4().hex,
        correlation_id=secrets.token_urlsafe(24),
        root_run_id=req.root_run_id,
        run_id=req.run_id,
        step_run_id=req.step_run_id,
        invocation_id=req.invocation_id,
        invocation_key=req.invocation_key,
        owner_user_id=req.owner_user_id,
        agent_id=req.agent_id,
        to_e164=to,
        caller_id=caller_id,
        brief=req.brief,
        questions=req.questions,
        language=language_of(req.language),
        payload_digest=req.payload_digest,
        plan=req.plan,
        conversation_limit_s=limit,
        max_per_day=out.max_calls_per_day,
        now=now,
    )
    if reserved.row is None:
        raise OutboundRefusal(
            str(reserved.reason), f"the call is held back by the {reserved.reason} limit", transient=True
        )
    row = reserved.row
    if row["state"] != "intent":
        return row
    try:
        row = _ensure_budget(row, budget, config.model)
        row = _ensure_voice_call(row, owner, agent, config, now)
        return _submit(row, config, credentials, owner, agent)
    except OutboundRefusal as refusal:
        if refusal.transient:
            _abandon(row, budget, refusal.code)
        raise


def _abandon(row: dict[str, Any], budget: Any, reason: str) -> None:
    current = _repo().get(str(row["id"])) or row
    if current["state"] != "intent":
        return
    if current.get("voice_call_id"):
        try:
            from src.voice.lifecycle import finalize_call

            finalize_call(str(current["voice_call_id"]), "failed", reason)
        except Exception:
            logger.warning("outbound call %s: the voice call row was not closed", row["id"], exc_info=True)
    if current.get("reservation_id"):
        try:
            budget.release(str(current["reservation_id"]))
        except Exception:
            logger.warning("outbound call %s: the budget reservation was not released", row["id"], exc_info=True)
    _repo().discard_intent(str(row["id"]))


def _ensure_budget(row: dict[str, Any], budget: Any, model: str) -> dict[str, Any]:
    if row.get("reservation_id"):
        return row
    bound = reservation_bound(model, int(row["conversation_limit_s"]))
    reservation = budget.reserve(RESERVATION_KIND, bound, str(row["invocation_id"]))
    if reservation is None:
        _repo().submit_refused(
            str(row["id"]),
            "budget",
            failure_result(str(row["id"]), "failed", "budget"),
            _now(),
        )
        raise OutboundRefusal("budget", "the workflow budget cannot cover this call", transient=False)
    updated = _repo().attach_budget(str(row["id"]), str(reservation), bound)
    return updated or _repo().get(str(row["id"])) or row


def _ensure_voice_call(
    row: dict[str, Any], owner: dict[str, Any], agent: dict[str, Any], config: Any, now: datetime
) -> dict[str, Any]:
    if row.get("voice_call_id"):
        return row
    from src.repositories import agent_voice_settings_repo
    from src.repositories.voice_calls_pg import AdmissionLimits
    from src.voice.lifecycle import new_call_id

    settings = agent_voice_settings_repo().get(str(agent["id"]))
    snapshot = {
        "model": config.model,
        "api_version": config.api_version,
        "voice_name": pinned_voice(row)[0] or settings.get("voice_name") or config.default_voice,
        "language": language_of(str(row["language"])),
        "instruction_text": "",
        "agent_name": pinned_names(row, "", agent.get("name") or agent.get("slug") or "")[0],
        "outbound": {"call_id": row["id"]},
    }
    limits = AdmissionLimits(
        instance_max=config.max_concurrent_calls,
        agent_max=config.agent_max_concurrent_calls,
        max_call_seconds=int(row["conversation_limit_s"]),
        agent_monthly_seconds=config.agent_monthly_minutes * 60,
        user_daily_seconds=config.user_daily_minutes * 60,
    )
    admission = _voice_calls().admit(
        call_id=new_call_id(),
        agent_id=str(agent["id"]),
        caller_user_id=str(owner["id"]),
        channel="phone",
        limits=limits,
        now=now,
        artifact=None,
        config_snapshot=snapshot,
        twilio_call_sid=None,
        caller_number=str(row["to_e164"]),
    )
    if not admission.admitted or admission.row is None:
        raise OutboundRefusal(
            "line_busy", f"the voice line cannot take the call ({admission.reason or 'line_busy'})", transient=True
        )
    placement_deadline = now + timedelta(seconds=RINGING_TIMEOUT_S + QUEUE_WAIT_S)
    conversation_deadline = placement_deadline + timedelta(seconds=int(row["conversation_limit_s"]) + HANGUP_GRACE_S)
    updated = _repo().attach_voice_call(
        str(row["id"]), str(admission.row["id"]), placement_deadline, conversation_deadline
    )
    return updated or _repo().get(str(row["id"])) or row


def _submit(
    row: dict[str, Any], config: Any, credentials: Any, owner: dict[str, Any], agent: dict[str, Any]
) -> dict[str, Any]:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    repo = _repo()
    base = public_base()
    language = language_of(str(row["language"]))
    token = secrets.token_urlsafe(32)
    claims = {"call_id": str(row["voice_call_id"]), "call_sid": "", "account_sid": str(credentials.twilio_account_sid)}
    twiml = (
        opening_gather_twiml(row, base, language)
        if listens_first(row)
        else disclosure_twiml(row, base, token, language)
    )
    try:
        coordination().kv_set(f"{STREAM_KEY_PREFIX}{token}", json.dumps(claims), ttl_s=STREAM_TOKEN_TTL_SECONDS)
        if listens_first(row):
            coordination().kv_set(f"{OPENING_KEY_PREFIX}{row['correlation_id']}", token, ttl_s=STREAM_TOKEN_TTL_SECONDS)
    except CoordinationUnavailable as exc:
        raise OutboundRefusal(
            "coordination_unavailable", "the call stream could not be prepared", transient=True
        ) from exc
    claimed = repo.claim_submit(str(row["id"]), _now())
    if claimed is None:
        return repo.get(str(row["id"])) or row
    client = _twilio(credentials)
    callback = f"{base}{STATUS_PATH}?oc={row['correlation_id']}"
    try:
        sid = client.create_call(
            to=str(row["to_e164"]),
            from_=str(row["caller_id"]),
            twiml=twiml,
            status_callback=callback,
            timeout_s=RINGING_TIMEOUT_S,
            time_limit_s=int(row["conversation_limit_s"]) + TIME_LIMIT_SLACK_S,
        )
    except TwilioRefused as exc:
        return _refused(claimed, str(exc))
    except TwilioUncertain:
        logger.warning("outbound call %s: Twilio's answer is unknown; the call is not redialled", row["id"])
        updated = repo.submit_unknown(str(row["id"]))
        _audit_place(owner, agent, updated or claimed, None)
        return updated or claimed
    updated = repo.submit_accepted(str(row["id"]), sid)
    _voice_calls().set_twilio_call_sid(str(row["voice_call_id"]), sid)
    _audit_place(owner, agent, updated or claimed, sid)
    current = repo.get(str(row["id"])) or claimed
    if current.get("cancel_requested_at"):
        hangup(current)
    return repo.get(str(row["id"])) or current


def disclosure_of(row: dict[str, Any]) -> str:
    text = ((row.get("plan") or {}).get("payload") or {}).get("input", {}).get("disclosure")
    if not isinstance(text, str) or not text.strip():
        raise OutboundRefusal("disclosure_missing", "the approved call has no spoken disclosure", transient=False)
    return text


def approved_input(row: dict[str, Any]) -> dict[str, Any]:
    return ((row.get("plan") or {}).get("payload") or {}).get("input") or {}


def pinned_voice(row: dict[str, Any]) -> tuple[str | None, str | None]:
    approved = approved_input(row)
    name, gender = approved.get("voice_name"), approved.get("voice_gender")
    return (str(name) if name else None, str(gender) if gender else None)


def listens_first(row: dict[str, Any]) -> bool:
    return pinned_voice(row)[1] is not None


def _say_language(language: str) -> str:
    return "cs-CZ" if language == "cs" else "en-US"


def opening_gather_twiml(row: dict[str, Any], base: str, language: str) -> str:
    action = f"{base}{OPENING_PATH}?oc={row['correlation_id']}"
    return twiml_listen_first(action, _say_language(language))


def disclosure_twiml(row: dict[str, Any], base: str, token: str, language: str) -> str:
    return twiml_say_then_stream(
        disclosure_of(row),
        _ws_base(base) + STREAM_PATH,
        {"token": token},
        apology_text(language),
        _say_language(language),
        pinned_voice(row)[0],
    )


def _refused(row: dict[str, Any], reason: str) -> dict[str, Any]:
    repo = _repo()
    updated = repo.submit_refused(
        str(row["id"]), "refused", failure_result(str(row["id"]), "failed", "refused"), _now()
    )
    if row.get("voice_call_id"):
        try:
            from src.voice.lifecycle import finalize_call

            finalize_call(str(row["voice_call_id"]), "failed", "twilio_create_call_failed")
        except Exception:
            logger.warning("outbound call %s: the voice call row was not closed", row["id"], exc_info=True)
    settle_reservation(updated or row, Decimal(0), final=True)
    return updated or row


def _audit_place(owner: dict[str, Any], agent: dict[str, Any], row: dict[str, Any], sid: str | None) -> None:
    log_safe(
        user_id=str(owner["id"]),
        action="voice.outbound.place",
        resource=f"voice_outbound_call:{row['id']}",
        params={
            "call_id": row["id"],
            "agent_id": agent["id"],
            "root_run_id": row["root_run_id"],
            "step_run_id": row["step_run_id"],
            "to": row["to_e164"],
            "call_sid": sid,
            "state": row["state"],
        },
        result="success" if sid else "unknown",
    )


def failure_result(call_id: str, outcome: str, provider_status: str) -> dict[str, Any]:
    return {
        "call_id": call_id,
        "outcome": outcome,
        "provider_status": provider_status,
        "summary": None,
        "quotes": [],
        "transcript_url": None,
        "duration_s": None,
        "processing_failed": False,
        "placement_uncertain": False,
    }


def reconcile_invocation(row: dict[str, Any]) -> None:
    if not row.get("invocation_id"):
        return
    from src.repositories import workflow_dispatch_repo

    try:
        dispatch = workflow_dispatch_repo()
        invocation = dispatch.get_invocation(str(row["invocation_id"]))
        if invocation is None or invocation["state"] != "outcome_unknown":
            return
        receipt = dispatch.unknown_receipt_id(str(invocation["id"]))
        if receipt is not None:
            dispatch.reconcile(
                receipt,
                "reconciled_accepted",
                actor_user_id=None,
                note="settled from the durable call record",
            )
    except Exception:
        logger.warning("outbound call %s: the invocation was not reconciled", row["id"], exc_info=True)


def _kick(row: dict[str, Any]) -> None:
    from src.workflows.engine.jobs import kick_run

    reconcile_invocation(row)
    if not row.get("root_run_id"):
        return
    try:
        kick_run(str(row["root_run_id"]))
    except Exception:
        logger.warning("outbound call %s: the workflow run was not woken", row["id"], exc_info=True)


def is_outbound_sid(sid: str) -> bool:
    if not _CALL_SID.fullmatch(sid or ""):
        return False
    if _repo().get_by_sid(sid) is not None:
        return True
    voice = _voice_calls().get_by_call_sid(sid)
    return bool(voice and (voice.get("config_snapshot") or {}).get("outbound"))


def quarantine(reason: str, params: dict[str, str]) -> None:
    log_safe(
        user_id=None,
        action="voice.outbound.quarantine",
        resource=f"twilio_call:{str(params.get('CallSid', ''))[:40]}",
        params={
            "reason": reason,
            "call_sid": str(params.get("CallSid", ""))[:40],
            "call_status": str(params.get("CallStatus", ""))[:20],
        },
        result="denied",
    )


def bind_sid(row: dict[str, Any], sid: str) -> dict[str, Any] | None:
    updated = _repo().bind_sid(str(row["id"]), sid)
    if updated is None:
        return None
    if row.get("voice_call_id"):
        _voice_calls().set_twilio_call_sid(str(row["voice_call_id"]), sid)
    return updated


def _verified_row(correlation: str, params: dict[str, str]) -> dict[str, Any] | None:
    repo = _repo()
    sid = str(params.get("CallSid", ""))
    row = repo.get_by_correlation(correlation) if correlation else None
    if row is None or not _CALL_SID.fullmatch(sid):
        quarantine("uncorrelated", params)
        return None
    try:
        destination = normalize_e164(str(params.get("To", "")))
    except ValueError:
        destination = ""
    if destination != row["to_e164"]:
        quarantine("destination_mismatch", params)
        return None
    problem = callback_origin_problem(row, params)
    if problem is not None:
        quarantine(problem, params)
        return None
    if row.get("twilio_call_sid") and row["twilio_call_sid"] != sid:
        quarantine("sid_mismatch", params)
        return None
    if row.get("twilio_call_sid") is None and bind_sid(row, sid) is None:
        quarantine("sid_mismatch", params)
        return None
    return repo.get(str(row["id"])) or row


def on_status(correlation: str, params: dict[str, str]) -> str:
    row = _verified_row(correlation, params)
    if row is None:
        return "quarantined"
    try:
        return apply_status(row, str(params.get("CallStatus", "")), params)
    except Exception:
        logger.exception("outbound call %s: the status callback was verified but not applied", row["id"])
        return "deferred"


OPENING_DEAD_STATES = ("ended", "result_pending", "done", "failed", "cancelled")


def _kv() -> Any:
    from app.coordination.factory import coordination

    return coordination()


def _stored_heard(correlation: str, fresh: str) -> str:
    kv = _kv()
    key = f"{HEARD_KEY_PREFIX}{correlation}"
    kv.lease_acquire(key, json.dumps({"heard": fresh}), ttl_s=STREAM_TOKEN_TTL_SECONDS)
    stored = kv.lease_owner(key)
    if stored is None:
        raise RuntimeError("opening words expired")
    return str(json.loads(stored).get("heard", ""))


def on_opening(correlation: str, params: dict[str, str], stage: str = "") -> str:
    row = _verified_row(correlation, params)
    language = language_of(str((row or {}).get("language") or "en"))
    refusal = twiml_say_hangup(apology_text(language), _say_language(language))
    if row is None:
        return refusal
    if row["state"] in OPENING_DEAD_STATES or row.get("cancel_requested_at") or not listens_first(row):
        quarantine("opening_not_live", params)
        return refusal
    try:
        token = _kv().kv_get(f"{OPENING_KEY_PREFIX}{correlation}")
    except Exception:
        logger.warning("outbound call %s: the opening token could not be read", row["id"], exc_info=True)
        token = None
    if not token:
        quarantine("opening_token_missing", params)
        return refusal
    spoken_now = clean_heard(str(params.get("SpeechResult", "")))
    try:
        if stage == ANSWER_STAGE:
            heard, answer = _stored_heard(correlation, ""), spoken_now
        else:
            heard, answer = _stored_heard(correlation, spoken_now), ""
    except Exception:
        logger.warning("outbound call %s: the opening words could not be kept", row["id"], exc_info=True)
        quarantine("opening_state_unavailable", params)
        return refusal
    silent = not heard
    if stage != ANSWER_STAGE:
        spoken = (HELLO_PROBE[language], disclosure_of(row)) if silent else (disclosure_of(row),)
        action = f"{public_base()}{OPENING_PATH}?oc={correlation}&stage={ANSWER_STAGE}"
        return twiml_say_then_listen(spoken, action, _say_language(language), pinned_voice(row)[0])
    return twiml_say_then_stream(
        (),
        _ws_base(public_base()) + STREAM_PATH,
        {"token": token, "heard": heard, "answer": answer, "silent": "true" if silent else "false"},
        apology_text(language),
        _say_language(language),
        pinned_voice(row)[0],
    )


def callback_origin_problem(row: dict[str, Any], params: dict[str, str]) -> str | None:
    from src.voice.config import twilio_credentials

    try:
        caller = normalize_e164(str(params.get("From", "")))
    except ValueError:
        caller = ""
    if caller != row["caller_id"]:
        return "caller_mismatch"
    if str(params.get("Direction", "")) != "outbound-api":
        return "direction_mismatch"
    credentials = twilio_credentials()
    if credentials is None or str(params.get("AccountSid", "")) != credentials[0]:
        return "account_mismatch"
    return None


def _hangup_pending(row: dict[str, Any]) -> bool:
    return bool(row.get("cancel_requested_at") and row.get("twilio_call_sid") and not row.get("hangup_confirmed_at"))


def apply_status(row: dict[str, Any], status: str, params: dict[str, str] | None = None) -> str:
    repo = _repo()
    now = _now()
    if _hangup_pending(row):
        hangup(row)
    if status in STATE_FOR_STATUS:
        repo.advance(str(row["id"]), STATE_FOR_STATUS[status], provider_status=status, now=now)
        return "advanced"
    if status in TWILIO_TERMINAL:
        seconds = _seconds((params or {}).get("CallDuration"))
        repo.advance(str(row["id"]), "ended", provider_status=status, now=now, call_seconds=seconds)
        repo.merge_provider(str(row["id"]), status, seconds)
        repo.refresh_result_provider(str(row["id"]))
        current = repo.get(str(row["id"])) or row
        enqueue_result(current)
        _kick(current)
        return "ended"
    repo.note_status(str(row["id"]), status[:40])
    return "noted"


def _seconds(raw: str | None) -> int | None:
    try:
        value = int(raw or "")
    except ValueError:
        return None
    return value if value >= 0 else None


def enqueue_result(row: dict[str, Any]) -> None:
    from src.repositories import jobs_repo

    if row["state"] in ("done", "failed", "cancelled"):
        return
    jobs_repo().enqueue(
        RESULT_JOB_KIND,
        {"call_id": str(row["id"])},
        priority=PERSON_WAITING,
        idempotency_key=f"{RESULT_JOB_KIND}:{row['id']}",
        max_attempts=RESULT_JOB_MAX_ATTEMPTS,
    )
    _repo().mark_result_enqueued(str(row["id"]), _now())


def bind_stream(voice_call_id: str, call_sid: str) -> dict[str, Any] | None:
    repo = _repo()
    row = repo.get_by_voice_call_id(voice_call_id)
    if row is None or row.get("cancel_requested_at") or row["state"] in ("done", "failed", "cancelled"):
        return None
    if row.get("twilio_call_sid") and row["twilio_call_sid"] != call_sid:
        return None
    if row.get("twilio_call_sid") is None and bind_sid(row, call_sid) is None:
        return None
    voice = _voice_calls().get(voice_call_id)
    if voice is None or voice.get("state") != "ringing" or voice.get("twilio_call_sid") != call_sid:
        return None
    return voice


def on_session_connected(voice_call_id: str) -> None:
    row = _repo().get_by_voice_call_id(voice_call_id)
    if row is not None:
        _repo().advance(str(row["id"]), "in_progress", provider_status="in-progress", now=_now())


def on_voice_call_finalized(voice_call_id: str) -> None:
    repo = _repo()
    row = repo.get_by_voice_call_id(voice_call_id)
    if row is None or row["state"] in ("intent", "submitting", "stop_pending", "done", "failed", "cancelled"):
        return
    updated = repo.advance(str(row["id"]), "ended", now=_now()) or row
    updated = repo.get(str(row["id"])) or updated
    if updated["state"] in ("ended", "result_pending"):
        enqueue_result(updated)
        _kick(updated)


def hangup(row: dict[str, Any]) -> bool:
    sid = row.get("twilio_call_sid")
    if not sid:
        return False
    client = _client()
    if client is None:
        return False
    try:
        done = bool(client.hangup(str(sid)))
    except Exception:
        logger.warning("outbound call %s: hang-up failed; retried by the sweep", row["id"], exc_info=True)
        return False
    if done and row.get("cancel_requested_at"):
        confirmed = _repo().confirm_hangup(str(row["id"]), _now())
        _close_voice_call(row, "failed", "cancelled")
        if confirmed is not None:
            _kick(confirmed)
    return done


def _close_voice_call(row: dict[str, Any], state: str, reason: str) -> None:
    voice_id = row.get("voice_call_id")
    if not voice_id:
        return
    from src.voice.lifecycle import finalize_call, request_stop

    voice = _voice_calls().get(str(voice_id))
    if voice is None or voice.get("state") not in ("ringing", "connected"):
        return
    expires = voice.get("lease_expires_at")
    try:
        if isinstance(expires, datetime) and expires > _now():
            request_stop(str(voice_id), state, reason)
        else:
            finalize_call(str(voice_id), state, reason)
    except Exception:
        logger.warning("outbound call %s: the voice call was not closed", row["id"], exc_info=True)


def request_cancel(row: dict[str, Any]) -> bool:
    repo = _repo()
    now = _now()
    if row["state"] in ("done", "failed", "cancelled"):
        return True
    marked = repo.request_cancel(str(row["id"]), now) or row
    log_safe(
        user_id=str(row["owner_user_id"]),
        action="voice.outbound.cancel",
        resource=f"voice_outbound_call:{row['id']}",
        params={"call_id": row["id"], "state": marked["state"], "root_run_id": row["root_run_id"]},
        result="attempted",
    )
    if marked["state"] == "intent":
        cancelled = repo.confirm_cancelled_unplaced(str(row["id"]), now)
        if cancelled is not None:
            _close_voice_call(marked, "failed", "cancelled")
            return True
        marked = repo.get(str(row["id"])) or marked
    if marked["state"] in ("ended", "result_pending"):
        return True
    if not marked.get("twilio_call_sid"):
        return False
    return hangup(marked)


def observe(row: dict[str, Any]) -> dict[str, Any]:
    reconcile(row)
    current = _repo().get(str(row["id"])) or row
    return current


def reconcile(row: dict[str, Any], now: datetime | None = None) -> None:
    now = now or _now()
    state = row["state"]
    reconcile_invocation(row)
    if _hangup_pending(row) and hangup(row):
        return
    if state in ("done", "failed", "cancelled"):
        return
    if state == "intent":
        if now - row["created_at"] >= timedelta(seconds=INTENT_STALE_S):
            _expire_unplaced(row)
        return
    if state == "submitting":
        submitted = row.get("submitted_at")
        if row.get("twilio_call_sid") is None and submitted and now - submitted >= timedelta(seconds=SUBMIT_GRACE_S):
            _repo().submit_unknown(str(row["id"]))
            row = _repo().get(str(row["id"])) or row
            state = row["state"]
        else:
            return
    if state == "placement_unknown" and _past(row.get("placement_deadline_at"), now):
        _degrade_unknown(row)
        return
    if state == "stop_pending":
        _finish_stop(row)
        return
    if state in ("queued", "ringing") and _past(row.get("placement_deadline_at"), now):
        _begin_stop(row, "timeout_canceled")
        return
    if state == "in_progress" and _past(row.get("conversation_deadline_at"), now):
        _begin_stop(row, "time_limit")
        return
    if state in ("queued", "ringing", "in_progress") and row.get("twilio_call_sid"):
        if now - row["updated_at"] >= timedelta(seconds=POLL_AFTER_S):
            _poll(row)
        return
    if state in ("ended", "result_pending"):
        if _past(row.get("post_processing_deadline_at"), now):
            from src.voice.outbound_result import publish_degraded

            publish_degraded(row, "post_processing_timeout")
            return
        if row.get("result_job_enqueued_at") is None or now - row["updated_at"] >= timedelta(seconds=POLL_AFTER_S):
            enqueue_result(row)


def _past(moment: datetime | None, now: datetime) -> bool:
    return moment is not None and now >= moment


def _expire_unplaced(row: dict[str, Any]) -> None:
    updated = _repo().expire_intent(str(row["id"]), failure_result(str(row["id"]), "failed", "not_placed"), _now())
    if updated is None:
        return
    _close_voice_call(updated, "failed", "not_placed")
    settle_reservation(updated, Decimal(0), final=True)
    _kick(updated)


def _poll(row: dict[str, Any]) -> None:
    info = _provider_info(row)
    if info is None:
        return
    status = str(info.get("CallStatus") or "")
    fresh = _repo().get(str(row["id"])) or row
    apply_status(fresh, status, {"CallDuration": info.get("CallDuration") or ""})
    if status in TWILIO_TERMINAL:
        _finish_voice_call_from_status(fresh, status)


def _provider_info(row: dict[str, Any]) -> dict[str, Any] | None:
    client = _client()
    if client is None or not row.get("twilio_call_sid"):
        return None
    try:
        return dict(client.get_call(str(row["twilio_call_sid"])))
    except Exception:
        logger.warning("outbound call %s: Twilio could not be asked for the call status", row["id"], exc_info=True)
        return None


def _finish_voice_call_from_status(row: dict[str, Any], status: str) -> None:
    _close_voice_call(row, "ended" if status == "completed" else "failed", f"twilio_{status}")


STOP_VOICE_CLOSE = {
    "timeout_canceled": ("failed", "placement_timeout"),
    "time_limit": ("ended", "time_limit"),
    "gateway_lost": ("failed", "gateway_lost"),
}


def _provider_hangup(row: dict[str, Any]) -> bool:
    if not row.get("twilio_call_sid"):
        return True
    client = _client()
    if client is None:
        return False
    try:
        return bool(client.hangup(str(row["twilio_call_sid"])))
    except Exception:
        logger.warning("outbound call %s: hang-up failed; retried by the sweep", row["id"], exc_info=True)
        return False


def _begin_stop(row: dict[str, Any], reason: str) -> None:
    repo = _repo()
    repo.advance(str(row["id"]), "stop_pending", now=_now(), stop_reason=reason)
    _finish_stop(repo.get(str(row["id"])) or row)


def _finish_stop(row: dict[str, Any]) -> None:
    confirmed = _provider_hangup(row)
    info = _provider_info(row)
    status = str((info or {}).get("CallStatus") or "")
    if not confirmed and status not in TWILIO_TERMINAL:
        return
    repo = _repo()
    if info is not None:
        terminal = status in TWILIO_TERMINAL
        repo.merge_provider(
            str(row["id"]), status if terminal else None, _seconds(info.get("CallDuration")) if terminal else None
        )
    repo.advance(str(row["id"]), "ended", now=_now())
    state, reason = STOP_VOICE_CLOSE.get(str(row.get("stop_reason")), ("failed", "stopped"))
    _close_voice_call(row, state, reason)
    current = repo.get(str(row["id"])) or row
    enqueue_result(current)


def stop_for_voice_call(voice_call_id: str, reason: str) -> bool:
    row = _repo().get_by_voice_call_id(voice_call_id)
    if row is None or row["state"] in ("done", "failed", "cancelled", "ended", "result_pending"):
        return False
    if row["state"] == "stop_pending":
        _finish_stop(row)
        return True
    if row["state"] in ("intent", "submitting"):
        return False
    _begin_stop(row, reason)
    return True


def _degrade_unknown(row: dict[str, Any]) -> None:
    from src.voice.outbound_result import publish_degraded

    _repo().request_cancel(str(row["id"]), _now())
    publish_degraded(row, "placement_unknown", placement_uncertain=True)


def settle_reservation(row: dict[str, Any], actual: Decimal | None, *, final: bool) -> None:
    reservation = row.get("reservation_id")
    if not reservation:
        return
    from src.repositories import workflow_budget_repo

    budgets = workflow_budget_repo()
    try:
        if final and actual is not None:
            budgets.settle(str(reservation), actual)
            _repo().mark_cost_settled(str(row["id"]), _now())
        else:
            budgets.mark_unknown(str(reservation))
    except Exception:
        logger.warning("outbound call %s: the budget reservation was not settled", row["id"], exc_info=True)


def outbound_instruction(
    snapshot: dict[str, Any], agent_name: str, language: str, heard: str = "", silent: bool = False
) -> str | None:
    context = _context(snapshot)
    if context is None:
        return None
    row, owner_name = context
    _voice, gender = pinned_voice(row)
    return compose_instruction(
        agent_name=agent_name,
        owner_name=owner_name,
        language=language,
        questions=[str(q) for q in row["questions"]],
        brief=str(row["brief"]),
        disclosure=disclosure_of(row) if gender is not None else None,
        gender=gender,
        heard=clean_heard(heard),
        silent=silent,
    )


def outbound_listens_first(snapshot: dict[str, Any]) -> bool:
    call_id = (snapshot.get("outbound") or {}).get("call_id")
    row = _repo().get(str(call_id)) if call_id else None
    return bool(row is not None and listens_first(row))


def outbound_opening_turn(snapshot: dict[str, Any], agent_name: str, language: str) -> str | None:
    context = _context(snapshot)
    if context is None:
        return None
    _row, owner_name = context
    return opening_turn(language, agent_name, owner_name)


def _context(snapshot: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
    from src.repositories import users_repo

    call_id = (snapshot.get("outbound") or {}).get("call_id")
    if not call_id:
        return None
    row = _repo().get(str(call_id))
    if row is None:
        return None
    owner = users_repo().get_by_id(row["owner_user_id"]) or {}
    live = str(owner.get("name") or owner.get("email") or "the workflow owner")
    return row, pinned_names(row, live, "")[1]


def sweep(now: datetime | None = None) -> int:
    from src.voice.outbound_result import reconcile_costs

    now = now or _now()
    repo = _repo()
    handled = 0
    seen: set[str] = set()
    for row in [*repo.cancel_pending(50), *repo.open_calls(100)]:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        try:
            reconcile(row, now)
            handled += 1
        except Exception:
            logger.exception("voice sweep: reconciling outbound call %s failed", row.get("id"))
    try:
        after = ""
        for _ in range(UNKNOWN_INVOCATION_PAGES):
            batch = repo.terminal_with_unknown_invocation(after, 50)
            for row in batch:
                _kick(row)
            if len(batch) < 50:
                break
            after = str(batch[-1]["id"])
    except Exception:
        logger.exception("voice sweep: settling invocations of finished outbound calls failed")
    try:
        reconcile_costs(now)
    except Exception:
        logger.exception("voice sweep: reconciling outbound call costs failed")
    return handled
