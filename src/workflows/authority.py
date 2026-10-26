from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Operation:
    run_id: str
    contract: str
    operation: str | None = None
    connection: str | None = None
    resources: tuple[str, ...] = ()
    outputs: tuple[str, ...] | None = None
    agent_slug: str | None = None
    step: str | None = None


@dataclass(frozen=True)
class Denial:
    code: str
    message: str


@dataclass(frozen=True)
class AuthorityDecision:
    allowed: bool
    code: str
    message: str
    credential_subject_user_id: str | None = None
    consent_id: str | None = None
    activation_id: str | None = None
    authority_epoch: int | None = None
    limits: dict[str, Any] = field(default_factory=dict)
    denials: tuple[Denial, ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "message": self.message,
            "credential_subject_user_id": self.credential_subject_user_id,
            "consent_id": self.consent_id,
            "activation_id": self.activation_id,
            "authority_epoch": self.authority_epoch,
            "limits": self.limits,
            "denials": [{"code": d.code, "message": d.message} for d in self.denials],
        }


def deny(code: str, message: str) -> AuthorityDecision:
    return AuthorityDecision(allowed=False, code=code, message=message, denials=(Denial(code, message),))


def authorize_operation(op: Operation, *, now: datetime | None = None) -> AuthorityDecision:
    return deny("authority_unavailable", "authority checks are not available yet")
