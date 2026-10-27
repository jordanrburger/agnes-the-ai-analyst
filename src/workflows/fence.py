from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.workflows.errors import WorkflowError


class LeaseLost(WorkflowError):
    code = "lease_lost"


@dataclass(frozen=True)
class Fence:
    job_id: str
    lease_token: str

    @property
    def worker(self) -> str:
        return f"{self.job_id}:{self.lease_token[:12]}"


def assert_fence(conn: Any, fence: Fence | None) -> None:
    if fence is None:
        return
    held = conn.execute(
        sa.text(
            "SELECT 1 FROM jobs WHERE id = :id AND lease_token = :token AND status = 'running' "
            "AND lease_expires_at > CURRENT_TIMESTAMP FOR SHARE"
        ),
        {"id": fence.job_id, "token": fence.lease_token},
    ).first()
    if held is None:
        raise LeaseLost("this worker no longer holds the lease on the run's job")
