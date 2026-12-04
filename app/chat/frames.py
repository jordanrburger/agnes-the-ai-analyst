from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from pydantic.json_schema import SkipJsonSchema

from src.workflows.dsl import NAME_PATTERN


class _Frame(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class _Stamped(_Frame):
    seq: int | None = None
    id: str | None = None


class _TurnStamped(_Stamped):
    turn_id: str | None = None


ApprovalDecision = Literal["allow", "allow_session", "deny"]
ApprovalResolution = Literal["allow", "allow_session", "deny", "timeout", "cancelled", "unattended", "superseded"]
QuestionResolution = Literal["answered", "dismissed", "timeout", "unattended", "cancelled"]
ToolPartState = Literal["input-available", "output-available", "output-error"]


class ReadyFrame(_Stamped):
    """The stream is attached; the per-sink variant says whether a turn is already running."""

    type: Literal["ready"]
    turn_in_flight: bool | None = None
    heartbeat: bool | None = None
    steering_supported: bool | None = None
    computer_starting: bool | None = None


class AdmissionReadyFrame(_Frame):
    type: Literal["admission_ready"]
    protocol: Literal[1]


class RunnerReadyFrame(_Stamped):
    type: Literal["runner_ready"]


class PongFrame(_Frame):
    type: Literal["pong"]
    turn_in_flight: bool | None = None


class FullRefreshFrame(_Stamped):
    """The replay buffer cannot fill the gap since ``last_seq``; reload the transcript."""

    type: Literal["full_refresh"]


class SessionRenamedFrame(_Stamped):
    type: Literal["session_renamed"]
    chat_id: str
    title: str


class FrameSenderAgent(BaseModel):
    id: str
    name: str


class HistoryMessageFrame(_Stamped):
    """A persisted user message replayed to a sink that attached with history."""

    type: Literal["user_msg"]
    content: str
    sender_email: str | None = None
    sender_agent: FrameSenderAgent | None = None
    client_msg_id: str | None = None
    message_id: str | None = None
    turn_id: str | None = None


class UserMessageAckFrame(_Frame):
    """The submit is persisted (``message_id``) or was already persisted (``duplicate``)."""

    type: Literal["user_message_ack"]
    client_msg_id: str | None = None
    message_id: str | None = None
    duplicate: bool | None = None
    turn_id: str | None = None
    state: str | None = None


class UserMessageNackFrame(_Frame):
    """The submit was refused before it was persisted."""

    type: Literal["user_message_nack"]
    reason: str
    client_msg_id: str | None = None
    message: str | None = None


class SteerResultFrame(_TurnStamped):
    type: Literal["steer_result"]
    client_msg_id: str
    status: Literal["requested", "delivered", "rejected", "unconfirmed"]
    reason: str | None = None
    message_id: str | None = None


class ErrorFrame(_TurnStamped):
    """A refusal or a failed turn; ``kind`` names which, ``persisted`` whether the submit was kept."""

    type: Literal["error"]
    kind: str
    message: str | None = None
    client_msg_id: str | None = None
    persisted: bool | None = None
    message_id: str | None = None
    resumable: bool | None = None
    retry_after_seconds: int | None = None
    reason: str | None = None
    request_id: str | None = None
    card_state: str | None = None
    auto_respawn: bool | None = None
    max_chars: int | None = None
    cause: str | None = None
    fixed_by: str | None = None
    actions: list[str] | None = None


class TokenFrame(_TurnStamped):
    type: Literal["token"]
    text: str


class ActivityFrame(_Stamped):
    """What the engine is doing before any answer text exists."""

    type: Literal["activity"]
    kind: Literal["starting", "thinking", "compacting", "tool_input", "reaction"]
    tool: str | None = None
    tool_use_id: str | None = None
    emoji: str | None = None


class AttachmentProgressFrame(_Stamped):
    type: Literal["attachment_progress"]
    message: str


class ToolCallFrame(_TurnStamped):
    type: Literal["tool_call"]
    tool_use_id: str | None = None
    tool: str
    args: dict[str, JsonValue]
    emitted_at: float | None = None
    approval: ApprovalResolution | None = None
    approval_action: str | None = None


class ToolResultFrame(_TurnStamped):
    """A tool's outcome, paired with its call on ``tool_use_id``; ``result`` may carry a data-app directive."""

    type: Literal["tool_result"]
    tool_use_id: str | None = None
    tool: str | None = None
    result: JsonValue = None
    is_error: bool | None = None
    emitted_at: float | None = None


class TextPart(_Open):
    type: Literal["text"]
    text: str


class ToolPart(_Open):
    type: Literal["tool"]
    tool_use_id: str
    tool: str
    args: dict[str, JsonValue] = Field(default_factory=dict)
    state: ToolPartState
    result: JsonValue = None
    is_error: bool | None = None
    approval: str | None = None
    approval_action: str | None = None


MessagePart = Annotated[TextPart | ToolPart, Field(discriminator="type")]


class StoredToolCall(_Open):
    tool: str | None = None
    args: dict[str, JsonValue] | None = None
    interrupted: bool | None = None
    reason: str | None = None


class SourceClaim(_Frame):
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


class CardFilter(_Frame):
    text: str
    origin: str | None = None


class AnswerCard(_Frame):
    label: str
    value: str
    change: str | None = None
    period: str
    compare: str | None = None
    filters: list[CardFilter]
    data_as_of: str | None = None
    headline: str | None = None


class CantHelp(_Frame):
    reason: str


class BrainSource(_Frame):
    page_id: str
    title: str
    url: str | None = None
    taught_by: str | None = None
    changed_at: str | None = None


class AnswerSources(_Frame):
    declared: bool
    claims: list[SourceClaim]
    card: AnswerCard | None = None
    cant_help: CantHelp | None = None
    brain: list[BrainSource] | None = None


class ConversationArtifact(_Frame):
    artifact_id: str
    share_id: str | None = None
    title: str
    url: str | None = None
    version: int | None = None
    roles: list[str]
    new_version: int | None = None
    head_version: int | None = None
    comment_url: str | None = None


class AssistantMessageFrame(_TurnStamped):
    """A finished answer: its ordered ``parts``, verified ``sources`` and the conversation's artifacts."""

    type: Literal["assistant_message"]
    content: str
    parts: list[MessagePart] | None = None
    tool_calls: list[StoredToolCall] | None = None
    sources: AnswerSources | None = None
    artifacts: list[ConversationArtifact] | None = None
    sender_email: str | None = None
    interrupted_reason: str | None = None
    interrupted_message: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    cache_creation_1h_tokens: int | None = None
    model: str | None = None
    llm_calls: int | None = None
    llm_duration_ms: int | None = None
    llm_ttfb_ms: int | None = None


class DoneFrame(_TurnStamped):
    type: Literal["done"]
    completion: Literal["executor_end", "not_submitted", "unverified"] | None = None


class CancelledFrame(_TurnStamped):
    type: Literal["cancelled"]


class TurnMergedFrame(_TurnStamped):
    """The answer in progress was stopped so a message sent meanwhile is answered with it; drop its text."""

    type: Literal["turn_merged"]


class FollowUpTakenFrame(_TurnStamped):
    """The agent took these waiting messages into the answer it is writing; an unfinished answer restarts."""

    type: Literal["follow_up_taken"]
    turn_ids: list[str]


class CancelResultFrame(_Frame):
    """What a ``cancel`` reached: the running turn, a turn that already changed, or nothing."""

    type: Literal["cancel_result"]
    outcome: Literal["delivered", "turn_changed", "published", "no_runner", "not_running"]


class ConfirmationRequiredFrame(_TurnStamped):
    type: Literal["confirmation_required"]
    reason: Literal["tool_call_budget"]
    budget: int
    attended: bool | None = None


class ApprovalRequestFrame(_TurnStamped):
    """A tool call held for a person's decision; ``preview`` is the artifact-write card when present."""

    type: Literal["approval_request"]
    request_id: str
    tool: str
    command: str
    command_cut: bool | None = None
    reason: str
    timeout_seconds: int | None = None
    durable: bool | None = None
    parked: bool | None = None
    plan: str | None = None
    tool_use_id: str | None = None
    attended: bool | None = None
    allow_session: bool | None = None
    always_asks: bool | None = None
    decidable: bool | None = None
    owner_check: bool | None = None
    preview: dict[str, JsonValue] | None = None


class ApprovalResolvedFrame(_TurnStamped):
    type: Literal["approval_resolved"]
    request_id: str
    decision: ApprovalResolution
    remembered: bool | None = None
    tool_use_id: str | None = None
    reason: str | None = None


class QuestionOption(_Open):
    label: str
    description: str | None = None


class Question(_Open):
    question: str
    header: str | None = None
    options: list[QuestionOption] = Field(default_factory=list)
    multiSelect: bool | None = None


class QuestionRequestFrame(_TurnStamped):
    type: Literal["question_request"]
    request_id: str
    questions: list[Question]
    timeout_seconds: int
    attended: bool | None = None


class QuestionResolvedFrame(_TurnStamped):
    type: Literal["question_resolved"]
    request_id: str
    decision: QuestionResolution
    answers: dict[str, str] | None = None
    reason: str | None = None


class QuestionAnswerRefusedFrame(_Frame):
    type: Literal["question_answer_refused"]
    request_id: str
    reason: str


class ApprovalDecisionRefusedFrame(_Frame):
    type: Literal["approval_decision_refused"]
    request_id: str
    reason: str


class TurnStateFrame(_Stamped):
    """A durable turn's lifecycle moved: its outcome, execution state, completion evidence or stop."""

    type: Literal["turn_state"]
    turn_id: str
    outcome: str | None = None
    exec_state: Literal["pending", "reserved", "delivered", "ambiguous", "ended", "quiesced"] | None = None
    evidence: str | None = None
    stop: Literal["requested", "confirmed", "unconfirmed"] | None = None
    late: bool | None = None


class StandingInstructionChange(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: str
    action: str
    agent_id: str | None = None
    message_id: str | None = None
    turn_id: str | None = None
    instruction_id: str | None = None
    revision_id: str | None = None
    text: str | None = None


class StandingInstructionFrame(_TurnStamped):
    """A chat command changed the reader's standing instructions."""

    type: Literal["standing_instruction"]
    changes: list[StandingInstructionChange]


class ContextClearedFrame(_Stamped):
    """``/clear`` restarted the agent's context; ``message_id`` is the stored divider."""

    type: Literal["context_cleared"]
    message_id: str | None = None
    created_at: str | None = None
    sender_email: str | None = None
    client_msg_id: str | None = None
    reason: Literal["length_limit"] | None = None


class AdminChangeRequestFrame(_TurnStamped):
    """An admin change from this chat waits for the person's decision on a server-rendered card."""

    type: Literal["admin_change_request"]
    request_id: str
    digest: str | None = None
    expires_at: str | None = None
    preview: dict[str, JsonValue] | None = None


class AdminChangeResolvedFrame(_TurnStamped):
    type: Literal["admin_change_resolved"]
    request_id: str
    state: str
    result_status: int | None = None
    state_reason: str | None = None


class AdminChangeDoneFrame(_TurnStamped):
    """A change made at once under the person's admin rights, shown as one compact row."""

    type: Literal["admin_change_done"]
    request_id: str
    summary: str | None = None
    category: str | None = None
    status: int | None = None
    failed: bool = False


class OutsideContentFrame(_Stamped):
    """Whether this conversation has read content from outside Agnes that the person has not cleared."""

    type: Literal["outside_content"]
    tainted: bool
    sources: list[dict[str, JsonValue]] = Field(default_factory=list)


ServerFrame = Annotated[
    ReadyFrame
    | AdmissionReadyFrame
    | RunnerReadyFrame
    | PongFrame
    | FullRefreshFrame
    | SessionRenamedFrame
    | HistoryMessageFrame
    | UserMessageAckFrame
    | UserMessageNackFrame
    | ErrorFrame
    | TokenFrame
    | ActivityFrame
    | AttachmentProgressFrame
    | ToolCallFrame
    | ToolResultFrame
    | AssistantMessageFrame
    | DoneFrame
    | CancelledFrame
    | TurnMergedFrame
    | FollowUpTakenFrame
    | CancelResultFrame
    | ConfirmationRequiredFrame
    | ApprovalRequestFrame
    | ApprovalResolvedFrame
    | QuestionRequestFrame
    | QuestionResolvedFrame
    | QuestionAnswerRefusedFrame
    | ApprovalDecisionRefusedFrame
    | TurnStateFrame
    | StandingInstructionFrame
    | SteerResultFrame
    | ContextClearedFrame
    | AdminChangeRequestFrame
    | AdminChangeResolvedFrame
    | AdminChangeDoneFrame
    | OutsideContentFrame,
    Field(discriminator="type"),
]


class ArtifactAttachment(_Frame):
    ref: str


class WorkingCopyPage(_Frame):
    tab: Literal["diagram", "readiness", "runs", "approvals", "definition", "settings"]
    run_id: str | SkipJsonSchema[None] = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")
    version: int | SkipJsonSchema[None] = Field(default=None, ge=1)
    summary: str | SkipJsonSchema[None] = Field(default=None, max_length=8000)


class WorkingCopy(_Frame):
    artifact_id: str = Field(min_length=1, max_length=64)
    base_version: int = Field(ge=1)
    yaml: str = Field(min_length=1, max_length=262144)
    selected_step: str | SkipJsonSchema[None] = Field(default=None, pattern=NAME_PATTERN)
    page: WorkingCopyPage | SkipJsonSchema[None] = None


class UserMsgFrame(_Frame):
    """A prompt; ``selection`` is the artifact passage it is about, owner socket only."""

    type: Literal["user_msg"]
    text: str = ""
    client_msg_id: str | None = None
    artifacts: list[ArtifactAttachment] | None = None
    selection: dict[str, JsonValue] | None = None
    about: dict[str, JsonValue] | None = None
    working_copy: WorkingCopy | None = None
    timezone: str | None = Field(default=None, max_length=64)
    admission_protocol: Literal[1] | SkipJsonSchema[None] = None

    @field_validator("admission_protocol", mode="before")
    @classmethod
    def validate_admission_protocol(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("unsupported admission protocol")
        return value


class CancelFrame(_Frame):
    type: Literal["cancel"]


class SteerFrame(_Frame):
    type: Literal["steer"]
    text: str = Field(min_length=1, max_length=20000)
    turn_id: str = Field(min_length=1, max_length=64)
    client_msg_id: str = Field(min_length=1, max_length=64)


class ApprovalDecisionFrame(_Frame):
    type: Literal["approval_decision"]
    request_id: str
    decision: ApprovalDecision
    change: str | None = Field(default=None, max_length=4000)


class QuestionAnswerFrame(_Frame):
    type: Literal["question_answer"]
    request_id: str
    answers: dict[str, str] | None = None
    dismissed: bool | None = None


class PingFrame(_Frame):
    type: Literal["ping"]


ClientFrame = Annotated[
    UserMsgFrame | CancelFrame | SteerFrame | ApprovalDecisionFrame | QuestionAnswerFrame | PingFrame,
    Field(discriminator="type"),
]


class SessionStatusFrame(_Frame):
    """One conversation's state changed; ``outcome`` is set only at ``idle``."""

    type: Literal["session_status"]
    chat_id: str
    state: Literal["idle", "running", "awaiting_approval", "awaiting_answer"]
    outcome: Literal["completed", "error", "budget", "cancelled"] | None = None
    turn_id: str | None = None
    parked: bool | None = None
    at: str


class VoiceCallFrame(_Open):
    type: Literal["voice_call"]
    call_id: str | None = None
    agent_id: str | None = None
    agent_slug: str | None = None
    channel: str | None = None
    state: str | None = None
    connected_at: str | None = None
    end_reason: str | None = None
    chat_session_id: str | None = None
    at: str | None = None


class BackgroundResultReadyFrame(_Frame):
    type: Literal["background_result_ready"]
    chat_id: str
    message_id: str
    run_id: str


StatusStreamFrame = Annotated[
    ReadyFrame | PongFrame | SessionStatusFrame | VoiceCallFrame | BackgroundResultReadyFrame,
    Field(discriminator="type"),
]


class DataAppPreviewDirective(_Open):
    render: Literal["data_app_preview"]
    slug: str
    url: str | None = None


class DataAppRefreshDirective(_Open):
    render: Literal["data_app_preview_refresh"]
    slug: str


class DataAppCloseDirective(_Open):
    render: Literal["data_app_preview_close"]
    slug: str


class DataAppCredentialsDirective(_Open):
    render: Literal["data_app_credentials"]
    slug: str
    url: str | None = None
    password: str | None = None


DataAppDirective = Annotated[
    DataAppPreviewDirective | DataAppRefreshDirective | DataAppCloseDirective | DataAppCredentialsDirective,
    Field(discriminator="render"),
]

PROTOCOL_UNIONS: dict[str, object] = {
    "ServerFrame": ServerFrame,
    "ClientFrame": ClientFrame,
    "StatusStreamFrame": StatusStreamFrame,
    "DataAppDirective": DataAppDirective,
}
