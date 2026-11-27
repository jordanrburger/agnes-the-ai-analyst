from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, PlainSerializer, WithJsonSchema

from app.chat.steering_state import SteeringOutcome
from app.serialization import encode_datetime

ChatStamp = (
    Annotated[
        datetime,
        PlainSerializer(encode_datetime, return_type=str, when_used="json"),
        WithJsonSchema({"type": "string", "format": "date-time"}),
    ]
    | str
)


class _StoredRecord(BaseModel):
    model_config = ConfigDict(extra="allow")


class ToolsetUnavailableTool(BaseModel):
    tool_id: str | None = None
    name: str | None = None
    source_id: str | None = None
    source_name: str | None = None
    reason: str | None = None
    detail: str | None = None


class ToolsetLimitedTool(BaseModel):
    tool_id: str | None = None
    name: str | None = None
    source_id: str | None = None
    source_name: str | None = None
    code: str | None = None
    message: str | None = None
    remedy: str | None = None


class ToolsetSnapshotFields(BaseModel):
    """The run-start passthrough-tool check, present only for a session that runs a named agent."""

    tools_label: str | None = None
    tools_check: Literal["ok", "failed", "not_supported"] | None = None
    tools_check_message: str | None = None
    tools_checked_at: str | None = None
    tools_engine: Literal["kai", "docker", "unknown"] | None = None
    tools_unavailable: list[ToolsetUnavailableTool] | None = None
    tools_limited: list[ToolsetLimitedTool] | None = None
    tools_hidden_unavailable: int | None = None
    tools_scope: Literal["all", "selected"] | None = None


class SessionSubject(BaseModel):
    """What a profiled conversation is about, for its "Discussing: <title> (vN)" line."""

    kind: Literal["artifact", "data_app", "data_app_ask"]
    title: str
    version: int | None = None
    url: str | None = None
    suggested_questions: list[str] = Field(default_factory=list)


class ArtifactChatState(BaseModel):
    bound: bool
    refused: str | None = None


class CompanionBinding(BaseModel):
    version: int
    refused: str | None = None


class SessionStatusSnapshot(BaseModel):
    """The last status the manager published for a conversation (the status stream's payload)."""

    chat_id: str
    state: str
    outcome: str | None = None
    turn_id: str | None = None
    at: str | None = None


class CreatedSession(ToolsetSnapshotFields):
    """``POST /api/chat/sessions``: the new conversation and the one-shot ticket that opens its stream."""

    id: str
    surface: str
    title: str | None = None
    agent_id: str | None = None
    memory_off: bool
    attached_upload_ids: list[str]
    subject: SessionSubject | None = None
    artifact_chat: ArtifactChatState | None = None
    ws_ticket: str
    ws_url: str


class ChatSessionRow(BaseModel):
    """One conversation in ``GET /api/chat/sessions``."""

    id: str
    surface: str
    title: str | None = None
    started_at: ChatStamp | None = None
    last_message_at: ChatStamp | None = None
    message_count: int | None = None
    paused: bool
    agent_id: str | None = None
    agent_label: str
    agent_thread: str | None = None
    pinned: bool
    pinned_at: ChatStamp | None = None
    archived: bool
    status: SessionStatusSnapshot | None = None
    subject: SessionSubject | None = None
    memory_off: bool
    url: str
    profile_context: CompanionBinding | None = None
    artifact_chat: ArtifactChatState | None = None
    agent_name: str | None = None
    agent_is_default: bool
    agent_unresolved: bool
    agent_initials: str
    agent_deleted: bool
    unattended: bool
    answered: bool | None = None
    model: str | None = None
    agent_model: str | None = None


class ChatModelChoices(BaseModel):
    """``GET /api/chat/models``: the models a person may choose for a conversation."""

    models: list[str]
    cache_seconds: int


class SessionModelResponse(BaseModel):
    """``PUT /api/chat/sessions/{chat_id}/model``: the conversation's chosen model, ``null`` for none."""

    id: str
    model: str | None = None


class ChatSessionsPage(BaseModel):
    """The paged envelope ``GET /api/chat/sessions`` answers once any paging parameter is given."""

    sessions: list[ChatSessionRow]
    next_cursor: str | None = None


