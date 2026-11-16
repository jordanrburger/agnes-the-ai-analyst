"""Agent execution profile — policy, validation and the enforcement adapters.

§E of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
An agent's OWNER narrows how its runs execute — which sandbox template, which
extra egress hosts (kai engine only), and turn / tool-timeout / USD limits —
in ``agent_execution_profiles`` (Postgres-only, A3). The OPERATOR bounds what
an owner may ask for in ``instance.yaml`` ``agents.execution``:

.. code-block:: yaml

    agents:
      execution:
        allowed_templates: []        # names; each maps to an image / E2B template
        allowed_egress_hosts: []     # glob patterns (fnmatch, case-insensitive)
        max_turns_ceiling: 200
        tool_timeout_s_ceiling: 3600
        run_budget_usd_ceiling: 50

Two moments, two behaviours, one policy:

- **Write time** (``validate_profile``, ``PUT …/execution-profile``): a value
  outside the policy is REFUSED with a named ``422`` code, so an owner learns
  the bound instead of discovering it later.
- **Enforcement time** (``effective_profile``): a stored value the operator
  has since tightened is CLAMPED, a withdrawn template / host is DROPPED. So
  lowering a ceiling takes effect on the next run without anybody re-saving
  a profile, and a profile can never carry more than the current policy.

The enforcement adapters are deliberately small and pure:
``runner_env_overrides`` (native runner env), ``engine_claim`` (kai engine
JWT claim, §F), and ``load_effective_profile`` (the repository read every
enforcement point shares, which answers ``None`` on the frozen DuckDB
app-state backend instead of raising — a feature that is Postgres-only must
never break chat on an instance that is not).
"""

from __future__ import annotations

import fnmatch
import ipaddress
import logging
import math
import re
from dataclasses import asdict, dataclass
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_MAX_TURNS_CEILING = 200
DEFAULT_TOOL_TIMEOUT_S_CEILING = 3600
DEFAULT_RUN_BUDGET_USD_CEILING = 50.0
DEFAULT_MAX_RUN_MINUTES_CEILING = 30

RUN_BUDGET_USD_MIN = 0.0001

#: An egress list is a short allowlist, not a crawl target. Bounded so a JWT
#: claim (every engine call carries it) stays small.
MAX_EGRESS_HOSTS = 50

ENGINE_MAX_TURNS = 1000
ENGINE_MAX_TOOL_TIMEOUT_MS = 7_200_000
ENGINE_MAX_TURN_BUDGET_USD = 1000.0
ENGINE_TURN_SPEND_FUSE_USD = 15.0
ENGINE_MAX_HOST_LENGTH = 253

#: One hostname, lowercase, optionally with a leading ``*.`` wildcard label,
#: or a bare ``*``. No scheme, port, path or character classes — the engine's
#: ``allowOut`` takes hostnames, and a ``[...]`` class would let a profile
#: pattern match an allowed glob literally while meaning something wider.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST_RE = re.compile(rf"^(?:\*|(?:\*\.)?{_LABEL}(?:\.{_LABEL})*)$")

#: A template is a name the operator lists, not a path or an image ref.
_TEMPLATE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

PROFILE_FIELDS = (
    "sandbox_template",
    "egress_allow",
    "max_turns",
    "tool_timeout_s",
    "run_budget_usd",
    "max_run_minutes",
)


@dataclass(frozen=True)
class ExecutionPolicy:
    """The operator's bounds (``agents.execution``)."""

    allowed_templates: tuple[str, ...] = ()
    allowed_egress_hosts: tuple[str, ...] = ()
    max_turns_ceiling: int = DEFAULT_MAX_TURNS_CEILING
    tool_timeout_s_ceiling: int = DEFAULT_TOOL_TIMEOUT_S_CEILING
    run_budget_usd_ceiling: float = DEFAULT_RUN_BUDGET_USD_CEILING
    max_run_minutes_ceiling: int = DEFAULT_MAX_RUN_MINUTES_CEILING

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["allowed_templates"] = list(self.allowed_templates)
        out["allowed_egress_hosts"] = list(self.allowed_egress_hosts)
        out["egress_warnings"] = self.egress_warnings()
        return out

    def egress_warnings(self) -> list[str]:
        return [w for w in (_egress_pattern_warning(p) for p in self.allowed_egress_hosts) if w]


