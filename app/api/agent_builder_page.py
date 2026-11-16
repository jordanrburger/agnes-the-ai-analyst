from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.auth.access import can_access, require_agent_profiles_enabled
from app.auth.dependencies import get_current_user
from app.auth.elevation import admin_reach
from app.resource_types import ResourceType

router = APIRouter(
    prefix="/api/v1/agent-builder",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)


class PoliciedTable(BaseModel):
    table_id: str
    name: str
    access_policy: bool = True
    policy: dict[str, Any] | None = None


class KnowledgeSource(BaseModel):
    id: str
    kind: Literal["data", "memory", "file"]
    name: str
    description: str = ""
    meta: str = ""
    access_policy: bool | None = None
    policied_tables: list[PoliciedTable] | None = None


class SuggestedSchedule(BaseModel):
    cadence: str
    text: str
    prompt: str


class DataGap(BaseModel):
    name: str
    state: Literal["missing", "no_access"]


class TemplateFields(BaseModel):
    name: str | None = None
    instructions: str | None = None
    role: str | None = None
    tone: str | None = None
    greeting: str | None = None
    knowledge: list[str] | None = None
    suggested_schedule: SuggestedSchedule | None = None
    data_gaps: list[DataGap] | None = None


class TemplatePrefill(BaseModel):
    id: str
    fields: TemplateFields | None = None
    error: str | None = None


class WalletAllowance(BaseModel):
    daily_usd: str
    monthly_usd: str
    frozen: bool
    spent_today_usd: str
    spent_month_usd: str


class WalletSpending(BaseModel):
    available: bool
    allowance: WalletAllowance | None = None


class DailySpendLimit(BaseModel):
    daily_cap_usd: float
    spent_today_usd: float | None = None
    limit_reached: bool | None = None
    as_of: str | None = None


class VoiceState(BaseModel):
    available: bool
    ready: bool


class BuilderSwitches(BaseModel):
    report_actions: bool
    standing_instructions: bool
    instruction_history: bool
    artifact_reach: bool
    inbound_triggers: bool | None = None
    tools_runtime: bool
    model_routing: bool = False
    agent_panel: bool = False
    chat_channels: bool = False
    approval_levels: bool = False
    personal_agent_link: bool = False


class BuilderViewer(BaseModel):
    is_admin: bool
    chat_enabled: bool
    can_chat: bool


class AgentBuilderPageContext(BaseModel):
    viewer: BuilderViewer
    knowledge: list[KnowledgeSource]
    attached_names: dict[str, str]
    template_prefill: TemplatePrefill | None = None
    attention_by_agent: dict[str, int]
    switches: BuilderSwitches
    wallet: WalletSpending | None = None
    daily_limit: DailySpendLimit | None = None
    voice: VoiceState


def _page_context(app: Any, user: dict, template: str | None) -> AgentBuilderPageContext:
    from app.api.chat import chat_is_available
    from app.chat.tool_runtime import tools_runtime_available
    from app.instance_config import get_agent_inbound_triggers_enabled
    from app.services.agent_activity import attention_by_agent
    from app.services.agent_builder_page import (
        agent_template_prefill,
        attached_knowledge_names,
        daily_spend_limit,
        wallet_spending,
    )
    from app.services.agent_ingredients import knowledge_sources_for
    from app.web.chrome_state import agent_panel_nav_enabled
    from app.web.page_flags import (
        agent_artifact_reach_enabled,
        instruction_history_enabled,
        report_actions_enabled,
        standing_instructions_enabled,
        voice_page_state,
    )
    from connectors.llm.routing import routing_enabled
    from app.chat.approval_level import enabled as approval_levels_enabled
    from src.chat_channels.config import channels_enabled
    from app.switches import switch_value

    knowledge = knowledge_sources_for(user)
    chat_enabled = chat_is_available(app)
    prefill = agent_template_prefill(template, user)
    return AgentBuilderPageContext(
        viewer=BuilderViewer(
            is_admin=admin_reach(user),
            chat_enabled=chat_enabled,
            can_chat=chat_enabled and can_access(user["id"], ResourceType.CHAT.value, "chat"),
        ),
        knowledge=[KnowledgeSource.model_validate(k) for k in knowledge],
        attached_names=attached_knowledge_names(user["id"], {str(k.get("id")) for k in knowledge}),
        template_prefill=TemplatePrefill.model_validate(prefill) if prefill else None,
        attention_by_agent=attention_by_agent(user["id"]),
        switches=BuilderSwitches(
            report_actions=report_actions_enabled(),
            standing_instructions=standing_instructions_enabled(),
            instruction_history=instruction_history_enabled(),
            artifact_reach=agent_artifact_reach_enabled(),
            inbound_triggers=get_agent_inbound_triggers_enabled(),
            tools_runtime=tools_runtime_available(),
            model_routing=routing_enabled(),
            agent_panel=agent_panel_nav_enabled(),
            chat_channels=channels_enabled(),
            approval_levels=approval_levels_enabled(),
            personal_agent_link=bool(switch_value("personal_agent_builder_link")),
        ),
        wallet=WalletSpending.model_validate(w) if (w := wallet_spending(user["id"])) else None,
        daily_limit=DailySpendLimit.model_validate(d)
        if (d := daily_spend_limit(app, user.get("email") or ""))
        else None,
        voice=VoiceState.model_validate(voice_page_state()),
    )


@router.get("/page-context", response_model=AgentBuilderPageContext)
async def get_agent_builder_page_context(
    request: Request,
    template: str | None = Query(default=None, max_length=200),
    user: dict = Depends(get_current_user),
) -> AgentBuilderPageContext:
    return await run_in_threadpool(_page_context, request.app, user, template)