FeedbackReason = Literal["wrong_number", "wrong_data", "misread_question", "hard_to_read"]


class FeedbackRecorded(BaseModel):
    id: str
    turn_id: str
    verdict: Literal["up", "down"]
    comment: str | None = None
    reasons: list[FeedbackReason] = []
    updated_at: ChatStamp | None = None


class ChatCostPricedAs(BaseModel):
    input_per_mtok: float
    output_per_mtok: float
    cache_read_per_mtok: float
    cache_write_per_mtok: float


class ChatCostSessionRow(BaseModel):
    session_id: str | None = None
    user_email: str | None = None
    model: str | None = None
    models: list[str] = []
    priced_as: ChatCostPricedAs | None = None
    cost_source: Literal["call_ledger", "message_tokens"] = "message_tokens"
    cost_complete: bool = True
    cost_accounting: Literal["unavailable", "partial", "recorded"] = "recorded"
    messages: int
    cache_recorded_messages: int
    cache_accounting: Literal["unavailable", "partial", "recorded"]
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    cost_usd: float | None
    timing_recorded_messages: int
    timing_accounting: Literal["unavailable", "partial", "recorded"]
    llm_calls: int
    llm_duration_ms: int
    llm_ttfb_ms: int
    avg_completion_ms: int | None = None
    avg_ttfb_ms: int | None = None
    last_message_at: ChatStamp | None = None


class ChatCostTotals(BaseModel):
    messages: int
    cache_recorded_messages: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    cost_usd: float | None
    cost_complete: bool = True
    cost_accounting: Literal["unavailable", "partial", "recorded"] = "recorded"
    timing_recorded_messages: int
    llm_calls: int
    llm_duration_ms: int
    llm_ttfb_ms: int
    cached_input_share: float | None = None
    avg_completion_ms: int | None = None
    avg_ttfb_ms: int | None = None


class ChatCost(BaseModel):
    """What one conversation has cost so far, priced by ``src/llm_pricing.py``."""

    window: str
    since: ChatStamp | None = None
    totals: ChatCostTotals
    sessions: list[ChatCostSessionRow]
    notes: list[str]


class NextActionRecorded(BaseModel):
    recorded: bool


class ChatSkill(BaseModel):
    name: str
    description: str | None = None
    source: Literal["bundled", "marketplace"]


class ChatCommand(BaseModel):
    name: str
    description: str | None = None
    source: Literal["marketplace", "builtin"]


class ChatSkillsCatalog(BaseModel):
    """The composer's slash menu: invokable skills, the stack plugins' slash commands and ``/clear`` when on."""

    skills: list[ChatSkill]
    commands: list[ChatCommand]


class SuggestionAction(BaseModel):
    kind: Literal["prompt"]
    text: str


class SuggestionSource(BaseModel):
    kind: str
    id: str


class Suggestion(BaseModel):
    id: str
    label: str
    icon: str
    description: str
    action: SuggestionAction
    sources: list[SuggestionSource]


class ChatSuggestions(BaseModel):
    """The caller's "Suggested for you" list."""

    items: list[Suggestion]


class LandingAdminNotice(BaseModel):
    cta: str
    href: str


class LandingAdminSetup(BaseModel):
    done: int
    total: int
    complete: bool


class LandingConnectOption(BaseModel):
    label: str
    href: str
    primary: bool


class LandingCapabilities(BaseModel):
    tables_total: int | None
    is_admin: bool


class LandingReachItem(BaseModel):
    kind: str
    name: str
    status: str


class LandingStarterSource(BaseModel):
    kind: str
    name: str


class LandingStarter(BaseModel):
    text: str
    source: LandingStarterSource | None = None


class LandingConnectionIssue(BaseModel):
    name: str
    state: Literal["expired", "not_connected"]
    href: str


class LandingAgentReach(BaseModel):
    reach: list[LandingReachItem]
    skills: list[str]
    starters: list[LandingStarter]
    blocked: int = 0
    reach_more: int = 0
    skills_more: int = 0
    scoped: bool = False
    state: str | None = None
    connection_issues: list[LandingConnectionIssue] = []


