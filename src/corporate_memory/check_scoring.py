from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

REASONS = (
    "verified",
    "no_checks",
    "incomplete",
    "error",
    "regression",
    "no_lift",
    "checks_redrafted",
    "unproven",
    "budget_exhausted",
    "decided",
    "stale",
    "audience_not_checkable",
    "audience_group_unavailable",
    "domains_deleted",
    "no_domain",
    "directive_flagged",
    "recheck_passed",
    "recheck_failed",
    "recheck_flaky",
)

ROLE_PROPOSAL = "proposal"
ROLE_REGRESSION = "regression"
ROLE_RECHECK = "recheck"
RECHECK_PASSING = "passing"
RECHECK_FAILING = "failing"
RECHECK_FLAKY = "flaky"
ARM_BASELINE = "baseline"
ARM_CANDIDATE = "candidate"
STATUS_VERIFIED = "verified"
STATUS_UNVERIFIED = "unverified"
_TOLERANCE = 1e-9


@dataclass(frozen=True)
class ArmResult:
    check_id: str
    role: str
    arm: str
    passes: int
    attempts: int
    errors: int
    expected: int


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str
    baseline_rate: float | None
    candidate_rate: float | None


@dataclass(frozen=True)
class RecheckVerdict:
    status: str
    reason: str
    failing_check_ids: tuple[str, ...]
    rate: float | None


def run_verdict(passes: int, attempts: int, errors: int) -> str:
    if errors:
        return "error"
    if attempts and passes == attempts:
        return "pass"
    if passes == 0:
        return "fail"
    return "flaky"


