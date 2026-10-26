"""The diff a direct-sharing write reports back (spec §1 Data).

``ArtifactsPgRepository.replace_user_grants`` computes this against the rows
already in ``artifact_user_grants`` before writing only the differences, so
the caller (the sharing PUT) can send exactly one notification per person —
never a duplicate email for someone whose level did not actually change.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class GrantDiff:
    """The end-state write to ``artifact_user_grants``, decomposed.

    Each field is a list of ``(user_id, level)`` tuples:

    - ``added`` — a user granted access who had none before.
    - ``raised`` — an existing grant's level went up (e.g. read -> manage).
    - ``lowered`` — an existing grant's level went down.
    - ``removed`` — a user who is no longer in the desired end state.
    """

    added: list[tuple[str, str]] = field(default_factory=list)
    raised: list[tuple[str, str]] = field(default_factory=list)
    lowered: list[tuple[str, str]] = field(default_factory=list)
    removed: list[tuple[str, str]] = field(default_factory=list)
    share_events: dict[str, str] = field(default_factory=dict, compare=False)
    agent_notices: frozenset[str] = field(default_factory=frozenset, compare=False)