class ChatLanding(BaseModel):
    """What the chat's empty state shows: the setup notice, the reader's reach and each agent's starters."""

    admin_notice: LandingAdminNotice | None
    admin_setup: LandingAdminSetup | None
    connect_options: list[LandingConnectOption]
    home_returning: bool
    home_offer_tools: bool
    home_no_reach: bool
    chat_capabilities: LandingCapabilities
    chat_agent_reach: dict[str, LandingAgentReach]
    landing_role: str
    landing_state: str


class JourneyState(BaseModel):
    """The caller's onboarding milestones and their count of successful answers."""

    first_asked: bool
    stack_setup_done: bool
    explored_stack: bool
    catalog_discovered: bool
    use_anywhere: bool
    agent_created: bool
    onboarded: bool
    successful_answers: int


class StatusStreamTicket(BaseModel):
    """A one-shot ticket for the caller's per-user status WebSocket."""

    ws_ticket: str
    ws_url: str


class PrepareStarted(BaseModel):
    started: bool


class WithoutPluginsSet(BaseModel):
    """The conversation continues without plugins until its plugin check can run again."""

    without_plugins: bool


class SessionRuntimeUnavailableDetail(BaseModel):
    error: Literal[
        "session_runtime_unavailable",
        "session_plugins_changed",
        "session_plugins_unverifiable",
        "session_awaiting_import",
    ]
    message: str
    cause: str | None = None
    fixed_by: str | None = None
    actions: list[str] | None = None


class SessionRuntimeUnavailableError(BaseModel):
    """The conversation's runtime cannot start now; ``session_plugins_changed`` means its plugins could not be matched to the caller's current plugin access, ``session_plugins_unverifiable`` that they cannot be checked now (``cause`` says why, ``fixed_by`` who can fix it, ``actions`` lists what the user can do: ``retry``, and ``continue_without_plugins`` unless the agent is paused), ``session_awaiting_import`` that it predates a chat runtime change and its files are not imported yet."""

    detail: SessionRuntimeUnavailableDetail


class AgentPausedDetail(BaseModel):
    kind: Literal["agent_owner_deactivated"]
    message: str


class AgentPausedError(BaseModel):
    """The conversation's agent is paused because its owner's account is deactivated; an admin can reactivate the owner or move the agent to a new owner."""

    detail: AgentPausedDetail


class MessageTextPart(_StoredRecord):
    type: Literal["text"]
    text: str
    steering: SteeringOutcome | None = None


class MessageToolPart(_StoredRecord):
    """A tool call at its position in the answer; ``result`` and ``is_error`` arrive with the result."""

    type: Literal["tool"]
    tool_use_id: str
    tool: str
    args: dict[str, JsonValue] = Field(default_factory=dict)
    state: Literal["input-available", "output-available", "output-error"]
    result: JsonValue = None
    is_error: bool | None = None
    approval: str | None = None
    approval_action: str | None = None


class MessageContextClearedPart(_StoredRecord):
    """The mark `/clear` leaves at its position: what the agent sees starts after it."""

    type: Literal["context_cleared"]
    message_id: str | None = None
    created_at: str | None = None
    sender_email: str | None = None
    reason: Literal["length_limit"] | None = None


MessagePart = Annotated[MessageTextPart | MessageToolPart | MessageContextClearedPart, Field(discriminator="type")]


class StoredToolCall(_StoredRecord):
    """A positionless ``{tool, args}`` entry, or the marker an interrupted turn stores in place of one."""

    tool: str | None = None
    args: dict[str, JsonValue] | None = None
    interrupted: bool | None = None
    reason: str | None = None


class SourceClaim(BaseModel):
    """One line of an answer's ``sources`` block, checked against the turn's tool activity."""

    kind: str
    ref: str
    verified: bool | None = None
    origin: str | None = None
    why: str | None = None
    title: str | None = None
    url: str | None = None
    share_id: str | None = None
    version: int | None = None
    query: str | None = None
    refreshed_at: str | None = None


class CardFilter(BaseModel):
    text: str
    origin: str | None = None


class AnswerCard(BaseModel):
    label: str
    value: str
    change: str | None = None
    period: str
    compare: str | None = None
    filters: list[CardFilter]
    data_as_of: str | None = None
    headline: str | None = None