class ProfileValidationError(ValueError):
    """A profile value the policy refuses. ``code`` is the API's error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


def _positive_int(raw: Any, default: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _positive_float(raw: Any, default: float) -> float:
    if isinstance(raw, bool):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return value if math.isfinite(value) and value > 0 else default


def _str_list(raw: Any, *, fold: bool = False) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            continue
        value = item.strip().lower() if fold else item.strip()
        if value not in out:
            out.append(value)
    return tuple(out)


def policy_from_config(raw: Any) -> ExecutionPolicy:
    """Build the policy from the ``agents.execution`` mapping.

    A malformed ceiling falls back to its DEFAULT rather than to zero or to
    "unbounded": a typo in ``instance.yaml`` must neither forbid every profile
    nor lift the bound.
    """
    if not isinstance(raw, dict):
        raw = {}
    return ExecutionPolicy(
        allowed_templates=_str_list(raw.get("allowed_templates")),
        allowed_egress_hosts=_str_list(raw.get("allowed_egress_hosts"), fold=True),
        max_turns_ceiling=_positive_int(raw.get("max_turns_ceiling"), DEFAULT_MAX_TURNS_CEILING),
        tool_timeout_s_ceiling=_positive_int(raw.get("tool_timeout_s_ceiling"), DEFAULT_TOOL_TIMEOUT_S_CEILING),
        run_budget_usd_ceiling=_positive_float(raw.get("run_budget_usd_ceiling"), DEFAULT_RUN_BUDGET_USD_CEILING),
        max_run_minutes_ceiling=_positive_int(raw.get("max_run_minutes_ceiling"), DEFAULT_MAX_RUN_MINUTES_CEILING),
    )


def _egress_pattern_warning(pattern: str) -> str | None:
    try:
        ipaddress.ip_address(pattern)
    except ValueError:
        pass
    else:
        return (
            f"allowed_egress_hosts entry {pattern!r} is an IP address; "
            "agents can only request DNS names, so it never matches"
        )
    if any(c in pattern for c in ":/"):
        return f"allowed_egress_hosts entry {pattern!r} carries a scheme, port or path; use a bare host pattern"
    if _embeds_ipv4(pattern.removeprefix("*.").split(".")):
        return (
            f"allowed_egress_hosts entry {pattern!r} spells an IP address inside a DNS name; "
            "agents can never request such a host, so it never matches"
        )
    if not _GLOB_CHARS & set(pattern) and (pattern.endswith(".") or "." not in pattern):
        return (
            f"allowed_egress_hosts entry {pattern!r} is a single label or ends with a dot; "
            "agents can only request DNS names of at least two labels, so it never matches"
        )
    return None


_LOGGED_EGRESS_WARNINGS: set[str] = set()


def get_execution_policy() -> ExecutionPolicy:
    """The current instance's policy (cached config read — cheap per call)."""
    from app.instance_config import get_agent_execution_config

    policy = policy_from_config(get_agent_execution_config())
    for warning in policy.egress_warnings():
        if warning not in _LOGGED_EGRESS_WARNINGS:
            _LOGGED_EGRESS_WARNINGS.add(warning)
            logger.warning("agents.execution: %s", warning)
    return policy


# ---------------------------------------------------------------------------
# Write-time validation
# ---------------------------------------------------------------------------


_GLOB_CHARS = frozenset("*?[]")


def _engine_acceptable_host(host: str) -> bool:
    """The kai engine's own ``allow_out`` grammar (it refuses the whole
    ``sandbox_profile`` claim otherwise): a DNS name of at least two labels
    — at least two after a leading ``*.`` — whose last label carries a
    letter, so no bare ``*``, no ``*.com``, no single label like
    ``localhost``, and no IP literal (link-local metadata and RFC 1918
    included)."""
    if len(host) > ENGINE_MAX_HOST_LENGTH:
        return False
    name = host.removeprefix("*.")
    labels = name.split(".")
    if len(labels) < 2 or not any(c.isalpha() for c in labels[-1]):
        return False
    return not _embeds_ipv4(labels)