def required_attempts(expected: int) -> int:
    return max(1, -(-2 * expected // 3))


def _unverified(reason: str, baseline: float | None = None, candidate: float | None = None) -> Verdict:
    return Verdict(STATUS_UNVERIFIED, reason, baseline, candidate)


def _rate(result: ArmResult) -> float:
    return result.passes / result.attempts if result.attempts else 0.0


def got_worse(candidate_rate: float, baseline_rate: float) -> bool:
    return candidate_rate < baseline_rate - _TOLERANCE


def clears_margin(lift: float, margin: float) -> bool:
    return lift >= margin - _TOLERANCE


def both_arms_failed(verdict: Verdict) -> bool:
    return (
        verdict.reason == "no_lift"
        and verdict.baseline_rate is not None
        and verdict.candidate_rate is not None
        and verdict.baseline_rate <= _TOLERANCE
        and verdict.candidate_rate <= _TOLERANCE
    )


def _pairs(results: Sequence[ArmResult]) -> dict[str, dict[str, ArmResult]]:
    pairs: dict[str, dict[str, ArmResult]] = {}
    for result in results:
        pairs.setdefault(result.check_id, {})[result.arm] = result
    return pairs


def score_evaluation(
    results: Sequence[ArmResult], *, margin: float, revised: Collection[str] = (), fair: bool = False
) -> Verdict:
    proposal_ids = {r.check_id for r in results if r.role == ROLE_PROPOSAL}
    if not proposal_ids:
        return _unverified("no_checks")
    if any(r.errors > 0 for r in results):
        return _unverified("error")
    pairs = _pairs(results)
    for arms in pairs.values():
        if ARM_BASELINE not in arms or ARM_CANDIDATE not in arms:
            return _unverified("incomplete")
        if any(r.attempts < required_attempts(r.expected) for r in arms.values()):
            return _unverified("incomplete")
    proposal_pairs = [pairs[check_id] for check_id in sorted(proposal_ids)]
    baseline_rate = sum(_rate(p[ARM_BASELINE]) for p in proposal_pairs) / len(proposal_pairs)
    candidate_rate = sum(_rate(p[ARM_CANDIDATE]) for p in proposal_pairs) / len(proposal_pairs)
    for arms in proposal_pairs:
        if got_worse(_rate(arms[ARM_CANDIDATE]), _rate(arms[ARM_BASELINE])):
            return _unverified("regression", baseline_rate, candidate_rate)
    for check_id in proposal_ids & set(revised):
        arms = pairs[check_id]
        if not clears_margin(_rate(arms[ARM_CANDIDATE]) - _rate(arms[ARM_BASELINE]), margin):
            return _unverified("regression", baseline_rate, candidate_rate)
    for check_id, arms in pairs.items():
        if check_id in proposal_ids:
            continue
        if neighbour_worse(arms[ARM_BASELINE], arms[ARM_CANDIDATE], margin=margin, fair=fair):
            return _unverified("regression", baseline_rate, candidate_rate)
    if not clears_margin(candidate_rate - baseline_rate, margin):
        return _unverified("no_lift", baseline_rate, candidate_rate)
    return Verdict(STATUS_VERIFIED, "verified", baseline_rate, candidate_rate)


def _best_rate(result: ArmResult) -> float:
    open_positions = max(0, result.expected - result.attempts)
    return (result.passes + open_positions) / (result.attempts + open_positions)


def _worst_rate(result: ArmResult) -> float:
    open_positions = max(0, result.expected - result.attempts)
    return result.passes / (result.attempts + open_positions)


def neighbour_worse(baseline: ArmResult, candidate: ArmResult, *, margin: float, fair: bool) -> bool:
    if not fair:
        return got_worse(_rate(candidate), _rate(baseline))
    return clears_margin(_worst_rate(baseline) - _best_rate(candidate), margin)


def cannot_verify(results: Sequence[ArmResult], *, margin: float) -> bool:
    arms = _pairs([r for r in results if r.role == ROLE_PROPOSAL])
    pairs = [p for p in arms.values() if ARM_BASELINE in p and ARM_CANDIDATE in p]
    if not pairs:
        return False
    best_lift = sum(_best_rate(p[ARM_CANDIDATE]) - _worst_rate(p[ARM_BASELINE]) for p in pairs) / len(pairs)
    return best_lift < margin - _TOLERANCE


def _complete(result: ArmResult) -> bool:
    return result.attempts >= required_attempts(result.expected)


def _complete_arm_rate(results: Sequence[ArmResult], arm: str) -> float | None:
    arm_results = [r for r in results if r.arm == arm]
    if not arm_results or not all(_complete(r) for r in arm_results):
        return None
    return sum(_rate(r) for r in arm_results) / len(arm_results)


def _proven_worse(check_id: str, arms: Mapping[str, ArmResult], *, margin: float, revised: Collection[str]) -> bool:
    lowest_lift = _best_rate(arms[ARM_CANDIDATE]) - _worst_rate(arms[ARM_BASELINE])
    return got_worse(lowest_lift, 0.0) or (check_id in revised and not clears_margin(lowest_lift, margin))


def _proven_regression(results: Sequence[ArmResult], *, margin: float, revised: Collection[str]) -> bool:
    return any(
        _proven_worse(check_id, arms, margin=margin, revised=revised)
        for check_id, arms in _pairs(results).items()
        if ARM_BASELINE in arms and ARM_CANDIDATE in arms
    )


def futile_verdict(results: Sequence[ArmResult], *, margin: float, revised: Collection[str] = ()) -> Verdict:
    proposal = [r for r in results if r.role == ROLE_PROPOSAL]
    if proposal and all(_complete(r) for r in proposal):
        scored = score_evaluation(proposal, margin=margin, revised=revised)
        if scored.status == STATUS_UNVERIFIED and (
            scored.reason != "regression" or _proven_regression(proposal, margin=margin, revised=revised)
        ):
            return scored
    return _unverified(
        "no_lift", _complete_arm_rate(proposal, ARM_BASELINE), _complete_arm_rate(proposal, ARM_CANDIDATE)
    )


def proven_verdict(
    results: Sequence[ArmResult], verdict: Verdict, *, margin: float, revised: Collection[str] = ()
) -> Verdict:
    if verdict.reason != "no_lift" or verdict.baseline_rate is None or got_worse(verdict.baseline_rate, 1.0):
        return verdict
    proposal = [r for r in results if r.role == ROLE_PROPOSAL]
    if _proven_regression(proposal, margin=margin, revised=revised):
        return _unverified("regression", verdict.baseline_rate, verdict.candidate_rate)
    if any(r.arm == ARM_BASELINE and got_worse(_worst_rate(r), 1.0) for r in proposal):
        return _unverified("no_lift")
    return verdict


def score_recheck(results: Sequence[ArmResult]) -> RecheckVerdict:
    if not results:
        return RecheckVerdict(STATUS_UNVERIFIED, "no_checks", (), None)
    if any(r.errors > 0 for r in results):
        return RecheckVerdict(STATUS_UNVERIFIED, "error", (), None)
    if any(r.attempts < r.expected for r in results):
        return RecheckVerdict(STATUS_UNVERIFIED, "incomplete", (), None)
    rate = sum(_rate(r) for r in results) / len(results)
    verdicts = {r.check_id: run_verdict(r.passes, r.attempts, 0) for r in results}
    failing = tuple(sorted(check_id for check_id, verdict in verdicts.items() if verdict == "fail"))
    if failing:
        return RecheckVerdict(RECHECK_FAILING, "recheck_failed", failing, rate)
    if all(verdict == "pass" for verdict in verdicts.values()):
        return RecheckVerdict(RECHECK_PASSING, "recheck_passed", (), rate)
    return RecheckVerdict(RECHECK_FLAKY, "recheck_flaky", (), rate)
