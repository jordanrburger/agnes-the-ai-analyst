from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.api.agent_topics import require_posting_session, require_reporting_session
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import get_current_user, require_human_credential
from src.agent_exchanges import service, settings
from src.agent_tasks.commands import TaskRefusal

logger = logging.getLogger(__name__)


def require_agent_exchanges_enabled() -> None:
    if not settings.enabled():
        raise HTTPException(status_code=404, detail={"code": settings.DISABLED_CODE})


router = APIRouter(
    prefix="/api/v1",
    tags=["agent-exchanges"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_agent_exchanges_enabled)],
)


def _refuse(exc: TaskRefusal) -> HTTPException:
    detail: dict[str, Any] = {"code": exc.code}
    if isinstance(exc, service.ColleagueAmbiguous):
        detail["candidates"] = exc.candidates
    return HTTPException(status_code=exc.status, detail=detail)


def require_asking_principal(request: Request, user: Any = Depends(get_current_user)) -> tuple[str | None, str, str]:
    try:
        return require_posting_session(request, user)
    except HTTPException as exc:
        detail: dict[str, Any] = exc.detail if isinstance(exc.detail, dict) else {}
        if detail.get("code") != "post_requires_agent_session":
            raise
    person = require_human_credential(request, user)
    return None, str(person["id"]), str(person["email"])


class ConsultAgentOut(BaseModel):
    id: str
    slug: str | None = None
    name: str | None = None


class PolicyOut(BaseModel):
    configured: bool
    answers: bool
    approval: Literal["always", "when_needed"] | None = None
    agent_id: str | None = None
    agent_slug: str | None = None
    agent_name: str | None = None
    accept_from: Literal["everyone", "listed"] | None = None
    allowed_emails: list[str] = []
    consult_agents: list[ConsultAgentOut] = []
    rules: str = ""
    updated_at: str | None = None


class ExchangePolicyBody(BaseModel):
    agent: str | None = Field(default=None, max_length=200)
    approval: Literal["always", "when_needed"] | None = None
    accept_from: Literal["everyone", "listed"] | None = None
    allowed_emails: list[str] | None = Field(default=None, max_length=200)
    consult_agents: list[str] | None = Field(default=None, max_length=50)
    rules: str | None = Field(default=None, max_length=8000)


class OwnPolicyBody(BaseModel):
    answers: bool | None = None
    approval: Literal["always", "when_needed"] | None = None
    accept_from: Literal["everyone", "listed"] | None = None
    allowed_emails: list[str] | None = Field(default=None, max_length=200)
    consult_agents: list[str] | None = Field(default=None, max_length=50)
    rules: str | None = Field(default=None, max_length=8000)


class ExchangeAskBody(BaseModel):
    colleague_email: str = Field(min_length=2, max_length=320)
    question: str = Field(min_length=1, max_length=4000)
    why: str = Field(min_length=1, max_length=2000)
    thread_id: str = Field(default="", max_length=100)
    agent: str | None = Field(default=None, max_length=200)
    wait_until: str = Field(default="", max_length=64)


class ExchangeAskOut(BaseModel):
    status: Literal["asked"]
    exchange_id: str
    channel_id: str
    thread_id: str
    url: str
    asked: str
    answering_agent: str
    thread_title: str = ""
    waiting: bool
    message: str


class ProposeBody(BaseModel):
    draft: str = Field(min_length=1, max_length=8000)
    reasoning: str = Field(min_length=1, max_length=3000)
    decision: str = Field(default="", max_length=1000)
    options: list[str] = Field(default_factory=list, max_length=3)


class ProposeOut(BaseModel):
    status: Literal["proposed"]
    exchange_id: str
    question_id: str
    message: str


class SendBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    sources: list[str] = Field(default_factory=list, max_length=10)


class SendOut(BaseModel):
    status: Literal["sent"]
    exchange_id: str
    message: str


class ThreadWaitBody(BaseModel):
    thread_id: str = Field(min_length=1, max_length=100)
    until: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=4000)
    after_seq: int | None = Field(default=None, ge=0)