#: A label spelling an IPv4 address with dashes (``10-0-0-1``), as wildcard-DNS
#: services (``nip.io``, ``sslip.io``) accept.
_DASHED_IPV4_LABEL_RE = re.compile(r"(?:^|-)\d{1,3}-\d{1,3}-\d{1,3}-\d{1,3}(?:$|-)")


def _embeds_ipv4(labels: list[str]) -> bool:
    """Whether a name carries an IPv4 address a wildcard-DNS service would
    resolve to it (``127.0.0.1.nip.io``, ``10-0-0-1.sslip.io``) — the IP
    literal ban's DNS-alias bypass. Four consecutive all-digit labels, or a
    dashed dotted-quad inside one label."""
    run = 0
    for label in labels:
        run = run + 1 if label.isdigit() else 0
        if run >= 4:
            return True
    return any(_DASHED_IPV4_LABEL_RE.search(label) for label in labels)


def _wildcard_covered(suffix: str, pattern: str) -> bool:
    """Whether operator ``pattern`` admits EVERY host of the owner's
    ``*.<suffix>``. Only a pattern that is ``*`` followed by a literal can:
    ``*``, ``*.example.com``, ``*example.com``. Anything else (``?.x``,
    ``api-*.x``, ``[a-z].x``) admits a strict subset, so matching the owner's
    ``*`` as a character against it would widen the operator's allowance."""
    if pattern == f"*.{suffix}":
        return True
    if not pattern.startswith("*"):
        return False
    rest = pattern[1:]
    if _GLOB_CHARS & set(rest):
        return False
    return f".{suffix}".endswith(rest)


def _host_allowed(host: str, policy: ExecutionPolicy) -> bool:
    # fnmatchcase on folded strings: case-insensitive and platform-independent
    # (plain `fnmatch` follows the OS's case rule). A wildcard owner entry is
    # never fnmatch'ed as a literal: its `*` would match an operator `?` or
    # `[...]` and let the owner claim more than the operator allowed.
    if host.startswith("*."):
        suffix = host[2:]
        return any(_wildcard_covered(suffix, pattern) for pattern in policy.allowed_egress_hosts)
    if _GLOB_CHARS & set(host):
        return False
    return any(fnmatch.fnmatchcase(host, pattern) for pattern in policy.allowed_egress_hosts)


