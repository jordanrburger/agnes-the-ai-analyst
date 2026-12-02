from __future__ import annotations

import json
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset
from pydantic_ai.toolsets.abstract import ToolsetTool
from pydantic_core import SchemaValidator, core_schema

from src.monitoring.runtime import assert_evaluation_current
from src.monitoring.schemas import MonitoringRefused

_VALIDATOR = SchemaValidator(core_schema.dict_schema(core_schema.str_schema(), core_schema.any_schema()))


class MonitoringToolset(AbstractToolset[None]):
    def __init__(self, turn: Any):
        self.turn = turn

    @property
    def id(self) -> str:
        return "monitoring"

    async def get_tools(self, ctx: RunContext[None]) -> dict[str, ToolsetTool[None]]:
        descriptions = {
            "monitoring_observations": "Read the admitted indicator values, sources and previous assessment.",
            "monitoring_context": "Read the audience-approved documents and authored context for this evaluation.",
        }
        return {
            name: ToolsetTool(
                toolset=self,
                tool_def=ToolDefinition(
                    name=name,
                    description=description,
                    parameters_json_schema={"type": "object", "properties": {}, "additionalProperties": False},
                    metadata={"read_only": True},
                ),
                max_retries=1,
                args_validator=_VALIDATOR,
            )
            for name, description in descriptions.items()
        }

    async def call_tool(self, name: str, tool_args: dict, ctx: RunContext[None], tool: ToolsetTool[None]) -> str:
        import asyncio

        try:
            await asyncio.to_thread(
                assert_evaluation_current, self.turn.monitoring_evaluation_id, self.turn.monitoring_attempt_token
            )
        except MonitoringRefused as exc:
            raise ToolFailed(exc.message) from exc
        if tool_args:
            raise ToolFailed("This tool takes no arguments.")
        bundle = self.turn.monitoring_input or {}
        if name == "monitoring_observations":
            result: Any = {
                key: bundle.get(key) for key in ("observations", "evidence", "previous", "previous_findings", "skills")
            }
        elif name == "monitoring_context":
            result = bundle.get("context") or []
        else:
            raise ToolFailed("This tool is not available in monitoring.")
        return json.dumps(result, ensure_ascii=False, default=str)
