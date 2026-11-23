from __future__ import annotations

from dataclasses import dataclass

SIZE_ORDER: tuple[str, ...] = ("xsmall", "small", "medium", "large")

DEFAULT_CRITICALITY = 3
CRITICALITIES: tuple[int, ...] = (1, 2, 3)

CEILING_BY_CRITICALITY: dict[int, str] = {1: "large", 2: "medium", 3: "small"}
RUNS_REQUIRED_BY_CRITICALITY: dict[int, int] = {1: 1, 2: 2, 3: 3}
OVERSIZED_RUNS_REQUIRED_BY_CRITICALITY: dict[int, int] = {1: 7, 2: 5, 3: 3}

CLASS_HEALTHY = "healthy"
CLASS_MEMORY_PRESSURE = "memory_pressure"
CLASS_CPU_PRESSURE = "cpu_pressure"
CLASS_CRASHING = "crashing"
CLASS_OVERSIZED = "oversized"
CLASS_IDLE = "idle"
CLASS_UNKNOWN = "unknown"

ACTION_NONE = "none"
ACTION_SCALE_UP = "scale_up"
ACTION_SCALE_DOWN = "scale_down"
ACTION_NEEDS_HUMAN = "needs_human"

MEMORY_PRESSURE_PCT = 85.0
CPU_PRESSURE_PCT = 85.0
OVERSIZED_MEMORY_PCT = 25.0
OVERSIZED_CPU_PCT = 20.0


@dataclass(frozen=True)
class Signals:
    running: bool
    oom_kills: int = 0
    restarts: int = 0
    mem_used_pct: float | None = None
    cpu_used_pct: float | None = None
    error_log_hits: int = 0
    views_7d: int | None = None
    restart_count: int = 0
    started_at: str | None = None
    consecutive_pressure_runs: int = 0
    consecutive_oversized_runs: int = 0
    seconds_since_last_resize: float | None = None
    resizes_today: int = 0
    deploying: bool = False
    size_pending: bool = False
    log_fingerprint: str | None = None
    sigkill_hits: int = 0


@dataclass(frozen=True)
class Policy:
    cooldown_seconds: int = 3600
    daily_cap: int = 2
    allow_scale_down: bool = False
    instance_ceiling: str = "large"


@dataclass(frozen=True)
class Decision:
    classification: str
    action: str
    reason: str
    current_size: str
    target_size: str | None = None


def ceiling_for(criticality: int, policy: Policy) -> str:
    own = CEILING_BY_CRITICALITY.get(criticality, CEILING_BY_CRITICALITY[DEFAULT_CRITICALITY])
    return min(own, policy.instance_ceiling, key=SIZE_ORDER.index)


def _next_size(size: str) -> str | None:
    index = SIZE_ORDER.index(size)
    return SIZE_ORDER[index + 1] if index + 1 < len(SIZE_ORDER) else None


def _previous_size(size: str) -> str | None:
    index = SIZE_ORDER.index(size)
    return SIZE_ORDER[index - 1] if index > 0 else None


def classify(signals: Signals) -> str:
    if not signals.running and signals.oom_kills == 0 and signals.restarts == 0:
        return CLASS_UNKNOWN
    memory_high = signals.mem_used_pct is not None and signals.mem_used_pct >= MEMORY_PRESSURE_PCT
    if signals.oom_kills > 0 or memory_high:
        return CLASS_MEMORY_PRESSURE
    if signals.cpu_used_pct is not None and signals.cpu_used_pct >= CPU_PRESSURE_PCT:
        return CLASS_CPU_PRESSURE
    if signals.restarts > 0 or signals.error_log_hits > 0:
        return CLASS_CRASHING
    if (
        signals.mem_used_pct is not None
        and signals.cpu_used_pct is not None
        and signals.mem_used_pct <= OVERSIZED_MEMORY_PCT
        and signals.cpu_used_pct <= OVERSIZED_CPU_PCT
    ):
        return CLASS_OVERSIZED
    if signals.views_7d == 0:
        return CLASS_IDLE
    return CLASS_HEALTHY


def decide(size: str, criticality: int, signals: Signals, policy: Policy) -> Decision:
    if size not in SIZE_ORDER:
        return Decision(CLASS_UNKNOWN, ACTION_NONE, "custom_size", size)
    if signals.deploying:
        return Decision(CLASS_UNKNOWN, ACTION_NONE, "deploy_in_progress", size)
    if signals.size_pending:
        return Decision(CLASS_UNKNOWN, ACTION_NONE, "size_change_pending", size)
    if criticality not in CRITICALITIES:
        criticality = DEFAULT_CRITICALITY

    classification = classify(signals)

    if classification == CLASS_CRASHING:
        return Decision(classification, ACTION_NEEDS_HUMAN, "crash_not_resource_related", size)

    if classification in (CLASS_MEMORY_PRESSURE, CLASS_CPU_PRESSURE):
        return _decide_scale_up(size, criticality, signals, policy, classification)

    if classification == CLASS_OVERSIZED and policy.allow_scale_down:
        target = _previous_size(size)
        needed = OVERSIZED_RUNS_REQUIRED_BY_CRITICALITY[criticality]
        if target is not None and signals.consecutive_oversized_runs + 1 >= needed:
            blocked = _guardrail_block(signals, policy)
            if blocked is None:
                return Decision(classification, ACTION_SCALE_DOWN, "oversized", size, target)
            return Decision(classification, ACTION_NONE, blocked, size)

    return Decision(classification, ACTION_NONE, classification, size)


def _guardrail_block(signals: Signals, policy: Policy) -> str | None:
    if signals.resizes_today >= policy.daily_cap:
        return "daily_cap_reached"
    since = signals.seconds_since_last_resize
    if since is not None and since < policy.cooldown_seconds:
        return "cooldown_active"
    return None


def _decide_scale_up(size: str, criticality: int, signals: Signals, policy: Policy, classification: str) -> Decision:
    required = RUNS_REQUIRED_BY_CRITICALITY[criticality]
    pressure_runs = signals.consecutive_pressure_runs + 1
    if signals.oom_kills == 0 and pressure_runs < required:
        return Decision(classification, ACTION_NONE, "waiting_for_repeat_signal", size)

    target = _next_size(size)
    if target is None:
        return Decision(classification, ACTION_NEEDS_HUMAN, "at_largest_size", size)
    if SIZE_ORDER.index(target) > SIZE_ORDER.index(ceiling_for(criticality, policy)):
        return Decision(classification, ACTION_NEEDS_HUMAN, "ceiling_reached", size)

    blocked = _guardrail_block(signals, policy)
    if blocked is not None:
        return Decision(classification, ACTION_NONE, blocked, size)
    return Decision(classification, ACTION_SCALE_UP, classification, size, target)