class CantHelp(BaseModel):
    reason: str


class MessageSources(BaseModel):
    declared: bool
    claims: list[SourceClaim]
    card: AnswerCard | None = None
    cant_help: CantHelp | None = None


class MessageFile(BaseModel):
    path: str
    name: str
    size_bytes: int


class ConversationArtifact(BaseModel):
    """One artifact this conversation touched, as the chat lists it under Artifacts."""

    artifact_id: str
    share_id: str | None = None
    title: str
    url: str | None = None
    version: int | None = None
    roles: list[str]
    new_version: int | None = None
    head_version: int | None = None
    comment_url: str | None = None


class AgentExchangeChoice(BaseModel):
    """One answer the owner can send to another person's agent with one click."""

    answer: str
    label: str
    text: str


class AgentExchangeCardLabels(BaseModel):
    """The card's words in the owner's language."""

    card_status: str
    card_answered: str
    btn_send: str
    btn_edit: str
    btn_decline: str
    btn_send_edited: str
    btn_cancel: str


class AgentExchangeCard(BaseModel):
    """A decision brief: the answers the owner can send to another person's agent."""

    lang: str
    choices: list[AgentExchangeChoice]
    edit_prefix: str
    edit_text: str
    labels: AgentExchangeCardLabels


class AgentQuestionCard(BaseModel):
    """A question an agent put to this reader, and whether it is still open."""

    question_id: str
    state: str
    paused: bool
    expires_at: ChatStamp | None = None
    answered: bool
    answered_late: bool
    for_owner: bool = False
    why: str | None = Field(
        default=None,
        description="Why this reader got the question when it was handed over to them: their backup or manager role and who did not answer.",
    )
    exchange: AgentExchangeCard | None = None


class AgentHandoffPermission(BaseModel):
    """Whether this reader allowed one agent to hand work to another."""

    state: str
    from_agent: str
    to_agent: str
    other_owner: str | None = None
    from_agent_owner: str | None = None
    from_agent_id: str | None = None
    to_agent_id: str | None = None
    goal: str | None = None


class AgentHandoffChainAgent(BaseModel):
    """One agent in a chain of handed-off work; ``openable`` is false for one this reader cannot open."""

    id: str
    name: str
    openable: bool


class AgentHandoffChainStep(BaseModel):
    """Where one handoff in a chain stands, by the agent it was handed to."""

    to_agent_id: str | None = None
    status: str


class AgentHandoffChain(BaseModel):
    """The agents a piece of work passed through, in order, and where it stands."""

    chain_id: str
    agents: list[AgentHandoffChainAgent]
    status: str
    stoppable: bool
    steps: list[AgentHandoffChainStep] = []


class AgentHandoffCard(BaseModel):
    """A permission request or the chain line a handoff post carries."""

    handoff_id: str
    permission: AgentHandoffPermission | None = None
    chain: AgentHandoffChain | None = None


class StandingInstructionEvent(BaseModel):
    """A standing instruction this user message added, changed or removed."""

    instruction_id: str
    revision_id: str
    action: Literal["add", "update", "remove"]
    text: str
    undone: bool
    undoable: bool


class ChatMessage(BaseModel):
    """One persisted message; ``sources``, ``files`` and ``artifacts`` ride assistant rows only."""

    id: str
    role: str
    content: str | None = None
    tool_calls: list[StoredToolCall] | None = None
    parts: list[MessagePart] | None = None
    sender_email: str | None = None
    created_at: ChatStamp | None = None
    turn_id: str | None = None
    client_msg_id: str | None = None
    sources: MessageSources | None = None
    files: list[MessageFile] | None = None
    agent_question: AgentQuestionCard | None = None
    agent_handoff: AgentHandoffCard | None = None
    artifacts: list[ConversationArtifact] | None = None
    standing_instruction_events: list[StandingInstructionEvent] | None = None


class MessagesPage(BaseModel):
    """The paged envelope ``GET /api/chat/sessions/{id}/messages`` answers once ``limit`` or ``cursor`` is given."""

    messages: list[ChatMessage]
    next_cursor: str | None = None
    agent_post_seq: int | None = None