def _validate_int(value: Any, *, ceiling: int, invalid: str, above: str, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ProfileValidationError(invalid, f"{label} must be a positive integer")
    if value > ceiling:
        raise ProfileValidationError(above, f"{label} {value} exceeds this instance's ceiling of {ceiling}")
    return value


def _egress_refusal_message(host: str, policy: ExecutionPolicy) -> str:
    if policy.allowed_egress_hosts:
        ceiling = (
            "the instance ceiling agents.execution.allowed_egress_hosts allows only: "
            f"{', '.join(policy.allowed_egress_hosts)}"
        )
    else:
        ceiling = (
            "the instance ceiling agents.execution.allowed_egress_hosts is empty, so no extra egress host is allowed"
        )
    return (
        f"requested egress host {host!r} is refused: {ceiling}. "
        "The ceiling is set by the operator in instance.yaml and is not editable in /admin/server-config today; "
        "an agent can only request hosts the ceiling already admits "
        "(the kai engine on E2B, and workflow agent steps while workflow_step_network is on; "
        "DNS names, no IP addresses)"
    )


def validate_profile(body: dict[str, Any], policy: ExecutionPolicy) -> dict[str, Any]:
    """Normalize a PUT body against ``policy``; raise on anything outside it.

    Returns every profile field (unset ones ``None`` / ``[]``). Hosts are
    folded to lowercase and deduplicated, order preserved.
    """
    template = body.get("sandbox_template")
    if template is not None:
        if not isinstance(template, str) or not _TEMPLATE_RE.match(template):
            raise ProfileValidationError("invalid_sandbox_template", "sandbox_template must be a template name")
        if template not in policy.allowed_templates:
            raise ProfileValidationError(
                "sandbox_template_not_allowed",
                f"sandbox_template {template!r} is not in this instance's agents.execution.allowed_templates",
            )

    raw_hosts = body.get("egress_allow") or []
    if not isinstance(raw_hosts, list):
        raise ProfileValidationError("invalid_egress_host", "egress_allow must be a list of hostnames")
    hosts: list[str] = []
    for raw in raw_hosts:
        host = raw.strip().lower() if isinstance(raw, str) else ""
        if not _HOST_RE.match(host) or not _engine_acceptable_host(host):
            raise ProfileValidationError(
                "invalid_egress_host",
                f"{raw!r} is not a hostname of at least two labels (no IP literal, scheme, port, or path; "
                "'*.' prefix allowed before at least two labels)",
            )
        if not _host_allowed(host, policy):
            raise ProfileValidationError("egress_host_not_allowed", _egress_refusal_message(host, policy))
        if host not in hosts:
            hosts.append(host)
    if len(hosts) > MAX_EGRESS_HOSTS:
        raise ProfileValidationError("too_many_egress_hosts", f"at most {MAX_EGRESS_HOSTS} egress hosts")

    max_turns = _validate_int(
        body.get("max_turns"),
        ceiling=policy.max_turns_ceiling,
        invalid="invalid_max_turns",
        above="max_turns_above_ceiling",
        label="max_turns",
    )
    tool_timeout_s = _validate_int(
        body.get("tool_timeout_s"),
        ceiling=policy.tool_timeout_s_ceiling,
        invalid="invalid_tool_timeout",
        above="tool_timeout_above_ceiling",
        label="tool_timeout_s",
    )

    budget = body.get("run_budget_usd")
    if budget is not None:
        if (
            isinstance(budget, bool)
            or not isinstance(budget, (int, float))
            or (isinstance(budget, float) and not math.isfinite(budget))
            or budget <= 0
        ):
            raise ProfileValidationError("invalid_run_budget", "run_budget_usd must be a positive number")
        if budget < RUN_BUDGET_USD_MIN:
            raise ProfileValidationError(
                "invalid_run_budget",
                f"run_budget_usd {budget} is below the smallest budget that can be stored, {RUN_BUDGET_USD_MIN} USD",
            )
        if budget > policy.run_budget_usd_ceiling:
            raise ProfileValidationError(
                "run_budget_above_ceiling",
                f"run_budget_usd {budget} exceeds this instance's ceiling of {policy.run_budget_usd_ceiling}",
            )
        budget = float(budget)

    max_run_minutes = _validate_int(
        body.get("max_run_minutes"),
        ceiling=policy.max_run_minutes_ceiling,
        invalid="invalid_max_run_minutes",
        above="max_run_minutes_above_ceiling",
        label="max_run_minutes",
    )

    return {
        "sandbox_template": template,
        "egress_allow": hosts,
        "max_turns": max_turns,
        "tool_timeout_s": tool_timeout_s,
        "run_budget_usd": budget,
        "max_run_minutes": max_run_minutes,
    }


def is_empty(profile: dict[str, Any] | None) -> bool:
    """True when a profile sets nothing — the same as having no profile."""
    if not profile:
        return True
    return all(profile.get(k) in (None, []) for k in PROFILE_FIELDS)


# ---------------------------------------------------------------------------
# Enforcement time
# ---------------------------------------------------------------------------


def effective_profile(row: dict[str, Any] | None, policy: ExecutionPolicy) -> dict[str, Any] | None:
    """The stored profile as the CURRENT policy allows it, or ``None``.

    Clamps numeric limits to today's ceilings and drops a template / host the
    operator has withdrawn since the profile was saved.
    """
    if not row:
        return None
    template = row.get("sandbox_template")
    if template and template not in policy.allowed_templates:
        template = None
    hosts = [
        h
        for h in (row.get("egress_allow") or [])
        if isinstance(h, str) and _engine_acceptable_host(h.lower()) and _host_allowed(h.lower(), policy)
    ]

    def _clamp(value: Any, ceiling: float) -> Any:
        if value is None:
            return None
        return min(value, ceiling)

    max_turns = _clamp(row.get("max_turns"), policy.max_turns_ceiling)
    tool_timeout_s = _clamp(row.get("tool_timeout_s"), policy.tool_timeout_s_ceiling)
    budget = row.get("run_budget_usd")
    budget = None if budget is None else float(min(float(budget), policy.run_budget_usd_ceiling))
    max_run_minutes = _clamp(row.get("max_run_minutes"), policy.max_run_minutes_ceiling)
    eff = {
        "sandbox_template": template or None,
        "egress_allow": hosts,
        "max_turns": int(max_turns) if max_turns is not None else None,
        "tool_timeout_s": int(tool_timeout_s) if tool_timeout_s is not None else None,
        "run_budget_usd": budget,
        "max_run_minutes": int(max_run_minutes) if max_run_minutes is not None else None,
    }
    return None if is_empty(eff) else eff


def load_effective_profile(agent_id: str | None, *, strict: bool = False) -> dict[str, Any] | None:
    """The agent's effective profile, or ``None`` (no agent / no profile).

    ``None`` — silently — on the frozen DuckDB app-state backend: the table is
    Postgres-only and its absence there is expected, not an incident.

    ``strict=False`` (native spawn, engine-token mint) additionally turns any
    other read failure into ``None`` with a warning: an optional narrowing
    must not be the reason a chat cannot start. ``strict=True`` (the broker's
    run-budget check) lets it propagate, so a spend cap fails closed.
    """
    if not agent_id:
        return None
    from src.repositories import RequiresPostgresBackend, agent_execution_profiles_repo

    try:
        row = agent_execution_profiles_repo().get(agent_id)
    except RequiresPostgresBackend:
        return None
    except Exception:
        if strict:
            raise
        logger.warning("agent execution profile: read failed for agent %s; running without it", agent_id, exc_info=True)
        return None
    return effective_profile(row, get_execution_policy())


def runner_env_overrides(profile: dict[str, Any] | None) -> dict[str, str]:
    """Env the native runner reads (``app/chat/runner.py``): ``AGNES_MAX_TURNS``
    and a per-agent ``AGNES_PER_TOOL_CALL_SECONDS``. Empty without a profile,
    so the instance-wide ``chat.per_tool_call_seconds`` stays in force.

    ``tool_timeout_s`` reaches each runtime differently. The kai engine gets
    it as ``engine_claim``'s ``tool_timeout_ms`` and times each tool call
    itself. The native runner (docker provider) applies it as the Bash
    execution deadline and the default MCP request timeout, stops a
    foreground command the CLI moved to the background at that deadline, and
    still keeps the per-TURN wall-clock allowance
    (``tool_timeout_s × AGNES_TOOL_CALLS_PER_TURN``) as the outer bound."""
    if not profile:
        return {}
    env: dict[str, str] = {}
    if profile.get("max_turns"):
        env["AGNES_MAX_TURNS"] = str(int(profile["max_turns"]))
    if profile.get("tool_timeout_s"):
        env["AGNES_PER_TOOL_CALL_SECONDS"] = str(int(profile["tool_timeout_s"]))
    return env


def engine_claim(profile: dict[str, Any] | None) -> dict[str, Any] | None:
    """The kai engine's ``sandbox_profile`` JWT claim (§F), or ``None``.

    Unset limits are OMITTED rather than sent as ``null`` — the engine
    validates the claim with optional fields, where an absent key means "use
    your default" and a null would be a type error. ``allow_out`` is always a
    list (possibly empty: no extra egress).
    """
    if not profile:
        return None
    claim: dict[str, Any] = {"allow_out": list(profile.get("egress_allow") or [])[:MAX_EGRESS_HOSTS]}
    if profile.get("sandbox_template"):
        claim["template"] = profile["sandbox_template"]
    if profile.get("max_turns"):
        claim["max_turns"] = min(int(profile["max_turns"]), ENGINE_MAX_TURNS)
    if profile.get("tool_timeout_s"):
        claim["tool_timeout_ms"] = min(int(profile["tool_timeout_s"]) * 1000, ENGINE_MAX_TOOL_TIMEOUT_MS)
    if profile.get("run_budget_usd") is not None:
        claim["turn_budget_usd"] = min(float(profile["run_budget_usd"]), ENGINE_MAX_TURN_BUDGET_USD)
    return claim
