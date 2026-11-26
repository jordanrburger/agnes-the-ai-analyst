from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.api.package_access_requests import PackageAccessRequestState
from app.auth.dependencies import get_current_user

router = APIRouter(prefix="/api/page-data", tags=["page-data"])


class SettingsPageData(BaseModel):
    memory: bool
    watches: bool
    personal_agent: bool
    personal_agent_href: str
    inbox: bool


class MemoryReviewPageData(BaseModel):
    curator: bool
    metric_owner: bool
    topic_findings: bool | None = None
    skill_proposals: bool | None = None
    curated_domain_ids: list[str] | None = None
    review_status: bool | None = None
    team_hint: bool | None = None
    data_requests: bool | None = None
    curator_routing: bool | None = None
    business_owner_routing: bool | None = None
    decision_owner: bool | None = None
    question_decide: bool | None = None
    metric_notes: bool | None = None
    questions: bool | None = None


class EditorAssistant(BaseModel):
    enabled: bool
    configured: bool
    max_document_chars: int | None = None


class ArtifactsPageData(BaseModel):
    space_reader_enabled: bool = False
    confluence_import_enabled: bool = False
    web_editor: bool
    editor_assistant: EditorAssistant
    sheets: bool = False
    sheet_engine_version: str = ""
    edit_prompt: str
    static_previews: bool
    public_links: bool
    default_visibility: Literal["instance", "public"]
    host: str | None
    origin: str | None
    apps: bool
    viewer: bool
    metric_governance: bool


class AutoNotedMemory(BaseModel):
    id: str
    content: str


class ComposerMemory(BaseModel):
    on: bool
    notes: int
    agent_id: str | None
    auto_noted: list[AutoNotedMemory]


class MediaUpload(BaseModel):
    accept: str
    hint: str


class VoiceState(BaseModel):
    available: bool
    ready: bool


class ChatPageData(BaseModel):
    artifacts: ArtifactsPageData
    agent_conversations: bool
    web_journey_metrics: bool
    user_memory: ComposerMemory
    media_upload: MediaUpload
    pin_to_home: bool
    voice: VoiceState
    stream_block_sealing: bool
    merge_follow_ups: bool
    quick_choices: bool
    question_offers: bool = False
    decision_offers: bool = False
    message_max_chars: int


class PersonalAgentPageData(BaseModel):
    agent_conversations: bool
    standing_instructions: bool


class HomePageData(BaseModel):
    artifacts: bool
    agents: bool
    guided_add: bool
    monitored_indicators: bool = False
    focus: bool = False


class NotSharedReason(BaseModel):
    kind: Literal["not_shared"]
    object_kind: str
    name: str
    request_destination: Literal["url", "webhook"] | None = None
    request: PackageAccessRequestState | None = None


class ArtifactUnavailableReason(BaseModel):
    kind: Literal["artifact_unavailable"]
    share: str


class BridgeReason(BaseModel):
    kind: Literal["bridge"]
    href: str
    name: str


class ViewAsSelfReason(BaseModel):
    kind: Literal["view_as_self"]


class ViewAsReason(BaseModel):
    kind: Literal["view_as"]
    target_email: str


class AdminElevationPausedReason(BaseModel):
    kind: Literal["admin_elevation_paused"]


class ErrorDebug(BaseModel):
    path: str
    message: str
    traceback: str | None


class ErrorPage(BaseModel):
    code: int
    title: str
    explain: str
    tone: Literal["gone", "locked", "broken", "wait"]
    reason: (
        NotSharedReason
        | ArtifactUnavailableReason
        | BridgeReason
        | ViewAsSelfReason
        | ViewAsReason
        | AdminElevationPausedReason
        | None
    )
    request_id: str | None
    debug: ErrorDebug | None


class RefusalPageData(BaseModel):
    error: ErrorPage | None


@router.get("/settings", response_model=SettingsPageData)
def settings_page_data(request: Request, user: dict = Depends(get_current_user)):
    """Which of the caller's own settings areas the settings pages show."""
    from app.web.spa import _settings_flags

    return _settings_flags(request, user)


