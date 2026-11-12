from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class SessionRuntimeBinding:
    kind: Literal["docker", "kai-agent", "copilot-gateway"]
    provider: Any
    credential_policy: Literal["native", "kai", "copilot-gateway"]
    requires_verified_retirement: bool


class RetiredGatewayProvider:
    can_prepare = False
    verifies_termination = True
    sandbox_outlives_handle = True

    async def destroy(self, *, sandbox_id: str) -> None:
        raise RuntimeError("Historical Copilot gateway execution requires verified operator retirement")

    async def verify_terminated(self, *, sandbox_id: str) -> bool:
        return False

    def forget_terminated(self, sandbox_id: str) -> None:
        return None
