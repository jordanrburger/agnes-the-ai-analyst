from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

CheckStatus = Literal["ok", "red", "unknown"]
CheckKind = Literal["local", "probe"]


@dataclass(frozen=True)
class Check:
    code: str
    status: CheckStatus
    kind: CheckKind
    message: str
    path: str = ""
    subject: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "status": self.status,
            "kind": self.kind,
            "message": self.message,
            "path": self.path,
            "subject": self.subject,
        }


@dataclass
class ReadinessReport:
    artifact_id: str
    version_number: int | None
    digest: str | None
    ready: bool
    authority_epoch: int | None
    checks: list[Check] = field(default_factory=list)
    disclosure: dict[str, Any] = field(default_factory=lambda: {"acknowledgements_required": [], "blocked": []})
    pins: dict[str, Any] = field(default_factory=dict)
    execution_snapshot: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0
    probed_connections: int = 0

    def public(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "version_number": self.version_number,
            "digest": self.digest,
            "ready": self.ready,
            "authority_epoch": self.authority_epoch,
            "checks": [c.public() for c in self.checks],
            "disclosure": self.disclosure,
            "duration_ms": self.duration_ms,
            "probed_connections": self.probed_connections,
        }


def readiness(
    artifact_id: str,
    version_number: int | None = None,
    *,
    acknowledged: Collection[str] = (),
    probe: bool = True,
    now: datetime | None = None,
) -> ReadinessReport:
    return ReadinessReport(
        artifact_id=artifact_id,
        version_number=version_number,
        digest=None,
        ready=False,
        authority_epoch=None,
        checks=[Check("readiness_unavailable", "red", "local", "readiness checks are not available yet")],
    )