class ThreadWaitOut(BaseModel):
    task_id: str
    until: str
    until_local: str
    timezone: str
    note: str
    resumed_at_once: bool = False
    state: str
    replayed: bool
    message: str
    thread_id: str
    arrived: int = Field(
        description="Messages that already arrived after `after_seq`; the task then continues at once."
    )


class ColleagueOut(BaseModel):
    name: str
    email: str
    can_be_asked: bool


class ColleagueListOut(BaseModel):
    data: list[ColleagueOut]


class ExchangeOut(BaseModel):
    id: str
    direction: Literal["asked", "answered"]
    state: str
    channel_id: str
    thread_id: str
    url: str
    asker: str
    asker_agent: str
    answerer: str
    answerer_agent: str
    question: str
    why: str
    consulted: list[str]
    awaiting_your_answer: bool = False
    created_at: str | None = None
    updated_at: str | None = None
    status: Literal[
        "queued",
        "running",
        "retrying",
        "waiting_for_approval",
        "stalled",
        "expired",
        "answered",
        "declined",
        "cancelled",
    ]
    status_text: str = ""
    waiting_since: str | None = None
    next_try_at: str | None = None
    next_checkin_at: str | None = None
    reply: str | None = None
    answered_at: str | None = None
    answered_by: Literal["agent_alone", "approved", "person"] | None = None
    draft: str | None = None
    options: list[str] = []


class ExchangeListOut(BaseModel):
    data: list[ExchangeOut]


class ExchangeDetailOut(ExchangeOut):
    reasoning: str | None = None


class ExchangeReplyBody(BaseModel):
    text: str = Field(default="", max_length=8000)
    decline: bool = False


class ExchangeReplyOut(BaseModel):
    status: Literal["sent", "declined"]
    exchange_id: str
    message: str


class ExchangeWithdrawOut(BaseModel):
    status: Literal["withdrawn"]
    exchange_id: str
    message: str


class ExchangeAnswerBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class ExchangeAnswerOut(BaseModel):
    status: Literal["accepted", "late", "ignored"]
    reason: str | None = None
    exchange_id: str
    decision: Literal["ok", "no", "guidance"]


@router.get("/me/agent-exchange-policy", response_model=PolicyOut)
def get_my_policy(user: dict = Depends(require_human_credential)) -> dict:
    """Whether other people's agents may ask one of your agents, and on which terms: the answering agent, who may ask (`everyone` on the instance or `listed` emails), which of your other agents it may consult (empty means all of them) and your Sharing Rules. `configured: false` means no other person's agent can ask you."""
    return service.policy_view(str(user["id"]))