@router.get("/memory-review", response_model=MemoryReviewPageData, response_model_exclude_none=True)
def memory_review_page_data(user: dict = Depends(get_current_user)):
    """The caller's memory review roles and the review switches the Improvement pages read."""
    from app.web.spa import _memory_review_roles

    return _memory_review_roles(user)


@router.get("/artifacts", response_model=ArtifactsPageData)
def artifacts_page_data(_user: dict = Depends(get_current_user)):
    """The instance's Artifact settings the Artifact pages and the editor assistant read."""
    from app.web.spa import _artifact_settings

    return _artifact_settings()


@router.get("/chat", response_model=ChatPageData)
def chat_page_data(request: Request, user: dict = Depends(get_current_user)):
    """What the chat composer offers the caller: memory, uploads, voice, Pin to Home and Artifact links."""
    from app.chat.agent_conversations import conversations_enabled
    from app.instance_config import chat_message_max_chars, get_agent_profiles_enabled
    from app.switches import switch_value
    from app.web.page_flags import (
        chat_pin_to_home_enabled,
        voice_enabled,
        voice_page_state,
        web_journey_metrics_enabled,
    )
    from app.web.spa import _artifact_settings, _chat_media_upload, _chat_user_memory, _is_view_as

    return {
        "artifacts": _artifact_settings(),
        "agent_conversations": conversations_enabled() and get_agent_profiles_enabled(),
        "web_journey_metrics": web_journey_metrics_enabled(),
        "user_memory": _chat_user_memory(user),
        "media_upload": _chat_media_upload(),
        "pin_to_home": chat_pin_to_home_enabled(request) and not _is_view_as(user),
        "voice": voice_page_state() if voice_enabled() else {"available": False, "ready": False},
        "stream_block_sealing": bool(switch_value("chat_stream_block_sealing")),
        "merge_follow_ups": bool(switch_value("chat_merge_follow_ups")),
        "quick_choices": bool(switch_value("quick_choices")),
        "question_offers": bool(switch_value("corporate_memory_v2") and switch_value("memory_question_offers")),
        "decision_offers": bool(
            switch_value("corporate_memory_v2")
            and switch_value("company_decisions")
            and switch_value("memory_decision_offers")
        ),
        "message_max_chars": chat_message_max_chars(),
    }


@router.get("/personal-agent", response_model=PersonalAgentPageData)
def personal_agent_page_data(_user: dict = Depends(get_current_user)):
    """Which parts of the personal agent page are switched on."""
    from app.chat.agent_conversations import conversations_enabled
    from app.instance_config import get_agent_profiles_enabled
    from app.web.spa import _standing_instructions_enabled

    return {
        "agent_conversations": conversations_enabled() and get_agent_profiles_enabled(),
        "standing_instructions": _standing_instructions_enabled(),
    }


@router.get("/home", response_model=HomePageData)
def home_page_data(user: dict = Depends(get_current_user)):
    """Which Home blocks have a feature behind them."""
    from app.web.spa import _home_features

    return _home_features(user.get("id"))


@router.get("/refusal", response_model=RefusalPageData)
def refusal_page_data(
    request: Request,
    path: str = Query(..., max_length=2048, description="The page path, with its query string"),
    user: dict = Depends(get_current_user),
):
    """The error page a document load of `path` would render for the caller, or `null` when it would not refuse."""
    from app.web.error_page import error_page_payload
    from app.web.spa import path_refusal

    parts = urlsplit(path)
    if not parts.path.startswith("/") or parts.scheme or parts.netloc:
        return {"error": None}
    page = Request(
        {**request.scope, "path": parts.path, "raw_path": parts.path.encode(), "query_string": parts.query.encode()}
    )
    refusal = path_refusal(page, user)
    if refusal is None:
        return {"error": None}
    return {"error": error_page_payload(parts.path, user, refusal.status_code, refusal.detail)}
