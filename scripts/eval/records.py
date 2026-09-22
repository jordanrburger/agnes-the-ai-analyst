"""The machine-readable run record -- "the run is the artifact" (design spec
Sec 15.5). Every arm executor and every manual-transcript import produces one
`RunRecord`, written as one JSON file per (round, arm, prompt, run#) under
`runs/<round>/<arm>/<prompt>_<run#>.json`. Nothing is ever appended in place:
a re-run of the same triple overwrites its own file, so the run directory
always reflects the latest attempt and a crash mid-round loses at most the
one in-flight run.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

RunSource = Literal["api", "manual"]


@dataclass(frozen=True)
class Turn:
    """One turn of a transcript. `role` is a free-text label ("user",
    "assistant", "tool", "system") -- the harness does not interpret it,
    only preserves it for the grading sheet and for a human re-reading the
    transcript later."""

    role: str
    content: str
    ts: str | None = None


@dataclass(frozen=True)
class ToolCall:
    """One tool invocation observed in a run, in the order it happened.

    Lives here rather than in `tool_chain` because it is a RECORD field --
    what the run captured -- while the chain grading that reads it is one
    consumer among several (a per-tool frequency table needs the calls and no
    chain at all). `ordinal` counts across the whole run, not per message: a
    chain routinely spans several assistant turns.

    `arguments` is the call's raw input dict when the transport exposed it,
    `None` when it did not. The distinction matters -- a step that can be
    satisfied by an argument (`include_claims`) must not be graded as absent
    merely because arguments were never captured.
    """

    name: str
    ordinal: int
    arguments: dict[str, Any] | None = None


@dataclass(frozen=True)
class TokenCounts:
    """Whatever token counts are actually known for this run. Every field
    is optional because visibility differs by arm (README!C24 / Framework!
    B45:D48, see `tests/fixtures/eval/workbook_v0_2/token_methods.md`) --
    an absent count must never render as a misleading 0."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None

    @property
    def total(self) -> int | None:
        """input + output only (the two counts every arm's method reports).
        Cache tokens are tracked separately and flagged, never folded in --
        the workbook explicitly warns against letting a cache hit "look
        artificially cheap" (README!C24, arm A3)."""
        if self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens

    @property
    def cache_hit(self) -> bool:
        return bool(self.cache_read_tokens)


@dataclass
class RunRecord:
    round: str
    arm: str
    prompt_id: str
    run_index: int  # 1..RUNS_PER_PROMPT
    persona: str | None
    source: RunSource
    transcript: list[Turn]
    started_at: str  # ISO 8601 UTC
    completed_at: str | None
    tokens: TokenCounts
    turns: int
    errors: list[str] = field(default_factory=list)
    answer: str | None = None
    notes: str | None = None
    raw: dict[str, Any] | None = None  # opaque provider payload, for audit
    #: Ordered tool calls, or `None` when the arm could not observe them.
    #: `None` and `[]` are different answers and must stay so: `[]` means the
    #: run was watched and called nothing, `None` means nobody was watching.
    #: Collapsing them would let an unobserved arm report a chain-completion
    #: rate of zero and read as a regression.
    tool_calls: list[ToolCall] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunRecord:
        d = dict(data)
        d["transcript"] = [Turn(**t) for t in d.get("transcript", [])]
        d["tokens"] = TokenCounts(**d.get("tokens", {}))
        # Absent key -> None (a record written before tool capture existed),
        # never an empty list. See the field's own note above.
        raw_calls = d.get("tool_calls")
        d["tool_calls"] = [ToolCall(**c) for c in raw_calls] if raw_calls is not None else None
        return cls(**d)


_UNSAFE_IN_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


def record_path(
    runs_dir: Path,
    round_id: str,
    arm: str,
    prompt_id: str,
    run_index: int,
    persona: str | None = None,
) -> Path:
    """Where one run's record lives.

    `persona` is part of the name because a round loops personas INSIDE
    `(prompt, run_index)`: without it, `principal`'s `X1_1.json` was
    overwritten by `associate`'s, so a two-persona round silently kept only
    the last persona's half of its own results (#2531 review). A run with no
    persona keeps the original name, so existing artifact trees are untouched.
    """
    stem = f"{prompt_id}_{run_index}"
    if persona:
        stem = f"{prompt_id}_{_UNSAFE_IN_FILENAME.sub('-', persona)}_{run_index}"
    return runs_dir / round_id / arm / f"{stem}.json"


def write_record(runs_dir: Path, record: RunRecord) -> Path:
    path = record_path(runs_dir, record.round, record.arm, record.prompt_id, record.run_index, record.persona)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def read_record(path: Path) -> RunRecord:
    return RunRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))


def iter_records(runs_dir: Path, round_id: str, arm: str | None = None) -> Iterator[RunRecord]:
    """Yield every record for `round_id`, optionally scoped to one `arm`.
    Silently skips a round/arm directory that doesn't exist yet (an
    unrun arm is not an error at this layer)."""
    round_dir = runs_dir / round_id
    if not round_dir.is_dir():
        return
    arm_dirs = [round_dir / arm] if arm else sorted(p for p in round_dir.iterdir() if p.is_dir())
    for arm_dir in arm_dirs:
        if not arm_dir.is_dir():
            continue
        for path in sorted(arm_dir.glob("*.json")):
            yield read_record(path)