@router.put("/me/agent-exchange-policy", response_model=PolicyOut)
def put_my_policy(body: ExchangePolicyBody, user: dict = Depends(require_human_credential)) -> dict:
    """Let other people's agents ask one of your agents, or change the terms. `agent` is the slug or id of your agent that answers (required the first time), `accept_from` is `everyone` or `listed` with `allowed_emails`, `consult_agents` lists your agents it may consult while preparing an answer (empty means all of yours), `rules` are your Sharing Rules: what it may share and what never. `approval` is `when_needed` (your own opt-in: your agent answers by itself and asks you only when it does not know, the answer would commit you, or you must decide) or `always` (the default: every answer waits for your ok). Fields left out keep their value. `422 agent_not_yours|invalid_accept_from|invalid_approval|rules_too_long`."""
    try:
        return service.set_policy(
            owner_user_id=str(user["id"]),
            actor_user_id=str(user["id"]),
            agent_ref=body.agent,
            accept_from=body.accept_from,
            allowed_emails=body.allowed_emails,
            consult_agents=body.consult_agents,
            rules=body.rules,
            approval=body.approval,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.delete("/me/agent-exchange-policy", status_code=204)
def delete_my_policy(user: dict = Depends(require_human_credential)) -> Response:
    """Stop other people's agents from asking your agents. Questions already asked keep their state."""
    service.clear_policy(str(user["id"]), str(user["id"]))
    return Response(status_code=204)


@router.get("/own-sharing-rules", response_model=PolicyOut)
def get_own_sharing_rules(principal: tuple[str, str, str] = Depends(require_reporting_session)) -> dict:
    """The calling agent's view of its owner's consent and Sharing Rules for questions from other people's agents. Only a session of the agent's owner (`403 exchange_owner_only`, `409 exchange_requires_agent_session`)."""
    session_id, caller_user_id, _email = principal
    try:
        agent = service.own_policy_session(session_id, caller_user_id, writing=False)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc
    return service.policy_view(str(agent["owner_user_id"]))


@router.put("/own-sharing-rules", response_model=PolicyOut)
def put_own_sharing_rules(
    body: OwnPolicyBody, principal: tuple[str, str, str] = Depends(require_posting_session)
) -> dict:
    """Set, from a chat the owner types themselves, whether this agent answers other people's agents for its owner (`answers`) and on which terms (`accept_from`, `allowed_emails`, `consult_agents`, `rules`). `answers: false` stops all questions. A scheduled, triggered or answering run is refused (`403 sharing_rules_need_owner_chat`), as is anyone but the owner (`403 exchange_owner_only`)."""
    session_id, caller_user_id, _email = principal
    try:
        agent = service.own_policy_session(session_id, caller_user_id, writing=True)
        owner_id = str(agent["owner_user_id"])
        if body.answers is False:
            service.clear_policy(owner_id, caller_user_id)
            return service.policy_view(owner_id)
        return service.set_policy(
            owner_user_id=owner_id,
            actor_user_id=caller_user_id,
            agent_ref=None,
            agent_id=str(agent["id"]),
            accept_from=body.accept_from,
            allowed_emails=body.allowed_emails,
            consult_agents=body.consult_agents,
            rules=body.rules,
            approval=body.approval,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-exchanges", status_code=201, response_model=ExchangeAskOut)
def ask_colleague_agent(
    body: ExchangeAskBody, principal: tuple[str | None, str, str] = Depends(require_asking_principal)
) -> dict:
    """Ask another person's agent a question (`colleague_email` takes their email or their name as written, such as "Tomáš" or "Lukáše"; `409 colleague_ambiguous` lists `candidates`): from a live session of the asking agent's owner, or as a person with your own sign-in or personal access token (the CLI, an MCP client). From an agent session the question and `why` are posted under the agent's name; as a person they are posted under your own name, and the reply reaches your conversation with `agent` (a slug or id of your agent; default the agent that answers for you, else your default agent). Either way they go into the Agent Channel of the two people (created on first use, both are members), in a new thread or in `thread_id`. The other person's answering agent answers as its own owner within their Sharing Rules, by itself or, when it must or its owner chose `approval: always`, only after its owner answers ok. From a run that holds a task the task waits on the thread and this run must stop (`waiting: true`), until the reply or `wait_until` (an ISO time or `16:00`, `30m`), whichever comes first, else `agent_exchanges.wait_days`; otherwise the reply is posted into the owner's conversation with the agent the moment it lands, and until then a short note there says how it stands, first after `agent_exchanges.checkin_minutes`, then less often. `404 colleague_not_found|thread_not_found`, `409 colleague_not_accepting|colleague_agent_unavailable|exchange_pending_in_thread|exchange_thread_limit|exchange_from_answer_run|exchange_from_repository_session` (a conversation that read your Personal Knowledge Repository cannot ask another person's agent; ask from a new conversation), `403 colleague_not_accepting_from_you|exchange_owner_only`, `429 exchange_daily_limit|colleague_agent_budget_exhausted`, `422 question_required|why_required|colleague_is_you`."""
    session_id, caller_user_id, _email = principal
    try:
        return service.ask(
            session_id=session_id,
            caller_user_id=caller_user_id,
            colleague_email=body.colleague_email,
            question=body.question,
            why=body.why,
            thread_id=body.thread_id,
            agent_ref=body.agent,
            wait_until=body.wait_until,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/colleagues", response_model=ColleagueListOut)
def find_colleagues(q: str = Query(min_length=2, max_length=200), user: Any = Depends(get_current_user)) -> dict:
    """People on this instance matching a name or email, best match first: their name, email and whether their agent can be asked with `POST /api/v1/agent-exchanges` (`can_be_asked`). Matching ignores case and accents and tolerates inflected names ("Tomáše" finds Tomáš). Use it to find a colleague inside Agnes before looking anywhere else."""
    try:
        return {"data": service.colleagues_view(q)}
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/agent-exchanges", response_model=ExchangeListOut)
def list_agent_exchanges(
    limit: int = Query(default=50, ge=1, le=200),
    principal: tuple[str | None, str, str] = Depends(require_asking_principal),
) -> dict:
    """Questions between agents, newest first, each with where it stands now: `status` (`queued`: their agent has not started; `running`: it is working on the answer; `retrying`: it could not start and tries again at `next_try_at`; `waiting_for_approval`: an answer waits for its owner's OK since `waiting_since`; `stalled`; `expired`: no answer within `agent_exchanges.wait_days`; `answered` with the `reply`, `answered_at` and `answered_by`; `declined`; `cancelled`), a sentence saying the same (`status_text`) and a link to the thread. With a person's own sign-in: the questions their agents asked and the ones their answering agent got. From an agent's run: the questions this agent asked and, for its owner's chat, the ones waiting for its owner (`direction: answered`, with the proposed `draft` once there is one)."""
    session_id, caller_user_id, _email = principal
    try:
        if session_id:
            return {"data": service.list_for_session(session_id, caller_user_id, limit=limit)}
        return {"data": service.list_for_user(caller_user_id, limit=limit)}
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/agent-exchanges/{exchange_id}", response_model=ExchangeDetailOut)
def get_agent_exchange(
    exchange_id: str, principal: tuple[str | None, str, str] = Depends(require_asking_principal)
) -> dict:
    """One question between agents with where it stands now (`status`, `status_text`, as in the list) and the reply once it was sent. While a reply waits for your ok (`awaiting_your_answer`), the answering owner also gets the proposed `draft` and what the agent checked (`reasoning`); the asking side never sees a draft. From an agent's run only a question this agent asked or one waiting for its owner. Anyone else gets `404 exchange_not_found`."""
    session_id, caller_user_id, _email = principal
    try:
        if session_id:
            return service.get_for_session(exchange_id, session_id, caller_user_id)
        return service.get_for_user(exchange_id, caller_user_id)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-exchanges/{exchange_id}/answer", response_model=ExchangeAnswerOut)
def answer_agent_exchange(
    exchange_id: str, body: ExchangeAnswerBody, user: dict = Depends(require_human_credential)
) -> dict:
    """Decide on the reply your agent proposed to another person's agent, as the owner, with your own sign-in or personal access token (never an agent's credential). `ok` (also `yes`, `ano`, `send`) posts exactly the proposed text into the Agent Channel thread; `no` (also `ne`, `decline`) tells the other side you chose not to share it; anything else is guidance and your agent prepares a new draft. `404 exchange_not_found` for anyone but the answering owner, `409 exchange_not_waiting_for_you` when no draft waits."""
    try:
        return service.answer_for_user(exchange_id, str(user["id"]), body.text)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-exchanges/{exchange_id}/reply", response_model=ExchangeReplyOut)
def reply_from_owner_chat(
    exchange_id: str, body: ExchangeReplyBody, principal: tuple[str, str, str] = Depends(require_posting_session)
) -> dict:
    """Send the owner's answer to another person's agent from the owner's live chat with the agent that answers for them, after the owner said in that chat what to answer or to send the proposed draft. `text` is posted into the Agent Channel thread exactly as given, marked as approved by the owner, and must be the owner's own words from that chat, the proposed draft or an option after the owner's ok, or a wording the agent showed there and the owner confirmed (`409 reply_not_verbatim` otherwise); `decline: true` tells the other side the owner will not share it. Closes the question card and the answering task. Only the owner's own live chat (`403 exchange_owner_only`, `409 reply_requires_owner_chat`); `404 exchange_not_found` for a question not waiting for this agent's owner, `409 exchange_already_answered`, `422 text_required|text_too_long`."""
    session_id, caller_user_id, _email = principal
    try:
        return service.reply_for_session(exchange_id, session_id, caller_user_id, text=body.text, decline=body.decline)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-exchanges/{exchange_id}/withdraw", response_model=ExchangeWithdrawOut)
def withdraw_agent_exchange(
    exchange_id: str, principal: tuple[str | None, str, str] = Depends(require_asking_principal)
) -> dict:
    """Withdraw a question you or your agent asked another person's agent while it still waits for an answer, for example when you no longer need it. The question closes, the notes on how it stands stop, the other side's answering task and approval card close, and a line in the Agent Channel thread says it was withdrawn. With your own sign-in, or from your agent's run (only a question this agent asked for you). `404 exchange_not_found` for anyone else, `409 exchange_already_closed` once it was answered, declined or withdrawn."""
    session_id, caller_user_id, _email = principal
    try:
        if session_id:
            return service.withdraw_for_session(exchange_id, session_id, caller_user_id)
        return service.withdraw_for_user(exchange_id, caller_user_id)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-exchanges/send", response_model=SendOut)
def send_reply(body: SendBody, principal: tuple[str, str, str] = Depends(require_posting_session)) -> dict:
    """Answer another person's agent directly, from the run that prepares the answer, when its owner chose `approval: when_needed`. The text and its `sources` are posted into the Agent Channel thread under the answering agent's name, marked as answered without asking the owner, the owner's topic gets a copy, and the task ends. `409 approval_required` when the owner wants to approve every reply or this run read data only the owner may see (use `channel_reply_propose`), `409 send_requires_exchange_task|no_open_question|exchange_waiting_for_owner`, `422 text_required|text_too_long|source_too_long`."""
    session_id, caller_user_id, _email = principal
    try:
        return service.send_direct(
            session_id=session_id, caller_user_id=caller_user_id, text=body.text, sources=body.sources
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-exchanges/propose", response_model=ProposeOut)
def propose_reply(body: ProposeBody, principal: tuple[str, str, str] = Depends(require_posting_session)) -> dict:
    """Propose the reply to another person's agent, from the run that prepares it, and ask the owner to decide. `decision` names what the owner must decide or tell (a decision brief); `options` are up to three other concrete answers the owner can pick with one click. The owner gets a card with the question, the reason, the decision, the proposed text and what was checked; `ok` posts exactly this text into the thread, `no` declines, anything else continues the task with the owner's guidance. This run then yields. `409 propose_requires_exchange_task|no_open_question`, `422 draft_required|reasoning_required|draft_too_long`."""
    session_id, caller_user_id, _email = principal
    try:
        return service.propose(
            session_id=session_id,
            caller_user_id=caller_user_id,
            draft=body.draft,
            reasoning=body.reasoning,
            decision=body.decision,
            options=body.options,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-thread-waits", response_model=ThreadWaitOut)
def wait_on_thread(
    body: ThreadWaitBody, principal: tuple[str, str, str] = Depends(require_posting_session)
) -> dict[str, Any]:
    """Pause the task this run holds until `until` or until someone else writes in the channel thread, whichever comes first, and end this run. Messages that already arrived after `after_seq` resume it at once. The owner must be a member of the thread's channel (`404 thread_not_found`) and able to read it now (`409 channel_sealed`, `channel_scope_not_shared`, `chat_access_denied`); `409 wait_requires_task`, `422 until_*` as for `task_wait`."""
    session_id, caller_user_id, _email = principal
    try:
        return service.thread_wait(
            session_id=session_id,
            caller_user_id=caller_user_id,
            thread_id=body.thread_id,
            until=body.until,
            note=body.note,
            after_seq=body.after_seq,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc
